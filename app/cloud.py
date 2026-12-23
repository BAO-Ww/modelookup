# -*- coding: utf-8 -*-
"""云端中转（Cloudflare Worker）客户端（2026-10-11 拆分一期：从 main.py 原样搬出，纯搬运零行为变化）。
登录态镜像 / cloud_req / 库存与表格云同步 / 告警上报轮询 / 版本比较。
依赖方向：… → payload → net → cloud（cloud 在 payload 之上：sync 要触发 rebuild）。"""
import base64
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

import state
import secstore                       # 2026-11-26 本机落盘加密（子用户盘上不留明文原价）
from config import CLOUD_HOST, _CLOUD_UA
from net import urlopen_ssl
from paths import wp
from payload import rebuild


def client_log_upload(reason, extra=None):
    """客户端诊断上送（2026-10-25 Mac 空数据实锤用的）：把本机关键文件清单 +
    状态 + app.log 尾部传到 worker /clientlog（KV 每用户一份覆盖写）。
    2026-11-26 补 extra：kitset 出图失败时带 版本号/异常 traceback/kitset 目录文件
    头（KDX1 与否）——TB 实锤 app.log 不存在时上报恒空，黑盒没法查。
    失败静默——诊断通道绝不能反过来制造新问题。"""
    try:
        d = wp("")
        files = {}
        for fn in ("auth_token.json", "xlsx_ts.txt", "data.xlsx", "price.xlsx",
                   "subsidy.xlsx", "payload.json", "stocklive.json", "app.log"):
            try:
                p = os.path.join(d, fn)
                if os.path.isfile(p):
                    files[fn] = os.path.getsize(p)
            except OSError:
                pass
        tail = ""
        lp = os.path.join(d, "app.log")
        if os.path.isfile(lp):
            tail = io.open(lp, encoding="utf-8", errors="ignore").read()[-6000:]
        st = state.read_state()
        body = {"reason": reason, "files": files,
                "state": {k: st.get(k) for k in
                          ("status", "msg", "price_at", "stock_at", "data_alert")},
                "log": tail}
        if extra:
            try:
                body["extra"] = json.dumps(extra, ensure_ascii=False, default=str)[:6000]
            except Exception:
                pass
        cloud_req("/clientlog", "POST", body, timeout=30)
    except Exception:
        pass


def _cloud_token():
    """页面登录态镜像，调 worker 用。auth_token.json 兼容两种格式：
    页面 /api/token POST 的是 JSON {"u","token","role"...}；裸 token 字符串也认。"""
    try:
        with io.open(wp("auth_token.json"), encoding="utf-8") as f:
            raw = f.read().strip()
        if not raw:
            return ""
        try:
            d = json.loads(raw)
            if isinstance(d, dict):
                return str(d.get("token") or "").strip()
        except Exception:
            pass
        return raw
    except Exception:
        return ""


_PROXY_BAD = [0.0]          # 代理连挂的话 5 分钟内不再试（免得每个请求都白等一次）


# ---------------- 令牌有效期 / 自动续期（2026-11-09） ----------------
# 背景：worker 发的登录令牌 30 天到期，人和子账号每 30 天被踢出去一次（CI 更惨，直接断数据）。
# 现在的口径：人用的令牌剩 7 天内静默续期（滚动 30 天，日常永不掉线）；
# 机器账号（CI）发永久令牌（exp="0"），不参与续期。
def _token_exp(tok):
    """从令牌里读 exp（毫秒字符串，"0"=永久）。读不出返回 None。"""
    try:
        raw = base64.b64decode(str(tok) + "=" * (-len(str(tok)) % 4)).decode("utf-8")
        parts = raw.split("|")
        if len(parts) in (3, 4):
            return str(parts[1])
    except Exception:
        pass
    return None


def token_days_left(tok=None):
    """还剩几天（9999=永久；None=读不出）。"""
    exp = _token_exp(tok or _cloud_token())
    if exp is None:
        return None
    if exp == "0":
        return 9999
    try:
        return (int(exp) - time.time() * 1000) / 86400000.0
    except Exception:
        return None


def renew_token_bg(log=None):
    """剩 ≤7 天时静默续期。失败只记日志，绝不打扰用户（登录态还能用就继续用）。"""
    tok = _cloud_token()
    if not tok:
        return
    left = token_days_left(tok)
    if left is None or left > 7:
        return
    j, err = cloud_req("/renew", "POST", {})
    if not j or not j.get("ok") or not j.get("token"):
        if log:
            log("[令牌] 自动续期失败：%s（不影响使用，下次启动再试）"
                % (err or (j or {}).get("msg") or "接口没返回"))
        return
    try:
        p = wp("auth_token.json")
        d = {}
        try:
            with io.open(p, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            d = {}
        if not isinstance(d, dict):
            d = {}
        d["token"] = j["token"]
        d["renewed_at"] = int(time.time())
        with io.open(p, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        if log:
            log("[令牌] 已自动续期：剩 %.1f 天 → 30 天" % max(left, 0))
    except Exception as e:
        if log:
            log("[令牌] 续期写盘失败：%s" % e)


def cloud_req(path, method="GET", obj=None, timeout=90, progress=None):
    """调云端 worker（带页面登录态）。返回 (dict|None, err|None)。
    2026-11-01：settings.json 配了 net_proxy（"auto"=自动探测本机代理端口）就先走代理，
    代理网络层失败自动退直连（HTTP 4xx/5xx 不算网络失败，照常返回不重试）。
    2026-11-05：progress(got_bytes, total_bytes) 边下边报——大包（表格 20MB）不再干转圈。"""
    tok = _cloud_token()
    if not tok:
        return None, "还没有登录态（页面没登录过）"
    body = json.dumps(obj).encode("utf-8") if obj is not None else None
    px = None
    try:
        from paths import net_proxy as _npx
        px = _npx()
    except Exception:
        px = None
    if px and time.time() - _PROXY_BAD[0] < 300:
        px = None

    def _read(r):
        if not progress:
            return json.loads(r.read().decode("utf-8"))
        try:
            total = int(r.headers.get("Content-Length") or 0)
        except Exception:
            total = 0
        buf, got = [], 0
        while True:
            chunk = r.read(262144)
            if not chunk:
                break
            buf.append(chunk)
            got += len(chunk)
            try:
                progress(got, total)
            except Exception:
                pass
        return json.loads(b"".join(buf).decode("utf-8"))

    def _do(use_px):
        req = urllib.request.Request(CLOUD_HOST + path, data=body, method=method)
        req.add_header("X-Token", tok)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", _CLOUD_UA)
        req.add_header("Origin", CLOUD_HOST)
        req.add_header("Referer", CLOUD_HOST + "/")
        with urlopen_ssl(req, timeout=timeout, proxy=use_px) as r:
            return _read(r)

    last_err = None
    for use_px in ((px, None) if px else (None,)):
        try:
            j = _do(use_px)
            # 2026-10-31 云端写入配额（KV 每天 1000 次写上限）：非 GET 记一次，面板上看得见
            if method != "GET":
                try:
                    import extras
                    extras.quota_bump(1)
                except Exception:
                    pass
            return j, None
        except urllib.error.HTTPError as e:
            try:
                j = json.loads(e.read().decode("utf-8"))
                return (j, None) if isinstance(j, dict) else (None, "HTTP %d" % e.code)
            except Exception:
                return None, "HTTP %d" % e.code
        except Exception as e:
            last_err = e
            if use_px:
                _PROXY_BAD[0] = time.time()
                try:
                    state.LOG.append("云端走代理失败（%s），退直连重试" % str(e)[:80])
                except Exception:
                    pass
    return None, str(last_err)


def yy_alert_push(msg, log=None):
    """用友自动登录失败 → 上报云端告警（管理号软件轮询 /yyalert 能看到）。
    2026-10-08 用户口径：密码不对了要通知管理账户。失败只记日志，不影响主流程。"""
    def _f():
        j, err = cloud_req("/yyalert", "POST",
                           {"msg": "用友登录失败：%s" % msg}, timeout=30)
        if err or not j or not j.get("ok"):
            (log or state.LOG.append)("⚠ 告警上报云端失败：%s" % (err or (j or {}).get("msg")))
        else:
            (log or state.LOG.append)("已上报云端告警（管理号会收到）：%s" % msg)
    try:
        threading.Thread(target=_f, daemon=True).start()
    except Exception:
        pass


def yy_alert_poll():
    """管理号轮询云端告警：有新告警（ts 比已知的大）→ 存进 STATE，
    页面 30 秒轮询 /api/state 时读 alert_ts/alert_msg 亮横幅。只管 admin。
    2026-10-10 两条规定（用户反馈：自己机器的告警弹回自己、重启后陈年告警又亮）：
    · 本机账号自己推的告警不收（自己推的自己必然知道，弹回纯打扰）；
    · 超过 30 分钟的陈旧告警不收（KV 里那条一直躺着，重启 STATE 归零就会重亮）。"""
    if state.PERM_STATE.get("role") != "admin":
        return
    j, err = cloud_req("/yyalert", "GET", timeout=30)
    if j and j.get("ok"):
        ts = int(j.get("ts") or 0)
        who = str(j.get("by") or "")
        if who and who == state.PERM_STATE.get("u"):
            return                       # 自己机器产生的，自己不用被提醒
        if ts and ts < time.time() - 1800:
            return                       # 超过 30 分钟的陈年告警不再亮牌
        if ts and ts > int(state.STATE.get("alert_ts") or 0):
            msg = str(j.get("msg") or "")
            state.set_state(alert_ts=ts, alert_msg=msg + ("（来自 %s）" % who if who else ""))
            state.LOG.append("🔔 用友告警：%s" % msg)


# ---------------- 定死发全国名单（2026-11-21 管理号令：全局共享，子用户机器也能拉到） ----------------
def natf_pull(log=None):
    """拉全局定死发全国名单（任何登录账号都能拉）。失败返回 None，不拦主流程。"""
    try:
        j, err = cloud_req("/natf", "GET", timeout=30)
        if err or not j or not j.get("ok"):
            return None
        return j.get("natf") or {}
    except Exception:
        return None


def natf_push(model, on, log=None, fee=None):
    """管理号写一条（worker 端校验 admin）。返回 (natf|None, err)。
    2026-12-02 用户令「我要定运费」：fee=运费数字随条目上云（老 worker 忽略该字段
    不报错，值回落 1=默认 100）。"""
    _body = {"c": model, "on": bool(on)}
    try:
        if fee is not None:
            _body["fee"] = max(0, int(round(float(fee))))
    except Exception:
        pass
    j, err = cloud_req("/natf", "POST", _body, timeout=30)
    if err or not j or not j.get("ok"):
        return None, err or (j or {}).get("msg") or "推送失败"
    return j.get("natf") or {}, None


# ---------------------------------------------------------------- 拿货价加价（2026-11-26）
_MK_CACHE = {"at": 0.0, "v": 0}


def markup_get(refresh=False):
    """当前登录者的拿货价加价（元，0=不加）。worker GET /mk 查询，本机缓存 10 分钟。
    铁律（用户令「子用户看不到我的任何加价」）：这个值只在本机后端用——组包时把
    拿货价六档加上它、再喂给页面；页面 JS 永远拿不到这个数，界面也没有任何
    「原价/加价」痕迹。管理号恒 0（看原价）。拉取失败沿用旧值，绝不让价格消失。"""
    now = time.time()
    if not refresh and now - _MK_CACHE["at"] < 600:
        return _MK_CACHE["v"]
    j, err = cloud_req("/mk", "GET", timeout=30)
    if err or not j or not j.get("ok"):
        return _MK_CACHE["v"]
    try:
        v = max(0, int(round(float(j.get("mk") or 0) * 100)) / 100)
    except Exception:
        v = 0
    _MK_CACHE["at"] = now
    _MK_CACHE["v"] = v
    return v


def stock_push_cloud(log):
    """管理号拉完用友 → 整包上传云端，全员共享。失败只记日志，不影响本机。"""
    with state.STOCK_LOCK:
        obj = {"ts": state.STOCK.get("ts"), "rows": state.STOCK.get("rows"), "stock": state.STOCK.get("stock"),
               "sbc": state.STOCK.get("sbc") or None,
               "mo2meta": state.STOCK.get("mo2meta") or None}
    j, err = cloud_req("/stockcloud", "POST", obj, timeout=180)
    if err or not j or not j.get("ok"):
        log("⚠ 库存上传云端失败（子账号拿不到这次的更新）：%s" % (err or (j or {}).get("msg")))
    else:
        log("库存已上传云端（%.1f MB），子账号自动共享" % (j.get("mb") or 0))


def _ts_key(ts):
    """时间戳统一成可字典序比较的键（2026-10-14 体检 P1-A1 跨年修复）：
    旧格式 %m-%d %H:%M 无年份，12 月的 "12-31" 和 1 月的 "01-02" 裸比较会判成
    「云端没更新」→ 库存同步从元旦起全部静默失效。旧格式一律视为最旧，
    第一次云端带新年份的数据来时就强制同步一次，之后双方都是新格式。"""
    s = str(ts or "")
    return s if (len(s) > 5 and s[4:5] == "-") else "0000-" + s


def stock_cloud_peek():
    """轻量探云端库存时间戳（给自动轮询用，不拉大数据）。
    返回云端 ts 字符串 / None（网络或数据问题）。"""
    j, err = cloud_req("/stockmeta", "GET", timeout=30)
    if j and j.get("ok"):
        return str(j.get("ts") or "")
    return None


def stock_pull_cloud(log, force=True):
    """子账号：不从用友拉（没有登录态），直接取管理号共享的云端库存。
    force=False（自动轮询用）：云端 ts 跟本地一样就什么都不做（省流量、不打扰）；
    变了才拉全量、落盘、并 bump rev 让页面无感刷新。"""
    if not force:
        cloud_ts = stock_cloud_peek()
        if not cloud_ts:
            return                        # 探测失败：静默，下轮再说
        with state.STOCK_LOCK:
            local_ts = state.STOCK.get("ts") or ""
        if _ts_key(cloud_ts) <= _ts_key(local_ts):
            # 2026-11-05：没新数据也把「云端最新抓取时间」显示出来（管理号/子账号同一个时间）
            try:
                if (state.STATE.get("stock_at") or "") != cloud_ts:
                    state.set_state(stock_at=cloud_ts)
            except Exception:
                pass
            return                        # 云端没有比本地更新的东西（2026-10-09 改成比先后；2026-10-14 兼容跨年）
        log("云端库存有更新（%s → %s），自动同步…" % (local_ts or "无", cloud_ts))
    log("正在从云端同步库存（管理号共享的用友实时数据）…")
    state.set_state("running", "正在从云端同步库存…")
    j, err = cloud_req("/stockcloud", "GET", timeout=180)
    if err:
        state.set_state("error", "云端库存同步失败：%s" % err)
        return
    if not j or not j.get("ok") or not isinstance(j.get("stock"), dict):
        state.set_state("error", (j or {}).get("msg") or "云端还没有库存数据（等管理号更新一次）")
        return
    with state.STOCK_LOCK:
        state.STOCK = {"ts": j.get("ts"), "rows": j.get("rows") or 0, "stock": j["stock"],
                       "sbc": j.get("sbc") or None, "mo2meta": j.get("mo2meta") or None}
    # 2026-11-21 停补丁：云端库存还没带组织字段，按本地仓名→组织对照表补 o
    # （皓群货盘的价格跟组织走；CI 推版后云端自带 o，这层自动闲置）
    state.stock_enrich_org()
    state.stock_save()
    ts = j.get("ts") or ""
    log("云端库存同步完成：%s 行（%s）" % (j.get("rows") or 0, ts))
    state._STK_DETAIL[0] = "从云端同步 %s 行（管理号共享）" % (j.get("rows") or 0)
    if force:
        state.set_state("done", "库存已同步（云端共享 · %s）" % ts, stock_at=ts)
    else:
        # 自动轮询：bump rev 触发页面无感重载（reloadAll 会重新取 /api/stock）
        state.set_state("done", "库存已自动同步（云端共享 · %s）" % ts,
                        stock_at=ts, rev=state.STATE.get("rev", 0) + 1)


def par_pull_cloud(log):
    """官网参数云库拉取（2026-11-10「搜索就能看到是直驱还是变频」+ 文案参数复用）：
    GET /par 全量 {型号:{参数名:值}} → 落 par_cloud.json（数据根）。
    payload.api_data_bytes 每次组包时把 电机类型 注进 rows.motor（卡片胶囊+搜索），
    copywriter 生成文案前优先查这份参数，命中就不再爬官网。"""
    j, err = cloud_req("/par", "GET", timeout=120)
    if err or not j or not j.get("ok"):
        log("⚠ 云端参数库拉取失败（胶囊/文案复用暂不可用）：%s" % (err or (j or {}).get("msg")))
        return 0
    pars = j.get("pars") or {}
    if not pars:
        log("云端参数库还是空的（等补抓脚本跑完上传）")
        return 0
    with io.open(wp("par_cloud.json"), "w", encoding="utf-8") as f:
        json.dump({"up": j.get("up") or 0, "by": j.get("by") or "", "n": len(pars),
                   "pars": pars, "at": time.time()}, f, ensure_ascii=False)
    try:
        import payload as _pl
        _pl.invalidate_data()          # /api/data 下次组包就带上 motor
    except Exception:
        pass
    log("云端参数库已同步：%d 个型号" % len(pars))
    return len(pars)


def _ver_gt(a, b):
    """版本号比较：'2.7.2' > '2.7.1'。"""
    def nums(s):
        return [int(x) for x in re.findall(r"\d+", str(s) or "")]
    try:
        return nums(a) > nums(b)
    except Exception:
        return False


def kit_fetch_cloud(rel, timeout=20):
    """官网图云库直取（2026-11-10 任务25 R2 图库）：GET /kitimg2/<型号>/<相对路径>
    公开读（worker 免登录路由），返回 (bytes|None, err|None)。404 = 云端没这张（正常回落）。
    rel 形如 'BCD-251WBIU1/官网/xxx.jpg' 或 'BCD-251WBIU1/src_1.jpg'（R2 键 gw/ 前缀由 worker 补）。"""
    import urllib.parse
    from paths import net_proxy as _npx
    q = urllib.parse.quote(rel, safe="/()")
    px = None
    try:
        px = _npx()
    except Exception:
        px = None

    def _do(use_px):
        req = urllib.request.Request(CLOUD_HOST + "/kitimg2/" + q, method="GET")
        req.add_header("User-Agent", _CLOUD_UA)
        with urlopen_ssl(req, timeout=timeout, proxy=use_px) as r:
            return r.read()

    last = None
    for use_px in ((px, None) if px else (None,)):
        try:
            return _do(use_px), None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None, "noimg"
            last = "HTTP %d" % e.code
            if use_px:
                _PROXY_BAD[0] = time.time()
        except Exception as e:
            last = str(e)
            if use_px:
                _PROXY_BAD[0] = time.time()
    return None, last


def kit_list_cloud(model, timeout=20):
    """某型号在云端 R2 图库里的键清单（2026-11-10 用户令「顺序错了，是先去 R2 云端找
    没有再去爬」）：GET /kitidx?m=<型号> → {ok, keys:["官网/01.png", "src_2.jpg", ...]}。
    免登录公开读（同 /kitimg2），客户端只在「本地没图」时问一次，量很小。
    返回 (list|None, err|None)：云端没这个型号 = ([], None)；网络/服务异常 = (None, err)。"""
    import urllib.parse
    j, err = cloud_req("/kitidx?m=" + urllib.parse.quote(str(model or ""), safe="()"),
                       "GET", timeout=timeout)
    if err or not j:
        return None, err or "neterr"
    if not j.get("ok"):
        return None, str(j.get("msg") or j.get("err") or "bad")
    return [str(k) for k in (j.get("keys") or []) if k], None


def kit_probe_cloud(rel, timeout=15):
    """官网图存在性探测（2026-11-10 任务25 R2 图库）：GET /kitup?k=<rel> → True/False/None。
    None = 探测失败（网络/未登录），调用方当「不确定」处理（同步时宁可跳过别硬传）。"""
    import urllib.parse
    j, err = cloud_req("/kitup?k=" + urllib.parse.quote(rel, safe="/()"), "GET", timeout=timeout)
    if err or not j or not j.get("ok"):
        return None
    return bool(j.get("has"))


def kit_push_cloud(rel, data, ctype="image/jpeg", timeout=90):
    """官网图上传（2026-11-10 任务25 R2 图库）：POST /kitup?k=<rel> body=原始字节。
    返回 (ok, err)。走 /kitup 鉴权路由（管理号或勾了 addimg 的账号）。"""
    import urllib.parse
    tok = _cloud_token()
    if not tok:
        return False, "还没有登录态"
    px = None
    try:
        from paths import net_proxy as _npx
        px = _npx()
    except Exception:
        px = None

    def _do(use_px):
        req = urllib.request.Request(CLOUD_HOST + "/kitup?k=" + urllib.parse.quote(rel, safe="/()"),
                                     data=data, method="POST")
        req.add_header("X-Token", tok)
        req.add_header("Content-Type", ctype or "application/octet-stream")
        req.add_header("User-Agent", _CLOUD_UA)
        with urlopen_ssl(req, timeout=timeout, proxy=use_px) as r:
            return json.loads(r.read().decode("utf-8"))

    last = None
    for use_px in ((px, None) if px else (None,)):
        try:
            j = _do(use_px)
            if j.get("ok"):
                return True, None
            return False, j.get("msg") or "云端拒收"
        except urllib.error.HTTPError as e:
            try:
                j = json.loads(e.read().decode("utf-8"))
                return False, j.get("msg") or ("HTTP %d" % e.code)
            except Exception:
                last = "HTTP %d" % e.code
            if use_px:
                _PROXY_BAD[0] = time.time()
        except Exception as e:
            last = str(e)
            if use_px:
                _PROXY_BAD[0] = time.time()
    return False, last


_KIT_IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")
# 云端图库收录的抓取图子目录（2026-11-10 用户令全型号补图）
# 2026-11-16 用户令「所有的都抓取放到 R2 里面」：中关村也进清单（原漏，只传官网/欣盛）
_KIT_SRC_SUBS = ("官网", "欣盛", "中关村")


def result_push_cloud(model, log=None):
    """成品三件套上云（2026-11-24 用户令「不是全部图，而是数据跟选好的首图跟尺寸
    上传就好了」）：kitset/<型号>/ 的 info.json（参数数据）+ product.png（选好的
    首图）+ sizeimg.jpg（尺寸图）→ POST /kitup 存 R2（键 <型号>/...，覆盖同键）。
    换台电脑生成同型号：_r2_pull 从 R2 拉回三件套直接落盘，首图/尺寸图/参数全
    现成，不再找图不烧 AI。返回 (n_ok, err|None)。"""
    log = log or (lambda s: None)
    try:
        import kitset as _ks
        md = _ks.model_dir(model)
    except Exception as e:
        return 0, "型号目录不可用：%r" % e
    _nm = os.path.basename(md.rstrip("\\/"))
    files = [
        ("info.json", "application/json"),
        ("product.png", "image/png"),
        ("sizeimg.jpg", "image/jpeg"),
    ]
    n = 0
    _err = None
    for fn, ct in files:
        fp = os.path.join(md, fn)
        if not os.path.isfile(fp):
            continue
        try:
            with io.open(fp, "rb") as f:
                data = f.read()
            okk, err = kit_push_cloud("%s/%s" % (_nm, fn), data, ct)
            if okk:
                n += 1
                log("成品上云：%s/%s（%.1f KB）" % (_nm, fn, len(data) / 1024.0))
            else:
                _err = "%s: %s" % (fn, err)
                log("⚠ 成品上云失败 %s/%s：%s" % (_nm, fn, err))
        except Exception as e:
            _err = "%s: %r" % (fn, e)
            log("⚠ 成品上云异常 %s/%s：%r" % (_nm, fn, e))
    if n == 3:
        log("成品三件套已全部上云（换电脑生成同型号直接复用）")
    return n, _err


def ask_result_upload(model):
    """生成完成弹确认条（2026-11-24 用户令「跳一个弹窗上传」）：evaluate_js 调前端
    askResultUpload('<型号>')，用户点「上传」→ js_api.result_upload_yes →
    result_push_cloud；点「跳过」/不理会（10 秒自动消失）→ 不传。后台线程调用，
    不阻塞出图流程。"""
    try:
        import webview as _wv
        if not _wv.windows:
            return
        _m = str(model or "").replace("\\", "\\\\").replace("'", "\\'")
        _wv.windows[0].evaluate_js("window.askResultUpload && window.askResultUpload('%s');" % _m)
    except Exception:
        pass


def result_upload_async(model):
    """成品三件套后台静默上云入口（2026-12-01 用户令「不要每次都确认，直接传」）：
    有登录态就直接传，不再弹 2026-11-24 的确认条（ask_result_upload / 前端
    askResultUpload 链路保留但已无人调用）。子账号无 /kitup 权限时
    result_push_cloud 自然失败不炸。"""
    import threading as _th

    def _go():
        try:
            if _cloud_token():
                result_push_cloud(model, log=lambda s: print("[成品上云]", s))
        except Exception:
            pass

    _th.Thread(target=_go, daemon=True).start()



def kit_local_images():
    """本机 kitset 里可上云的抓取图清单：每个型号的 官网/**、欣盛/**（仅图片）
    + 根级 src_*.jpg，返回 [相对键（'型号/官网/x.jpg'，即 R2 键）]。"""
    try:
        import kitset
        root = kitset.kit_root()
    except Exception:
        return []
    out = []
    if not os.path.isdir(root):
        return out
    for m in sorted(os.listdir(root)):
        md = os.path.join(root, m)
        if not os.path.isdir(md):
            continue
        for sub in _KIT_SRC_SUBS:
            sd = os.path.join(md, sub)
            if os.path.isdir(sd):
                for r0, _d, fs in os.walk(sd):
                    rel = os.path.relpath(r0, md).replace("\\", "/")
                    for f in fs:
                        lf = f.lower()
                        if f.startswith(".") or not lf.endswith(_KIT_IMG_EXT):
                            continue
                        out.append("%s/%s/%s" % (m, rel, f))
        for f in os.listdir(md):
            lf = f.lower()
            if lf.startswith("src_") and lf.endswith((".jpg", ".jpeg", ".png")):
                out.append("%s/%s" % (m, f))
    return out


def kitset_root_for_sync():
    """kit_sync_cloud 用的型号根目录（与 kit_local_images 同源）"""
    import kitset as _ks
    return _ks.kit_root()


def kit_sync_cloud(log):
    """官网图云同步（2026-11-10 任务25，挂在「全部更新」末尾）：
    本机清单 → POST /kitexists 批量探测（500 键一批）→ 只传缺的。
    管理号机器才推（/kitup 校验 admin/addimg）；返回 (n_push, err|None)。
    2026-11-20 补型号闸（335WLLFDEDBXU1/400WLLTDEDS9U1 实锤）：抓错页的脏图会跟着
    上云污染全端——只传 info.json 存在且过 pubwork._model_mismatch 的型号；
    没有 info.json（图来自 R2 直拉/手工放）的不传，云端本来就有的不缺。"""
    rels = kit_local_images()
    if not rels:
        return 0, "本机没有官网图"
    try:
        import pubwork as _pw2, json as _json2
        _root = kitset_root_for_sync()
        _bad = set()
        for _m in os.listdir(_root):
            _ij = os.path.join(_root, _m, "info.json")
            if os.path.isfile(_ij):
                try:
                    _inf = _json2.load(io.open(_ij, encoding="utf-8"))
                except Exception:
                    _bad.add(_m); continue
                if _pw2._model_mismatch(_inf, _m):
                    _bad.add(_m)
            else:
                _bad.add(_m)   # 没 info.json = 来源无法自证，宁缺勿错
        if _bad:
            rels = [r for r in rels if r.split("/", 1)[0] not in _bad]
    except Exception:
        pass
    missing = []
    for i in range(0, len(rels), 500):
        j, err = cloud_req("/kitexists", "POST", {"keys": rels[i:i + 500]}, timeout=120)
        if err or not j or not j.get("ok"):
            return 0, err or (j or {}).get("msg")
        missing.extend(j.get("missing") or [])
    if not missing:
        log("官网图云同步：云端已齐（%d 张）" % len(rels))
        return 0, None
    n_ok = 0
    fails = []
    try:
        import kitset as _ks
        root = _ks.kit_root()
    except Exception:
        return 0, "kitset 根不可用"
    for rel in missing:
        fp = os.path.join(root, rel.replace("/", os.sep))
        try:
            if not os.path.isfile(fp):
                continue
            with io.open(fp, "rb") as f:
                data = f.read()
            ext = fp.rsplit(".", 1)[-1].lower()
            ct = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
                  "webp": "image/webp", "gif": "image/gif"}.get(ext, "application/octet-stream")
            okk, err = kit_push_cloud(rel, data, ct)
            if okk:
                n_ok += 1
            else:
                fails.append("%s:%s" % (rel, err))
        except Exception as e:
            fails.append("%s:%r" % (rel, e))
    if fails:
        log("⚠ 官网图上传 %d/%d 张失败（下次同步重试）：%s" % (
            len(fails), len(missing), "；".join(fails[:3])))
    log("官网图云同步：新传 %d 张（云端补齐，本机共 %d 张）" % (n_ok, len(rels)))
    return n_ok, None


def kit_push_model(model, log=None):
    """单型号抓取图上云（2026-11-16 用户令「所有的都抓取放到 R2 里面」）：
    kitset/<型号>/{官网,欣盛,中关村} 的图 → /kitexists 探测 → 只传缺的。
    挂在抓图落盘后异步跑，失败不打扰出图。返回 (n_push, err|None)。"""
    log = log or (lambda s: None)
    if not _cloud_token():
        return 0, None
    try:
        import kitset as _ks
        md = _ks.model_dir(model)
    except Exception:
        return 0, None
    if not os.path.isdir(md):
        return 0, None
    rels, paths = [], {}
    for sub in _KIT_SRC_SUBS:
        sd = os.path.join(md, sub)
        if not os.path.isdir(sd):
            continue
        for f in sorted(os.listdir(sd)):
            if f.startswith(".") or not f.lower().endswith(_KIT_IMG_EXT):
                continue
            rel = "%s/%s/%s" % (model, sub, f)
            rels.append(rel)
            paths[rel] = os.path.join(sd, f)
    if not rels:
        return 0, None
    missing = []
    for i in range(0, len(rels), 500):
        j, err = cloud_req("/kitexists", "POST", {"keys": rels[i:i + 500]}, timeout=120)
        if err or not j or not j.get("ok"):
            return 0, err or (j or {}).get("msg")
        missing.extend(j.get("missing") or [])
    if not missing:
        return 0, None
    n = 0
    for rel in missing:
        fp = paths.get(rel)
        try:
            if not fp or not os.path.isfile(fp):
                continue
            with io.open(fp, "rb") as f:
                data = f.read()
            ext = fp.rsplit(".", 1)[-1].lower()
            ct = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
                  "webp": "image/webp", "gif": "image/gif"}.get(ext, "application/octet-stream")
            okk, _e = kit_push_cloud(rel, data, ct)
            if okk:
                n += 1
        except Exception:
            pass
    if n:
        log("本型号新图已上云：%d 张" % n)
    return n, None


# ---------------- 数据链路哨兵（2026-10-24）----------------
# 背景：kdocs/用友 cron 挂了、或云端不可达时，软件只是安静地显示旧数据，没人知道。
# 信号：① /xlsxmeta 探测连续失败（网络/接口挂）；② xlsxlive.up（kdocs 每小时 :40 一轮，
#   CI 内容没变也走 /xlsxping 报到）停在 3 小时前；③ stocklive.up（用友每 30 分钟一轮）
#   停在 2 小时前。各自带营业窗口保护（开跑几小时后才报，防清晨误报）。
# 写进 state.data_alert → 前端 30 秒轮询亮红条；恢复自动清。写额度零增加（不进 KV）。
_PROBE_FAIL = [0]                    # [n] 用列表躲 global
def _in_business(now=None):
    """告警窗口：kdocs 8:40-23:40（11:40 后才报）∪ 用友 10:30-23:00（13:30 后才报）"""
    t = time.localtime(now if now is not None else time.time())
    hm = t.tm_hour * 60 + t.tm_min
    kd = 8*60+40 <= hm <= 23*60+40 and hm >= 11*60+40
    yy = 10*60+30 <= hm <= 23*60 and hm >= 13*60+30
    return kd, yy

def _sentinel_put(msg):
    from state import set_state as _ss, STATE as _ST
    if _ST.get("data_alert", "") != msg:
        _ss(data_alert=msg)

def _stale_msg(tag, up_ms, hours):
    import time as _t
    return "%s定时任务自 %s 起没有成功跑批（可能停了，现在显示的是旧数据）" % (
        tag, _t.strftime("%m-%d %H:%M", _t.localtime(up_ms / 1000)))

def _data_sentinel(j, err, ts):
    import time as _t
    from state import STATE as _ST
    cur = _ST.get("data_alert", "")
    if err or not j:                 # 探测失败：连续 3 次（约 3 分钟）才报，抖一下不吓人
        _PROBE_FAIL[0] += 1
        if _PROBE_FAIL[0] >= 3 and not cur:
            _sentinel_put("云端数据探测连续 %d 次失败（%s），云端可能不可达" % (_PROBE_FAIL[0], err or "无响应"))
        return
    _PROBE_FAIL[0] = 0
    _, yyok = _in_business()
    msgs = []
    # ① kdocs 跑批停摆（up 停 3h+ 且在告警窗口）
    try:
        up = int((j.get("up") if isinstance(j, dict) else 0) or 0)
        if up and _t.time() * 1000 - up > 3 * 3600 * 1000 and yyok:
            msgs.append(_stale_msg("金山表格", up, 3))
    except Exception:
        pass
    # ② 用友跑批停摆（up 停 2h+ 且在告警窗口；管理号机器才探得到——子账号 /stockmeta 也开放，一并看）
    try:
        js, errs = cloud_req("/stockmeta", "GET", timeout=30)
        up2 = int((js or {}).get("up") or 0) if (js and js.get("ok")) else 0
        if up2 and _t.time() * 1000 - up2 > 2 * 3600 * 1000 and yyok:
            msgs.append(_stale_msg("用友库存", up2, 2))
    except Exception:
        pass
    # ③ GitHub 令牌临期提醒（2026-11-06 用户令「快过期了要通知我啊」）：本机触发器
    #   每次调 GitHub 都会把令牌过期时间落到 pat_expiry.json；剩 7 天内亮提醒——
    #   令牌一过期三层触发全瘫（11-05 实锤），必须提前换。
    try:
        _pe = json.loads(io.open(wp("pat_expiry.json"), encoding="utf-8").read() or "{}")
        _exp = float(_pe.get("utc_ts") or 0)
        if _exp:
            _left = (_exp - _t.time()) / 86400.0
            if 0 < _left <= 7:
                msgs.append("GitHub 令牌 %s 过期（还剩 %.0f 天），到期抓取会全停——提前在 GitHub 重新生成并更新" % (
                    _t.strftime("%m-%d", _t.localtime(_exp)), _left))
    except Exception:
        pass
    if msgs:
        _sentinel_put("；".join(msgs))
    elif cur:
        _sentinel_put("")


_sync_fail = {"ts": "", "at": 0.0}   # 2026-10-26：同步失败退避记录（同 ts 10 分钟内不重试）

_XLSX_FILES = ("data.xlsx", "price.xlsx", "subsidy.xlsx")   # 云端整包里的三件套


def _fts_load():
    """本机每件表格的内容指纹（2026-11-05 增量同步用）。读不到返回 {}——那时会全拉一次建基线。"""
    try:
        d = json.loads(io.open(wp("xlsx_fts.json"), encoding="utf-8").read() or "{}")
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _fts_save(d):
    try:
        io.open(wp("xlsx_fts.json"), "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False))
    except Exception:
        pass


def _cloud_time(j, fallback=""):
    """云端最近一次抓取时间（/xlsxmeta 的 up，毫秒时间戳）→ "YYYY-MM-DD HH:MM"。
    2026-11-05 用户令：不管子账号还是管理号，侧栏显示的都必须是**云端抓取时间**，
    不是本机重建时间（否则同一份数据两台机显示两个时间，子账号看着像没更新）。"""
    try:
        up = int((j or {}).get("up") or 0)
    except Exception:
        up = 0
    if up > 0:
        try:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(up / 1000.0))
        except Exception:
            pass
    return fallback


def sync_xlsx_cloud(log, touch=False):
    """从云端同步金山表格（2026-10-09 v2.8 全云端口径；2026-11-05 改增量拉取）：
    轻探 /xlsxmeta（ts=整包哈希，fts=每件表格各自的内容指纹）→
    **只拉指纹变了/本地缺的那几件**（/xlsxcloud?f=price）→ 落盘 → 重建 → 记 ts。
    原来任一文件变就整包重拉 20.9MB（价格表每小时变一次、补贴表 11.9MB 几乎不变），
    现在日常只拉 0.38MB；晚高峰子账号那台不再卡几分钟。
    touch=True（手动「全部更新」）：即使内容没变也算「云端确认过最新」，刷新侧栏时间。
    返回："synced"（同步并重建完成）/ "unchanged"（云端没新东西）/ 其他 = 错误信息。"""
    try:
        j, err = cloud_req("/xlsxmeta", "GET", timeout=30)
        ts = str((j or {}).get("ts") or "") if (j and j.get("ok")) else ""
        _data_sentinel(j, err, ts)          # 数据链路哨兵（2026-10-24）：异常亮牌，正常清牌
        if not ts:
            return "unchanged"           # 云端还没有数据 / 探测失败：当没新东西
        # 2026-11-05：时间一律用云端抓取时间（管理号/子账号显示同一个）
        cat = _cloud_time(j)
        local = ""
        try:
            local = io.open(wp("xlsx_ts.txt"), encoding="utf-8").read().strip()
        except Exception:
            pass
        if ts == local:
            if cat or touch:
                state.set_state(price_at=cat or time.strftime("%Y-%m-%d %H:%M"))
            return "unchanged"
        # 2026-10-26 修：同一 ts 失败过 → 退避 10 分钟。此前失败路径 ts 永不更新，
        # 每 60s 重拉重建且注定再失败（金山表改版=无限白烧云端流量）。
        if ts == _sync_fail["ts"] and time.time() - _sync_fail["at"] < 600:
            return "unchanged"
        # ---- 2026-11-05 增量：先算「这次到底要拉哪几件」----
        cfts = j.get("fts") if isinstance(j.get("fts"), dict) else {}
        lfts = _fts_load()
        if cfts and lfts:
            need = [n for n in _XLSX_FILES
                    if cfts.get(n) and (lfts.get(n) != cfts.get(n) or not os.path.isfile(wp(n)))]
            if not need:
                # ts 变了但三件内容都没变（云端重传了同一份）→ 只记 ts，不白拉、不重建
                with io.open(wp("xlsx_ts.txt"), "w", encoding="utf-8") as f:
                    f.write(ts)
                if cat or touch:
                    state.set_state(price_at=cat or time.strftime("%Y-%m-%d %H:%M"))
                return "unchanged"
        else:
            # 老云端没有 fts / 本机首次（升级上来没基线）→ 全拉一次，顺手把基线建起来
            need = list(_XLSX_FILES)
        if not state._update_lock.acquire(blocking=False):
            return "busy"                # 别的更新正在跑，这轮先不动
        try:
            log("☁ 云端表格有更新（%s…），需要拉：%s" % (ts[:8], ", ".join(need)))
            state.set_state("running", "正在从云端同步表格数据…")
            # 只拉几件就带 ?f=，三件全要才走整包（老云端/排障仍支持）
            q = "/xlsxcloud"
            if len(need) < len(_XLSX_FILES):
                q += "?f=" + ",".join(n[:-5] for n in need)

            _pg = {"t": 0.0}

            def _progress(got, total):
                now = time.time()
                if now - _pg["t"] < 0.8 and (not total or got < total):
                    return              # 限频 0.8s，别把状态区刷爆
                _pg["t"] = now
                try:
                    if total:
                        state.set_state("running", "正在从云端同步表格数据… %.1f/%.1f MB" % (
                            got / 1048576.0, total / 1048576.0))
                    else:
                        state.set_state("running", "正在从云端同步表格数据… 已收 %.1f MB" % (got / 1048576.0))
                except Exception:
                    pass

            # 2026-10-31 晚：晚高峰跨境链路极慢（85 字节的 /xlsxmeta 都要 3.2s），
            # 300s 超时把能拉完的也判死 → 提到 600s，且失败自动重试一次再宣判。
            j2, err2 = cloud_req(q, "GET", timeout=600, progress=_progress)
            if err2 or not j2 or not j2.get("ok"):
                state.set_state("running", "云端响应慢，正在重试同步表格…")
                j2, err2 = cloud_req(q, "GET", timeout=600, progress=_progress)
            if err2 or not j2 or not j2.get("ok"):
                msg = "云端表格同步失败：%s" % (err2 or (j2 or {}).get("msg"))
                _sync_fail.update(ts=ts, at=time.time())   # 退避，防 60s 无限重拉
                state.set_state("error", msg)
                return msg
            files = j2.get("files") or {}
            got_fts = j2.get("fts") if isinstance(j2.get("fts"), dict) else {}
            saved = []
            for name in _XLSX_FILES:
                b64 = files.get(name)
                if not b64:
                    continue
                raw = base64.b64decode(b64)
                if raw[:2] != b"PK":
                    raise RuntimeError("%s 不是有效的表格文件" % name)
                secstore.write_bytes(wp(name), raw)   # 2026-11-26 落盘即加密（KDX1）
                saved.append(name)
            if not saved:
                return "unchanged"
            state.set_state("running", "正在重建数据（云端表格）…")
            rebuild(log)
            with io.open(wp("xlsx_ts.txt"), "w", encoding="utf-8") as f:
                f.write(ts)
            # 指纹跟着更新：只记录「这次真下下来」的那几件（缺的下轮补，绝不虚标）
            for n in saved:
                if got_fts.get(n):
                    lfts[n] = got_fts[n]
            if lfts and got_fts:
                _fts_save(lfts)
            state.set_state("done", "数据已自动同步（云端表格 · %s…）" % ts[:8],
                            price_at=cat or time.strftime("%Y-%m-%d %H:%M"))
            log("云端表格同步完成：%s" % ", ".join(saved))
            return "synced"
        finally:
            state._update_lock.release()
    except Exception as e:
        try:
            # 2026-10-26 修：重建/落盘失败同样退避（同 ts 10 分钟内不重试）
            try:
                _sync_fail.update(ts=ts, at=time.time())
            except Exception:
                pass
            state.LOG.append("云端表格同步异常：%s" % e)
            state.set_state("error", "云端表格同步异常：%s" % e)
        except Exception:
            pass
        return "云端表格同步异常：%s" % e
