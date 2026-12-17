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
import base64
import io
import json
import os
import re
import time
import urllib.error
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


def _enc_url(u):
    """URL 里混进中文文件名（obs-cpzx 素材库「750切片1.jpg」这类）时 urllib 直接
    UnicodeEncodeError，整批图全下不了——2026-12-17 CWY18-S566GHU1 实锤：聚水潭
    5 主图 + 12 介绍切片一张没进候选/没进 OCR。路径百分号编码后可正常下载；
    safe 里含 %，已编码的 %XX 原样保留不二次编码。"""
    u = str(u or "")
    if not u.startswith("http"):
        return u
    try:
        return urllib.parse.quote(u, safe=":/?&=%#[]@!$'()*+,;~")
    except Exception:
        return u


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
        return
    # 2026-12-10 用户令「像用友一样云上登录」：会话落盘即上云共享（best-effort，
    # 非管理号/没登录云端时 worker 403，静默跳过绝不影响本地链）。
    cookies_cloud_push(log)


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


def cookies_cloud_push(log=None):
    """本地聚水潭会话上云共享（2026-12-10 用户令「像用友一样云上登录」：管理号
    登一次全员共用，其他机器抓取时自动拉云端会话，不再各自冒短信）。
    best-effort：没登录态/非管理号/网络不通一律静默跳过，绝不影响本地链。"""
    try:
        import cloud as _cl
        ck = cookies_load()
        if not ck:
            return False
        d, err = _cl.cloud_req("/jshck", method="POST", obj={"ck": ck})
        if isinstance(d, dict) and d.get("ok"):
            if log:
                log("聚水潭会话已上云（其他机器自动共享，绑定一次全员管用）")
            return True
        if log and isinstance(d, dict) and d.get("msg"):
            log("聚水潭会话上云跳过：%s" % d.get("msg"))
        return False
    except Exception:
        return False


def cookies_cloud_pull(log=None):
    """拉云端共享聚水潭会话到本地（本地会话死了先试这条路，不开窗不冒短信）。
    云端没有/结构不对 → False（调用方继续走本地自动登录）。"""
    try:
        import cloud as _cl
        d, err = _cl.cloud_req("/jshck", method="GET")
        ck = (d or {}).get("ck") if isinstance(d, dict) else None
        if not (isinstance(ck, dict) and ck.get("token")):
            return False
        try:
            with io.open(_ck_path(), "w", encoding="utf-8") as f:
                json.dump({"ts": time.strftime("%m-%d %H:%M") + " 云端共享",
                           "cookies": ck}, f, ensure_ascii=False)
        except Exception:
            return False
        if log:
            log("已从云端拉取聚水潭共享会话（%d 个 cookie）" % len(ck))
        return True
    except Exception:
        return False


def bound():
    """本机是否走聚水潭体系（2026-12-10 用户令「抓取只抓聚水潭」的唯一源闸）：
    本地有会话文件，或云端有共享会话（哪怕本机还没拉过）→ 已绑定。
    完全没绑定聚水潭的机器维持旧链（官网/说明书保底）。"""
    if cookies_load():
        return True
    try:
        import cloud as _cl
        d, err = _cl.cloud_req("/jshck", method="GET")
        if isinstance(d, dict) and d.get("ok") and d.get("ck"):
            return True
    except Exception:
        pass
    return False


def _cookie_header():
    return "; ".join("%s=%s" % (k, v) for k, v in cookies_load().items())


# ------------------------------------------------------------------ HTTP 底座

def _req(path, params=None, data=None, headers=None, timeout=30, json_data=None):
    """带会话 cookie 请求 www.jsh.com。返回 (status, body_bytes)。
    json_data：JSON 请求体；自动带 Authorization: Bearer <token cookie>。"""
    url = path if path.startswith("http") else "https://www.jsh.com" + path
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    hdrs = {"User-Agent": _UA,
            "Referer": JSH_GOODS_PAGE,
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/plain, */*"}
    cks = cookies_load()
    ck = "; ".join("%s=%s" % (k, v) for k, v in cks.items())
    if ck:
        hdrs["Cookie"] = ck
    if cks.get("token"):
        hdrs["Authorization"] = "Bearer " + str(cks["token"])   # 子应用接口双头要求
    if headers:
        hdrs.update(headers)
    body = None
    if json_data is not None:
        body = json.dumps(json_data).encode()
        hdrs.setdefault("Content-Type", "application/json")
    elif data is not None:
        body = urllib.parse.urlencode(data).encode()
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=body, headers=hdrs)
    # 2026-12-09 实锤：本机代理 MITM 自签 CA → CERTIFICATE_VERIFY_FAILED →
    # logged_in() 一律 False → cookie 被清、白跑 90 秒 webview 登录。
    # 只对聚水潭这一路请求跳过证书校验（账号密码内嵌，非敏感外发）。
    import ssl as _ssl
    _op = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=_ssl._create_unverified_context()))
    with _op.open(req, timeout=timeout) as r:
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


# ---------------------------------------------- 纯 HTTP 自动登录（无头，零人工）
# 2026-12-08 用户令「你就不能直接登录嘛」——链路已实弹打通：
#   ① c.jsh.com/api/v0/password_check（needSmsVerify=false = 不冒验证码）
#   ② c.jsh.com/open/login → 用户态
#   ③ c.jsh.com/open/oauth2/authorize（302 回跳带 code）
#   ④ www.jsh.com/login/rest/loginByCode → www 侧会话（JSESSIONID+token cookie）

def _login_opener():
    import http.cookiejar
    import ssl as _ssl
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),   # 环境代理会搅局，直连
        urllib.request.HTTPSHandler(context=_ssl._create_unverified_context()),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _login_post(op, url, payload, referer):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={
        "Content-Type": "application/json", "Origin": "https://c.jsh.com",
        "Referer": referer, "User-Agent": _UA})
    with op.open(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def jsh_http_login(log=None):
    """账密内置（config.JSH_USER/PASS）无头登录。成功存 cookie 返回 True。"""
    op = _login_opener()
    try:
        d1 = _login_post(op, "https://c.jsh.com/api/v0/password_check",
                         {"account": JSH_USER, "password": JSH_PASS,
                          "platform": "WEB"}, "https://c.jsh.com/login")
        if d1.get("needSmsVerify"):
            if log:
                log("聚水潭这次冒了短信验证，自动登录过不去，开窗口人工来")
            return False
        d2 = _login_post(op, "https://c.jsh.com/open/login",
                         {"username": JSH_USER, "password": JSH_PASS,
                          "platform": "WEB"}, "https://c.jsh.com/login")
        if not d2.get("id"):
            if log:
                log("聚水潭账密登录没过（%s），开窗口人工来"
                    % (str(d2.get("errorMsg") or d2.get("error"))[:60] or "原因不明"))
            return False
        # authorize：跟随 302 拿回调 code
        code = ""
        for _ in range(3):
            try:
                with op.open(urllib.request.Request(
                        "https://c.jsh.com/open/oauth2/authorize?scope=base_userinfo"
                        "&response_type=code&redirect_uri=https%3A%2F%2Fwww.jsh.com"
                        "%2Flogin-single&client_id=afNGprZVSd2pMyt3e6PWKQ",
                        headers={"User-Agent": _UA}), timeout=40) as r3:
                    code = urllib.parse.parse_qs(urllib.parse.urlparse(
                        r3.url).query).get("code", [""])[0]
                break
            except urllib.error.HTTPError as e:
                loc = e.headers.get("Location") or ""
                if loc:
                    code = urllib.parse.parse_qs(urllib.parse.urlparse(
                        loc).query).get("code", [""])[0]
                    break
            except Exception:
                time.sleep(3)
        if not code:
            if log:
                log("聚水潭 oauth code 没拿到，开窗口人工来")
            return False
        # code 换 www 会话（JSON 实测通过；400 时退 form 表单形态再试）
        d4 = None
        try:
            d4 = _login_post(op, "https://www.jsh.com/login/rest/loginByCode",
                             {"code": code, "captNum": "", "deviceNo": "MAC-CHROME",
                              "deviceName": "MacBook", "deviceType": "WEB"},
                             "https://www.jsh.com/login-single")
        except Exception:
            body = urllib.parse.urlencode({
                "code": code, "captNum": "", "deviceNo": "MAC-CHROME",
                "deviceName": "MacBook", "deviceType": "WEB"}).encode()
            with op.open(urllib.request.Request(
                    "https://www.jsh.com/login/rest/loginByCode", data=body,
                    headers={"Content-Type": "application/x-www-form-urlencoded",
                             "Referer": "https://www.jsh.com/login-single",
                             "User-Agent": _UA}), timeout=30) as r4:
                d4 = json.loads(r4.read().decode("utf-8", "replace"))
        if not (isinstance(d4, dict) and (d4.get("success") or d4.get("id"))):
            if log:
                log("聚水潭 loginByCode 没过，开窗口人工来")
            return False
        # cookie 落盘复用
        jar = [h for h in op.handlers
               if isinstance(h, urllib.request.HTTPCookieProcessor)][0].cookiejar
        pairs = {c.name: c.value for c in jar if c.name and c.value}
        if not pairs.get("token"):
            if log:
                log("聚水潭登录 cookie 里没有 token，开窗口人工来")
            return False
        cookies_save(pairs, log)
        if log:
            log("聚水潭自动登录成功（纯 HTTP，无人工）——会话已存住")
        return True
    except Exception as e:
        if log:
            log("聚水潭自动登录异常（开窗口人工来）：%s" % e)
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
            winref.JSH_WIN.load_url(JSH_SSO_URL)   # 2026-12-09：直接上表单页，ENTRY 页转圈等不到表单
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
            try:
                winref.JSH_WIN.load_url(JSH_SSO_URL)   # 2026-12-09：没提交成功就把表单给出来
            except Exception:
                pass
            return False
        # 2026-12-09：90 秒太长（用户实锤干等 107 秒）——SSL 修好后正常登录秒过，
        # 真冒验证码 15 秒就把表单交还用户手动补，不再干耗。
        for _ in range(30):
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
        # 15 秒还没过（冒验证码等）→ 把登录表单给用户，别晾在「登录中」
        try:
            winref.JSH_WIN.load_url(JSH_SSO_URL)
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
        # 2026-12-09 用户实锤「没有输密码的窗口」：ENTRY 页无会话时永远停在
        # 「登录中」转圈，表单永远不出——改加载 SSO authorize 页（无会话直接
        # 弹登录表单，登录后自动回跳 www 侧写 cookie，_watch 照常收）
        winref.JSH_WIN.load_url(JSH_SSO_URL)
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
    """保证有可用会话：cookie 活着 → True；死了先拉云端共享会话（管理号登一次
    全员共用，2026-12-10 用户令「像用友一样云上登录」，不开窗不冒短信）；云端没有
    → 纯 HTTP 自动登录（账密内置，无人工）；HTTP 链也没过（冒验证码等）才开窗口。"""
    if logged_in():
        return True
    if cookies_load():
        cookies_clear()
    # 2026-12-10 云端共享会话：其他机器本地会话失效时直接拉管理号上云的那份
    if cookies_cloud_pull(log) and logged_in():
        if log:
            log("聚水潭会话已从云端恢复（共享会话生效，无需登录）")
        try:
            discover_goods_api(log)
        except Exception:
            pass
        return True
    if jsh_http_login(log):
        return True
    if jsh_auto_login(log):   # 窗口自动填表兜底（账密一样内置）
        return True
    # 都没过 → 窗口给用户（输验证码点登录即可）
    if log:
        log("聚水潭需要人工登录：窗口已打开（输入验证码点登录即可，绑定一次全员管用）")
    jsh_login_open(log)
    return False


JSH_SSO_URL = ("https://c.jsh.com/open/oauth2/authorize?scope=base_userinfo"
               "&response_type=code&redirect_uri=https%3A%2F%2Fwww.jsh.com"
               "%2Flogin-single&client_id=afNGprZVSd2pMyt3e6PWKQ")
# ↑ 浏览器（JSH_WIN）直接打开就是登录表单；登录成功回跳 www/login-single 写 cookie。
#   2026-12-09 用户实锤「没有输密码的窗口」：JSH_ENTRY 无会话时永远停在「登录中」
#   转圈，表单永远不出——自动填表等不到表单、人工也没得输，全是这一根因。

# ------------------------------------------------------------------ 商品接口
# 2026-12-08 端点已从商品子应用 JS（async_4210 路由块）破出并实弹验证，
# 不再需要运行时发现——列表/详情/说明书资料三件套写死：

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


_LIST_PATH = ("/ylh-cloud-service-goods/api/page/goods/goods-item-list"
              "/search-all-item-list")
_DETAIL_PATH = ("/ylh-cloud-service-goods/api/page/goods/goods-item"
                "/get-item-basic-detail")
_MATERIAL_PATH = ("/ylh-cloud-service-goods/api/page/goods/product-material"
                  "/get-material-for-product-detail")


def discover_goods_api(log):
    """端点已写死（见上），保留函数只为落缓存标记（兼容旧调用方）。"""
    cache = _load_api_cache()
    if cache.get("list_path") != _LIST_PATH:
        cache.update({"ts": time.time(), "list_path": _LIST_PATH,
                      "detail_path": _DETAIL_PATH,
                      "material_path": _MATERIAL_PATH,
                      "how": "async_4210.js 端点表，2026-12-08 实弹验证"})
        _save_api_cache(cache)
    return cache


def _jsh_post(path, payload, timeout=30):
    st, raw = _req(path, json_data=payload, timeout=timeout)
    try:
        d = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        raise JshAuthError("响应不是 JSON（HTTP %d）" % st)
    if st == 401 or (isinstance(d, dict) and (
            d.get("code") == 401 or "未登录" in str(d.get("errorMsg") or ""))):
        raise JshAuthError("聚水潭会话失效")
    return d


def _search_items(model, rows=50, log=None):
    """我的商品按型号/名称搜（codeOrName）。返回行数组；接口报错抛异常。"""
    d = _jsh_post(_LIST_PATH, {"codeOrName": model, "brandIds": None,
                               "productGroupCodes": None, "itemStatus": None,
                               "sourceType": None, "page": 1, "rows": rows})
    if not (isinstance(d, dict) and d.get("success")):
        raise JshAuthError(str((d or {}).get("errorMsg") or "商品列表查询失败")[:80])
    return (d.get("data") or {}).get("list") or []


def _item_detail(item_id):
    """商品详情（图组/参数属性/说明书全在这）。"""
    d = _jsh_post(_DETAIL_PATH, {"itemId": item_id})
    if isinstance(d, dict) and d.get("success"):
        return d.get("data") or {}
    return {}


# ------------------------------------------------------------------ 商品匹配与解析

def _row_texts(row):
    """一行商品的可搜文本（型号/名称/编码拼一起）。"""
    parts = []
    for v in row.values() if isinstance(row, dict) else []:
        if isinstance(v, str):
            parts.append(v)
    return " ".join(parts)


def find_product(model, log):
    """在聚水潭「我的商品」里找型号。返回匹配行 dict；会话失效抛 JshAuthError。"""
    rows = _search_items(model, log=log)
    nm = str(model or "").strip().upper()
    best = None
    for row in rows:
        im = str(row.get("itemModel") or "").strip().upper()
        if im == nm:            # 型号字段精确命中优先
            return row
        txt = _row_texts(row).upper()
        if nm in txt or nm in str(row.get("itemName") or "").upper():
            best = best or row
    return best


def _attrs_to_props(det):
    """详情里的属性组（otherAttrs/attributes 形如 name+values[].valueName）→ 参数行。"""
    out = []
    groups = list(det.get("otherAttrs") or [])
    if isinstance(det.get("attributes"), list):
        groups += det["attributes"]
    for grp in groups:
        try:
            name = str(grp.get("name") or "").strip()
            vals = [str(v.get("valueName") or "").strip()
                    for v in (grp.get("values") or [])]
            vals = [v for v in vals if v]
            if name and vals:
                out.append((name, "、".join(vals)))
        except Exception:
            continue
    return out


def _manuals(det, log=None):
    """说明书：详情 pdfInstructions + 资料接口 pdfs/edoc → [(文件名, url)]。"""
    out = []

    def _add(fn, u):
        u = str(u or "")
        if u.startswith("http"):
            out.append((str(fn or "说明书"), u))

    pi = det.get("pdfInstructions")
    if isinstance(pi, list):
        for it in pi:
            if isinstance(it, dict):
                _add(it.get("fileName") or it.get("name"), it.get("fileUrl") or it.get("url"))
            elif isinstance(it, str):
                _add("说明书", it)
    elif isinstance(pi, str) and pi.startswith("http"):
        _add("说明书", pi)
    try:
        pc = str(det.get("productCode") or "").strip()
        if pc:
            d = jsh_json(_MATERIAL_PATH, params={"productCode": pc}, timeout=30)
            md = d.get("data") or {}
            for it in (md.get("pdfs") or []):
                _add(it.get("fileName"), it.get("fileUrl"))
            for it in (md.get("edoc") or []):
                _add(it.get("fileName"), it.get("fileUrl"))
    except Exception as e:
        if log:
            log("聚水潭资料接口没取到（不影响图/参数）：%s" % e)
    # 去重按 url
    seen, uniq = set(), []
    for fn, u in out:
        if u not in seen:
            seen.add(u)
            uniq.append((fn, u))
    return uniq


def detail_texts(model, img_urls, log=None):
    """详情长图 OCR 成文案素材（2026-12-11 用户令「读取他的详细图来写文案」）。
    聚水潭介绍图是 980×长图（本地 src_8_* 切片那种），完整营销详情——卖点文案/
    规格表全在图里，比档案参数更全。全量下载 → 长图（h/w≥2.5）1500px 分块
    RapidOCR（复用 kitset 引擎与 path+mtime 缓存：切片落盘路径稳定，蓝底/文案
    两 job 第二次直接命中缓存零推理）→ 行清洗（≥4 字含中文、去重、≤40 行）。
    结果挂 info["selling"]——科科 sp 与文案 sellpoints 都吃这个池。
    失败返回 []，绝不挡主源。"""
    key = re.sub(r"\s+", "", str(model or ""))
    if key in _DT_CACHE:
        return _DT_CACHE[key]
    out = []
    try:
        import kitset as _ks        # 惰性：复用 RapidOCR 引擎与缓存，无环（各自函数内 import）
        from PIL import Image
        ddir = os.path.join(wp(""), "jsh_ocr", key)
        os.makedirs(ddir, exist_ok=True)
        seen = set()
        idx = 0
        for u in (img_urls or []):
            u = _enc_url(u)          # 2026-12-17：中文文件名 URL 兜底编码（幂等）
            if not u.startswith("http"):
                continue
            try:
                req = urllib.request.Request(u, headers={"User-Agent": _UA})
                op = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                    urllib.request.HTTPSHandler(context=_ssl_unverified()))
                with op.open(req, timeout=30) as r:
                    data = r.read()
                im = Image.open(io.BytesIO(data)).convert("RGB")
            except Exception:
                continue
            w, h = im.size
            if h < w * 2.5 or h < 2400:
                continue              # 主图/方图，不是详情长图
            _CH, _OV = 1500, 80
            y0 = 0
            while y0 < h - 200:
                idx += 1
                fp = os.path.join(ddir, "slice_%d.png" % idx)
                if not os.path.isfile(fp):   # 落盘稳定 → 同路径同 mtime 命中缓存
                    im.crop((0, y0, w, min(y0 + _CH, h))).save(fp)
                for _box, _tx in _ks._ocr_img_items(fp):
                    t = re.sub(r"\s+", "", str(_tx))
                    if len(t) < 4 or t in seen:
                        continue
                    if not re.search(r"[\u4e00-\u9fff]", t):
                        continue             # 纯数字/符号行不要
                    seen.add(t)
                    out.append(str(_tx).strip())
                y0 += _CH - _OV
        out = out[:40]
        if not out and idx:
            # 2026-12-11 BCD-501 实锤：引擎装载失败/全非文字行 → 零行不再静默——
            # 退视觉读图兜底（Qwen3.5-4B 拼图一次调用，卖点文案原样摘行）
            if log:
                log("详情图 OCR 零行——退视觉读图兜底（Qwen3.5-4B 拼图一次调用）")
            out = _vision_detail_lines(ddir, log)
        if out and log:
            log("聚水潭详情图 OCR：%d 行素材进卖点池（文案从详情图来）" % len(out))
    except Exception as e:
        if log:
            log("详情图 OCR 失败（不影响主源）：%s" % str(e)[:120])
    _DT_CACHE[key] = out
    return out


def _vision_detail_lines(ddir, log=None):
    """OCR 不可用时的视觉兜底（2026-12-11 用户令「读取他的详细图来写文案」）：
    详情切片每 4 张拼 2×2 网格分批调用（实测教训：8 格大拼图让思考型 4B 模型
    推理超 120s 超时——单切片 103s 贴线，4 格批组 117s，timeout 放宽 280 且
    enable_thinking 关掉：摘行任务不需要推理，关思考 117s→73~112s 不再拖死代理栈），
    一次调用把营销文案/卖点语句**原样**摘行，每批最多 20 行。
    跟 copywriter._xs_img_params 同一视觉通道（pei_core._vision_call），免费模型。
    失败返回 []，绝不挡主源。"""
    try:
        import kitset as _ks
        import pei_core
        from PIL import Image, ImageDraw, ImageFont
        sls = sorted(f for f in os.listdir(ddir)
                     if f.startswith("slice_") and f.endswith(".png"))
        if not sls:
            return []
        try:
            fnt = ImageFont.truetype(_ks.F_BOLD, 26)
        except Exception:
            fnt = ImageFont.load_default()
        COLS = 2
        out, seen = [], set()
        batches = [sls[i:i + 4] for i in range(0, min(len(sls), 12), 4)]
        for bi, group in enumerate(batches):
            tiles = []
            for f in group:
                t = Image.open(os.path.join(ddir, f)).convert("RGB")
                t.thumbnail((560, 560), Image.LANCZOS)
                tiles.append(t)
            ROWS = max(1, (len(tiles) + COLS - 1) // COLS)
            cw = max(t.width for t in tiles) + 8
            ch = max(t.height for t in tiles) + 30
            board = Image.new("RGB", (cw * COLS, ch * ROWS), "white")
            dr = ImageDraw.Draw(board)
            for i, t in enumerate(tiles):
                r, c = divmod(i, COLS)
                x, y = c * cw, r * ch
                board.paste(t, (x + (cw - t.width) // 2, y + 28 + (ch - 28 - t.height) // 2))
                dr.rectangle([x, y, x + 46, y + 27], fill=(200, 0, 0))
                dr.text((x + 12, y + 1), str(i + 1), fill="white", font=fnt)
            buf = io.BytesIO()
            board.save(buf, "JPEG", quality=85)
            du = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
            txt = pei_core._vision_call(
                _ks._vision_key(), du,
                "这张大图里有 %d 个红色数字编号的格子，每格是家电详情长图的一部分。"
                "把图中印出的营销文案和卖点语句**原样**逐行摘出来（不编造、不改写、不总结），"
                "规格参数行（参数名+数值，如「噪音值:36dB(A)」）也要；"
                "按钮文字、页码、电量条、纯装饰图形上的文字不要。"
                "每行一条，最多 20 行。整张图没有任何文字就只输出两个字：无" % len(tiles),
                log=log, timeout=280, thinking=False)
            if not txt or str(txt).strip()[:1] == "无":
                continue
            for ln in re.split(r"[\n；;]+", str(txt)):
                t = re.sub(r"\s+", "", ln).strip("·•-—一、 ")
                if len(t) < 4 or t in seen or not re.search(r"[\u4e00-\u9fff]", t):
                    continue
                if re.match(r"^\d+$", t):
                    continue
                seen.add(t)
                out.append(str(ln).strip())
            if log:
                log("详情图视觉兜底第 %d/%d 批：%d 行（累计 %d）"
                    % (bi + 1, len(batches), len(out), len(out)))
        if log and out:
            log("详情图视觉兜底读出 %d 行素材" % len(out))
        return out[:40]
    except Exception as e:
        if log:
            log("详情图视觉兜底失败（不影响主源）：%s" % str(e)[:120])
        return []


_DT_CACHE = {}


def _ssl_unverified():
    import ssl as _ssl
    return _ssl._create_unverified_context()


def gather(model, log):
    """聚水潭商品抓取主入口（对齐 fetch_official 返回形态）。
    返回 (info, img_urls)；info 含 brand/title/cat/props/manual，
    img_urls 是 [(url, 来源标签)]。会话失效抛 JshAuthError；没命中返回 (None, [])。"""
    row = find_product(model, log)
    if not row:
        if log:
            log("聚水潭商品里没有「%s」" % model)
        return None, []
    iid = row.get("itemId") or row.get("itemSkuId")
    det = _item_detail(iid) if iid else {}
    if log:
        log("聚水潭命中商品：%s（itemId=%s，详情字段 %d 个）"
            % (row.get("itemName") or model, iid, len(det)))
    info = {"model": str(row.get("itemModel") or model),
            "source": "聚水潭商品档案", "props": []}
    # 图：详情 pictureDtoList（全量图组）+ 行 majorPicture + 商品介绍图（2026-12-09
    # 用户令「介绍图还有尺寸图啊，一并全部下载下来啊」：sellerItemDescribeDtoList 的
    # describePc/describeH5 是商品详情长图 HTML——海尔素材库 obs-cpzx 图，里面就是
    # 尺寸和参数那张官方介绍图。提取 <img src> 全部进候选，尺寸图不再只能自动画。
    img_urls = []
    for p in (det.get("pictureDtoList") or []):
        u = _enc_url((p or {}).get("pictureUrl"))
        if u.startswith("http"):
            img_urls.append((u, "聚水潭"))
    mp = _enc_url(row.get("majorPicture"))
    if mp.startswith("http") and not any(u == mp for u, _t in img_urls):
        img_urls.append((mp, "聚水潭"))
    _desc_n = 0
    for _dv in (det.get("sellerItemDescribeDtoList") or []):
        if not isinstance(_dv, dict):
            continue
        for _hk in ("describePc", "describeH5"):
            for _mu in re.findall(r'<img[^>]+src=["\']([^"\']+)["\']',
                                  str(_dv.get(_hk) or "")):
                _mu = _enc_url(_mu.strip())
                if _mu.startswith("http") and not any(u == _mu for u, _t in img_urls):
                    img_urls.append((_mu, "聚水潭"))
                    _desc_n += 1
    if _desc_n and log:
        log("聚水潭介绍图 %d 张（含官方尺寸图）一并进候选" % _desc_n)
    # 参数：详情属性组（安装类型/灶眼数量/点火方式……自家档案，不算编造）
    info["props"] = _attrs_to_props(det)
    # 权威三围（2026-12-09 实锤：BCD-473WGHSS9DG9U1 说明书数值表 OCR 串值
    # 833×1900×790，聚水潭档案 itemWidth/Length/Height=830/647/1775 才是真值——
    # 与官方尺寸图 830×1775×647 逐位一致）。插成带标签行（宽*高*深）→
    # kitset._parse_dims 带标签键优先对号，img_4 三围与参数图不再吃 OCR 串值。
    try:
        _w, _h, _d = (float(det.get("itemWidth") or 0),
                      float(det.get("itemHeight") or 0),
                      float(det.get("itemLength") or 0))
        if _w > 0 and _h > 0 and _d > 0:
            _dims_row = ("外形尺寸(宽*高*深)mm",
                         "%d*%d*%d" % (round(_w), round(_h), round(_d)))
            info["props"] = [_dims_row] + [p for p in info["props"]
                                           if not ("尺寸" in str(p[0]) and "外形" in str(p[0]))]
            if log:
                log("聚水潭权威三围：宽%d×高%d×深%d mm（官方尺寸图同值）"
                    % (round(_w), round(_h), round(_d)))
    except Exception:
        pass
    # 品类/品牌/标题（对齐蓝底口径：取末级品类名）
    cat = (str(row.get("productGroupName") or "").strip()
           or str(det.get("cidName") or "").strip()
           or str(det.get("categoryName") or "").strip())
    if cat:
        info["cat"] = cat.split("/")[-1].split("-")[-1].strip()
    info["brand"] = (str(row.get("brandName") or "").strip()
                     or str(det.get("brandName") or "").strip())
    info["title"] = (str(row.get("itemName") or "").strip()
                     or "%s %s" % (info["brand"], model)).strip()
    # 说明书（PDF/电子说明书），随 info 带回（kitset 可记日志/留扩展）
    mans = _manuals(det, log)
    if mans:
        info["manual"] = mans
        if log:
            log("聚水潭说明书 %d 份：%s" % (len(mans), mans[0][0]))
    if log:
        log("聚水潭商品：参数 %d 条，图 %d 张" % (len(info["props"]), len(img_urls)))
    # 2026-12-11 用户令「读取他的详细图来写文案」：详情长图 OCR 进卖点池
    # （info["selling"]——科科 sp / 文案 sellpoints 都吃这个池）
    try:
        _dtl = detail_texts(model, [u for u, _t in img_urls], log)
        if _dtl:
            info["selling"] = _dtl
    except Exception:
        pass
    return info, img_urls
