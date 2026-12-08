# -*- coding: utf-8 -*-
"""聚水潭（jsh.com）商品源（2026-12-08 用户令「所有找图/参数/说明书全从聚水潭找」）。

结构（对齐 yy_login/yy_transport 成熟模式）：
  登录 = 软件内嵌 JSH_WIN 窗口。自动填表（账密内置 config.JSH_USER/PASS），
  冒验证码时窗口留在登录页让用户手动输入；登录成功抓全部 cookie 落盘复用
  （「免登录」三段式：HttpOnly 会话 cookie 一起存，urllib 直接带 Cookie 头）。
  数据 = 我的商品（pc-goods/my-goods）：搜型号 → 商品档案 → 图/参数/说明书附件。

API 端点发现：聚水潭商品页是微前端（jsh-pc-goods-all），页面数据端点打在子应用
JS 里。登录后先拉 /ylh-cloud-service-base/api/page/app/child-app-config/list
拿子应用入口 → 下载入口 JS → 正则提端点缓存到 jsh_api.json；发现失败退内置候选表。

依赖方向：jsh 独立模块（被 kitset/_gather_info 与 api_post 调用），不 import kitset。
"""
import io
import json
import os
import re
import time
import urllib.parse
import urllib.request

import state
import winref
from config import (JSH_COOKIE_FILE, JSH_ENTRY, JSH_GOODS_PAGE, JSH_PASS,
                    JSH_USER)
from paths import wp

_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


class JshAuthError(Exception):
    """会话失效/未绑定（调用方提示重新登录聚水潭）。"""


# ------------------------------------------------------------------ cookie 存取

def _ck_path():
    return wp(JSH_COOKIE_FILE)


def cookies_save(pairs, log=None):
    try:
        with io.open(_ck_path(), "w", encoding="utf-8") as f:
            json.dump({"ts": time.strftime("%m-%d %H:%M"), "cookies": pairs},
                      f, ensure_ascii=False)
        if log:
            log("已保存聚水潭会话（%d 个 cookie）——之后抓图/参数不再要登录" % len(pairs))
    except Exception as e:
        if log:
            log("聚水潭 cookie 存盘失败：%s" % e)


def cookies_load():
    try:
        with io.open(_ck_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d.get("cookies") or {}
    except Exception:
        return {}


def cookies_clear(log=None):
    try:
        if os.path.isfile(_ck_path()):
            os.remove(_ck_path())
        if log:
            log("已清除聚水潭会话")
    except Exception:
        pass


def _cookie_header():
    return "; ".join("%s=%s" % (k, v) for k, v in cookies_load().items())


# ------------------------------------------------------------------ HTTP 底座

def _req(path, params=None, data=None, headers=None, timeout=30):
    """带会话 cookie 请求 www.jsh.com。返回 (status, body_bytes)。"""
    url = path if path.startswith("http") else "https://www.jsh.com" + path
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    hdrs = {"User-Agent": _UA,
            "Referer": JSH_GOODS_PAGE,
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/plain, */*"}
    ck = _cookie_header()
    if ck:
        hdrs["Cookie"] = ck
    if headers:
        hdrs.update(headers)
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode()
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=body, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def jsh_json(path, params=None, data=None, timeout=30):
    """带 cookie 的 JSON 请求。未登录（401/未登录标志）抛 JshAuthError。"""
    st, body = _req(path, params, data, timeout=timeout)
    try:
        d = json.loads(body.decode("utf-8", "replace"))
    except Exception:
        raise JshAuthError("响应不是 JSON（HTTP %d）" % st)
    if st == 401 or (isinstance(d, dict) and (
            d.get("code") == 401 or "未登录" in str(d.get("errorMsg") or ""))):
        raise JshAuthError("聚水潭会话失效")
    return d


# ------------------------------------------------------------------ 登录态

def logged_in():
    """探针：my-menu 接口返回 success = cookie 还活着。"""
    try:
        d = jsh_json("/rest/auth/my-menu", timeout=15)
        return bool(isinstance(d, dict) and (d.get("success") or d.get("data")))
    except Exception:
        return False


def jsh_capture_cookies(log=None):
    """从 JSH_WIN 抓全部 cookie 存盘（SimpleCookie 列表 → {name: value}）。"""
    try:
        cks = winref.JSH_WIN.get_cookies() or []
    except Exception as e:
        if log:
            log("抓聚水潭 cookie 失败：%s" % e)
        return False
    pairs = {}
    for sc in cks:
        try:
            for name, morsel in sc.items():
                if name and morsel.value:
                    pairs[name] = morsel.value
        except Exception:
            continue
    if pairs:
        cookies_save(pairs, log)
        return True
    return False


def _jsq(s):
    """JS 字符串字面量安全转义（自动填表用）。"""
    return json.dumps(str(s or ""))


def jsh_auto_login(log):
    """JSH_WIN 里自动填聚水潭登录表单（账密内置 config）。
    成功建立会话返回 True；没窗口/表单不对/冒验证码 → False（窗口留着人工登录）。"""
    if winref.JSH_WIN is None:
        return False
    try:
        log("聚水潭会话失效，尝试用内置账号自动登录…")
        try:
            winref.JSH_WIN.load_url(JSH_ENTRY)
        except Exception:
            pass
        # 等登录表单出现（SPA 路由，最多 30 秒）
        on_form = False
        for _ in range(60):
            time.sleep(0.5)
            try:
                if winref.JSH_WIN is None:
                    return False
                r = winref.JSH_WIN.evaluate_js(
                    "!!document.querySelector('input[name=\\'username\\'],input[type=\\'tel\\'],input[type=\\'text\\']')") or ""
                if str(r).lower() == "true":
                    on_form = True
                    break
            except Exception:
                pass
        if not on_form:
            if log:
                log("聚水潭登录页没等到表单（可能已登录或网络慢），窗口留给用户手动操作")
            return False
        # 填表提交（原生 setter 兼容 Vue 受控输入；验证码位留空）
        js = ("(function(){"
              "var u=document.querySelector('input[name=\\'username\\'],input[placeholder*=\\'账号\\'],input[type=\\'tel\\'],input[type=\\'text\\']');"
              "var p=document.querySelector('input[name=\\'password\\'],input[type=\\'password\\']');"
              "if(!u||!p) return 'NOFORM';"
              "var setv=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;"
              "setv.call(u,%s); u.dispatchEvent(new Event('input',{bubbles:true}));"
              "setv.call(p,%s); p.dispatchEvent(new Event('input',{bubbles:true}));"
              "var b=document.querySelector('button[type=\\'submit\\'],.login-btn,button.el-button--primary');"
              "if(b){b.click(); return 'CLICKED';}"
              "var f=u.closest('form'); if(f){f.submit(); return 'SUBMIT';}"
              "return 'NOBTN';})()") % (_jsq(JSH_USER), _jsq(JSH_PASS))
        r = ""
        try:
            r = winref.JSH_WIN.evaluate_js(js) or ""
        except Exception:
            pass
        if log:
            log("聚水潭自动登录提交：%s" % (r or "NOFORM"))
        if r not in ("CLICKED", "SUBMIT"):
            return False
        # 最多等 90 秒确认登录态（冒验证码 → 用户在窗口里手动补验证码再点登录也算）
        for _ in range(180):
            time.sleep(0.5)
            try:
                if winref.JSH_WIN is None:
                    return False
                if logged_in():
                    jsh_capture_cookies(log)
                    log("聚水潭登录成功，会话已存住")
                    return True
            except Exception:
                pass
        return False
    except Exception as e:
        if log:
            log("聚水潭自动登录异常：%s" % e)
        return False


def jsh_login_open(log):
    """拉起 JSH_WIN 让用户登录（后台轮询登录态，成功自动抓 cookie 关窗）。"""
    if winref.JSH_WIN is None:
        if log:
            log("聚水潭窗口不可用（本窗口环境不支持）")
        return
    try:
        winref.JSH_WIN.load_url(JSH_ENTRY)
        winref.JSH_WIN.show()
    except Exception:
        try:
            winref.JSH_WIN.show()
        except Exception:
            pass

    def _watch():
        # 用户可能在窗口里手动输入验证码，等 5 分钟
        for _ in range(600):
            time.sleep(0.5)
            try:
                if winref.JSH_WIN is None:
                    return
                if logged_in():
                    jsh_capture_cookies(log)
                    # 2026-12-08 预热：登录成功立刻探商品端点并缓存（首次抓取零等待）
                    try:
                        discover_goods_api(log)
                    except Exception:
                        pass
                    try:
                        winref.JSH_WIN.hide()
                    except Exception:
                        pass
                    state.set_state("done", "聚水潭已绑定")
                    return
            except Exception:
                pass
    import threading
    threading.Thread(target=_watch, daemon=True).start()


def ensure_login(log):
    """保证有可用会话：cookie 活着 → 直接返回 True；死了 → 自动登录。
    返回 False = 需要人工（窗口已拉起）。"""
    if logged_in():
        return True
    if cookies_load():
        cookies_clear()
    if jsh_auto_login(log):
        return True
    # 自动登录没过（验证码/表单变了）→ 窗口给用户
    if log:
        log("聚水潭需要人工登录：窗口已打开（输入验证码点登录即可，绑定一次管几天）")
    jsh_login_open(log)
    return False


# ------------------------------------------------------------------ 商品端点发现

def _api_cache_path():
    return wp("jsh_api.json")


def _load_api_cache():
    try:
        with io.open(_api_cache_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_api_cache(d):
    try:
        with io.open(_api_cache_path(), "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def discover_goods_api(log):
    """发现「我的商品」数据端点（登录态下）：
    child-app-config → pc-goods 子应用入口 → 入口 HTML/JS 里正则提
    /ylh-cloud-service-goods/... 端点。结果缓存 jsh_api.json。"""
    cache = _load_api_cache()
    if cache.get("list_path") and cache.get("ts", 0) > time.time() - 7 * 86400:
        return cache
    try:
        d = jsh_json("/ylh-cloud-service-base/api/page/app/child-app-config/list",
                     timeout=30)
        cfgs = d.get("data") or []
        if isinstance(cfgs, dict):
            cfgs = cfgs.get("list") or cfgs.get("records") or []
        entry = ""
        for c in cfgs:
            s = json.dumps(c, ensure_ascii=False)
            if "pc-goods" in s or "goods" in str(c.get("path") or ""):
                entry = (str(c.get("entry") or c.get("url") or c.get("index") or "")
                         or "")
                if entry:
                    break
        if entry and entry.startswith("/"):
            entry = "https://www.jsh.com" + entry
        if log:
            log("聚水潭商品子应用入口：%s" % (entry or "未发现"))
        if entry:
            st, body = _req(entry, timeout=40)
            txt = body.decode("utf-8", "replace")
            eps = set(re.findall(r'["\'](/ylh-cloud-service-goods/[a-zA-Z0-9/_.-]{4,90})["\']', txt))
            if not eps:
                # 入口是 HTML → 再抓它引用的 JS
                for jsu in re.findall(r'src="([^"]+\.js[^"]*)"', txt)[:8]:
                    if jsu.startswith("//"):
                        jsu = "https:" + jsu
                    elif jsu.startswith("/"):
                        jsu = "https://www.jsh.com" + jsu
                    elif not jsu.startswith("http"):
                        jsu = entry.rsplit("/", 1)[0] + "/" + jsu
                    try:
                        _st2, b2 = _req(jsu, timeout=60)
                        eps |= set(re.findall(
                            r'["\'](/ylh-cloud-service-goods/[a-zA-Z0-9/_.-]{4,90})["\']',
                            b2.decode("utf-8", "replace")))
                    except Exception:
                        continue
            if eps:
                list_path = _pick_list_endpoint(eps, log)
                cache.update({"ts": time.time(), "entry": entry,
                              "endpoints": sorted(eps)[:200],
                              "list_path": list_path})
                _save_api_cache(cache)
                if log:
                    log("聚水潭商品端点已发现：%s（共 %d 个端点入缓存）"
                        % (list_path, len(eps)))
                return cache
    except Exception as e:
        if log:
            log("聚水潭端点发现失败（退内置候选）：%s" % e)
    cache.setdefault("list_path", "")
    return cache


def _pick_list_endpoint(eps, log):
    """从发现的端点里挑「商品分页列表」——按命名优先级猜，逐个探测。"""
    prefer = ("my-goods", "goods/page", "goods/list", "spu/page", "spu/list",
              "goods/pageList", "product/page", "product/list", "page/list")
    cands = sorted(eps)
    for kw in prefer:
        for e in cands:
            if kw in e.lower():
                return e
    return cands[0] if cands else ""


_LIST_CANDIDATES = [
    "/ylh-cloud-service-goods/api/page/goods/page",
    "/ylh-cloud-service-goods/api/page/goods/list",
    "/ylh-cloud-service-goods/api/goods/page",
    "/ylh-cloud-service-goods/api/page/spu/page",
    "/ylh-cloud-service-goods/rest/goods/page",
]


def _goods_api_candidates(log):
    cache = _load_api_cache()
    out = []
    lp = cache.get("list_path") or ""
    if lp:
        out.append(lp)
    out.extend(_LIST_CANDIDATES)
    for e in (cache.get("endpoints") or []):
        if e not in out and ("goods" in e or "spu" in e or "product" in e):
            out.append(e)
    return out


def _looks_like_goods_rows(d):
    """响应像不像「商品分页列表」：有 records/list/rows 数组且元素含名称/编码类字段。"""
    if not isinstance(d, dict):
        return False
    data = d.get("data") if isinstance(d.get("data"), dict) else d
    for k in ("records", "list", "rows", "result", "content"):
        arr = data.get(k) if isinstance(data, dict) else None
        if isinstance(arr, list) and arr:
            it = arr[0]
            if isinstance(it, dict) and any(
                    key in it for key in ("name", "goodsName", "productName",
                                          "skuName", "title", "code", "goodsCode")):
                return True
    return False


def _extract_rows(d):
    data = d.get("data") if isinstance(d.get("data"), dict) else d
    if not isinstance(data, dict):
        return []
    for k in ("records", "list", "rows", "result", "content"):
        arr = data.get(k)
        if isinstance(arr, list):
            return arr
    return []


def _try_goods_list(model, log):
    """逐候选端点探测商品列表，命中返回行数组。搜索词=型号。"""
    cands = _goods_api_candidates(log)
    for path in cands[:12]:
        for method in ("post", "get"):
            try:
                if method == "post":
                    body = json.dumps({
                        "page": 1, "pageSize": 30, "pageNum": 1, "current": 1,
                        "size": 30, "keyword": model, "name": model,
                        "searchKey": model,
                    }).encode()
                    st, raw = _req(path, data=body, headers={
                        "Content-Type": "application/json"}, timeout=30)
                    d = json.loads(raw.decode("utf-8", "replace"))
                else:
                    d = jsh_json(path, params={"keyword": model, "name": model,
                                               "page": 1, "pageSize": 30}, timeout=30)
                if isinstance(d, dict) and (d.get("success") in (True, None)) \
                        and _looks_like_goods_rows(d):
                    rows = _extract_rows(d)
                    if log:
                        log("聚水潭商品列表端点命中：%s（%d 行）" % (path, len(rows)))
                    cache = _load_api_cache()
                    cache["list_path"] = path
                    cache["ts"] = time.time()
                    _save_api_cache(cache)
                    return rows
            except JshAuthError:
                raise
            except Exception:
                continue
    return None


# ------------------------------------------------------------------ 商品匹配与解析

def _row_texts(row):
    """一行商品的可搜文本（型号/名称/编码拼一起）。"""
    parts = []
    for v in row.values() if isinstance(row, dict) else []:
        if isinstance(v, str):
            parts.append(v)
    return " ".join(parts)


def find_product(model, log):
    """在聚水潭「我的商品」里找型号。返回匹配行 dict；没绑定/失效抛 JshAuthError。"""
    rows = _try_goods_list(model, log)
    if rows is None:
        raise JshAuthError("商品列表端点没探通（需要在软件里重新绑定聚水潭）")
    nm = str(model or "").strip().upper()
    best = None
    for row in rows:
        txt = _row_texts(row).upper()
        if nm in txt:
            # 编码/名称精确含全型号的优先
            exact = any(nm == str(row.get(k) or "").strip().upper()
                        for k in row.keys())
            if exact:
                return row
            best = best or row
    return best


def gather(model, log):
    """聚水潭商品抓取主入口（对齐 fetch_official 返回形态）。
    返回 (info, img_urls)；info 含 brand/title/props/cat/selling。
    端点没探通/没登录抛 JshAuthError；没命中型号返回 (None, [])。"""
    row = find_product(model, log)
    if not row:
        if log:
            log("聚水潭商品里没有「%s」" % model)
        return None, []
    if log:
        log("聚水潭命中商品：%s" % (_row_texts(row)[:80] or "（详情见编码）"))
    info = {"model": model, "source": "聚水潭商品档案", "props": []}
    img_urls = []
    name = ""
    code = ""
    for k, v in row.items():
        kl = str(k).lower()
        v = str(v or "").strip()
        if not v:
            continue
        if kl in ("name", "goodsname", "productname", "titile", "title", "spuname"):
            name = name or v
        elif kl in ("code", "goodscode", "productcode", "skucode", "editorcode"):
            code = code or v
        elif isinstance(v, str) and v.startswith("http") and re.search(
                r"\.(jpg|jpeg|png|webp)(\?|$)", v.lower()):
            img_urls.append((v, "聚水潭"))
    # 分类→品类（对齐蓝底口径用词）
    cat = str(row.get("categoryName") or row.get("category") or
              row.get("productGroupName") or "").strip()
    if cat:
        info["cat"] = cat.split("/")[-1].split("-")[-1].strip()
    info["brand"] = str(row.get("brand") or row.get("brandName") or "").strip()
    info["title"] = name or ("%s %s" % (info["brand"], model)).strip()
    # 参数：商品行的标量字段当参数行（键值对都来自自家商品档案，不算编造）。
    # 2026-12-08 实测补丁：name/code/brand/分类/图片数组这些已单独用的键不重复进
    # 参数；list/dict 值（图片组等）整个跳过——mock 实锤 picUrls 字符串化上卡。
    _SKIP_KEYS = {"id", "tenantId", "createTime", "modifyTime", "createUid",
                  "modifyUid", "status", "delFlag", "tenant", "version",
                  "name", "goodsName", "productName", "skuName", "title",
                  "code", "goodsCode", "productCode", "skuCode", "editorCode",
                  "brand", "brandName", "categoryName", "category",
                  "productGroupName", "picUrls", "pics", "images", "picList",
                  "pic", "img", "logo", "cover"}
    for k, v in row.items():
        if str(k) in _SKIP_KEYS:
            continue
        if isinstance(v, (list, tuple, dict)):
            continue
        v = str(v or "").strip()
        if not v or len(v) > 120:
            continue
        if v.startswith("http"):
            continue
        info["props"].append((str(k), v))
    # 图片：行里若有图片数组字段（picUrls/images/picList），展开
    for k, v in row.items():
        if isinstance(v, list):
            for it in v:
                u = ""
                if isinstance(it, str):
                    u = it
                elif isinstance(it, dict):
                    u = str(it.get("url") or it.get("picUrl") or
                            it.get("imgUrl") or it.get("path") or "")
                if u.startswith("http") and re.search(
                        r"\.(jpg|jpeg|png|webp)(\?|$)", u.lower()):
                    img_urls.append((u, "聚水潭"))
    if log:
        log("聚水潭商品：参数 %d 条，图 %d 张" % (len(info["props"]), len(img_urls)))
    return info, img_urls
