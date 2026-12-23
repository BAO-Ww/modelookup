# 第三套文案（2026-11-17 用户定稿）：卖家干货直叙体——像真闲鱼卖家随手打的，
# 口语、长短错落、一条塞足干货；禁广告腔（拉满/正合适/拿得出手）、禁个人感受、
# 禁承诺回复时效。标题=品牌+品类+容量+型号+全新，不堆卖点。
STYLE3_X = """

【本单特殊要求——第三套文案（卖家干货体）】
这一单是同一台机器的第三套文案，写法必须跟「参数直给型」「场景型」都拉开距离：
- 身份：你就是卖机器的卖家，写给买家看的干货介绍——不是广告词，不是使用感想；
  「我觉得/真省心/我家实测」这类第一人称感受一律不写；「看到就回/随时在线」这类
  回复时效承诺一律不写；「拉满/正合适/拿得出手」这类空话一律不写。
- 句式：口语直叙、长短错落，像随手打出来的，别每条一个模子、别对仗工整。
- 内容：每条 = 具体功能 + 具体细节（参数/数字/用法），一条顶一条，不许空洞。
- 标题三条：品牌 + 品类 + 容量 + 型号全码 + 全新机为主，不堆卖点，每条≤30字，
  成色词用「全新机」，服务词保留一条联保类。
- 卖点 5-8 条，每条仍锚定【真实数据】的真实参数，数字一个不许编。
"""


# -*- coding: utf-8 -*-
"""copywriter.py — 闲鱼/小红书文案生成（2026-10-12）
链路：官网三站（海尔/卡萨帝/统帅）实抓 → 欣盛商城库兜底 → 都没有才 AI 裸写（禁编参数）。
铁律：文案里出现的数字必须能在抓到的真实数据里找到，找不到整句剔除（防 GLM 漏网编造）。
缓存：copy/<型号>_<l|s>.json，第二次秒出；force=1 才重新调 AI。
图片：copy/<型号>/img_01.jpg...（官网图优先，最多 10 张），由 api_get /copyimg 提供服务。
零第三方依赖：urllib + gzip + re + json + sqlite3。参考实现：haier_scraper/collect.py（接口已验证）。
"""
import base64
import gzip
import html as _html_lib
import io
import json
import os
import re
import random
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
import zlib

from normalize import norm_model


def _safe_dir(nm):
    """目录名拦点段（2026-11-04 P0-2）：model='..' 会把清目录/rmtree 顶出 copy 根。
    型号名正常不含 '..'，含了就当未命名。"""
    nm = str(nm or "").strip()
    if not nm or ".." in nm:
        return "未命名"
    return nm
from paths import wp
from net import urlopen_ssl

def _ui_yahei(sz, bold=False):
    """2026-12-04 用户铁律「所有用到的字体都用微软雅黑」：拼图/贴图等杂版字体统一雅黑。
    assets/fonts 打包内 → 本机字体目录 → Windows 系统 → 雅黑缺场退黑体/默认。"""
    import os as _os
    try:
        import paths as _paths
    except Exception:
        _paths = None
    try:
        from PIL import ImageFont as _IF
    except Exception:
        _IF = None
    if _IF is None:
        raise RuntimeError("no PIL")
    _n = "msyhbd.ttc" if bold else "msyh.ttc"
    _cands = []
    try:
        _cands.append(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                                    "assets", "fonts", _n))
    except Exception:
        pass
    try:
        if _paths is not None:
            _cands.append(_paths.rp(_os.path.join("fonts", _n)))
    except Exception:
        pass
    _cands += [_os.path.join(_os.path.expanduser("~"), "Library", "Fonts", _n),
               _os.path.join("/Library", "Fonts", _n)]
    _fb = "/System/Library/Fonts/STHeiti Medium.ttc"
    _cands.append(_fb)
    _cands.append(r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc")
    for _c in _cands:
        try:
            if _c and _os.path.isfile(_c):
                return _IF.truetype(_c, sz)
        except Exception:
            continue
    return _IF.truetype(_fb, sz)



API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
# 2026-11-12 安全整改：内置明文 key 已删除。
# 起因：key 硬编码在公开仓库，被爬虫抓走跑 DeepSeek 烧钱（硅基流动账单实锤）。
# 现在统一走 aikeys：env ML_GLM_KEY → 本机 glm_key.txt → 本机缓存/云端 /aikey 下发。
def _load_glm_key():
    try:
        import aikeys
        return (aikeys.glm_key() or "").strip()
    except Exception:
        return ""


def _api_key():
    """惰性取 key（启动时没登录也能在登录后拿到云端下发的那份）。"""
    return _load_glm_key()
# 2026-10-29 用户令「那个好用不花钱就用那个」：glm-4-flash → glm-4.5-flash（免费新旗舰，
# 实测同 key 直接可用）。4.5 系默认带深度思考（reasoning_content 先烧 max_tokens 再出正文，
# 小 max_tokens 会只吐思考空正文），写文案场景统一 thinking disabled 直出。
GLM_MODEL = "glm-4.5-flash"
THINK_OFF = {"type": "disabled"}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


# 2026-11-27 用户令「爬虫要藏着爬」：被 WAF 盯上的头号特征是同 IP 机枪式连发。
# 全局礼貌限速：对同一目标域名，两次直连请求之间强制随机间隔 0.5~1.2s（抖动避免
# 完美等间隔被识别成脚本）；不同域名互不拖累；线程安全（并发线程按预约槽位排队）。
_FETCH_THROTTLE_LOCK = threading.Lock()
_FETCH_THROTTLE_LAST = {}      # host -> 已预约的最早可发时刻
_FETCH_THROTTLE_MIN = 0.5
_FETCH_THROTTLE_MAX = 1.2


def _polite_wait(url):
    """直连请求前调用：同域名按随机间隔排队（藏着爬）。AI 接口/CF 代抓不在此列。"""
    try:
        if not (url or "").lower().startswith(("http://", "https://")):
            return
        host = urllib.parse.urlparse(url).netloc.lower()
        if not host:
            return
        with _FETCH_THROTTLE_LOCK:
            now = time.time()
            gap = random.uniform(_FETCH_THROTTLE_MIN, _FETCH_THROTTLE_MAX)
            slot = max(now, _FETCH_THROTTLE_LAST.get(host, 0.0) + gap)
            _FETCH_THROTTLE_LAST[host] = slot
        if slot > now:
            time.sleep(slot - now)
    except Exception:
        pass


# 官网三站检索（collect.py 验证过的 code/siteId，2026-10-12 实测仍可用）
SITES = {
    'haier':   {'home': 'https://www.haier.com',     'code': '3e6bff6304c547dba650d9941aa472c0', 'siteId': '2',  'name': '海尔'},
    'casarte': {'home': 'https://www.casarte.com',   'code': '5f8d251ee3664c4ab511ad5d850115ab', 'siteId': '29', 'name': '卡萨帝'},
    'leader':  {'home': 'https://www.leader.com.cn', 'code': '50fc4d3a07844238b4cad0ee303618fa', 'siteId': '20', 'name': '统帅'},
}


def copy_root():
    """文案素材根（2026-10-24 与发布图素材库共用「存储路径」设置；2026-10-31 起跟图片总根走：
    总根 = exe 目录\图片库（打包版默认），settings.json 设了 data_root → data_root/copy）。"""
    import paths
    d = os.path.join(paths.data_base(), "copy")
    if not os.path.isdir(d):
        try:
            os.makedirs(d)
        except Exception:
            pass
    return d


def _clean(t):
    t = re.sub(r"<[^>]+>", "", str(t or ""))
    t = (t.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<")
          .replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'"))
    return t.strip()


def fetch(url, extra_headers=None, binary=False, retries=1, timeout=15):
    headers = {"User-Agent": UA, "Accept": "*/*", "Accept-Language": "zh-CN,zh;q=0.9",
               "Accept-Encoding": "gzip, deflate"}
    if extra_headers:
        headers.update(extra_headers)
    last = None
    for i in range(retries + 1):
        _polite_wait(url)   # 藏着爬：直连前同域名排队
        try:
            req = urllib.request.Request(url, headers=headers)
            with urlopen_ssl(req, timeout=timeout) as r:
                raw = r.read()
                enc = r.headers.get("Content-Encoding", "")
                if enc and "gzip" in enc:
                    raw = gzip.decompress(raw)
                elif enc and "deflate" in enc:
                    try:
                        raw = zlib.decompress(raw, -zlib.MAX_WBITS)
                    except zlib.error:
                        pass
                return raw if binary else raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            # 2026-11-11：统帅站 leader.com.cn 挂 WAF，本机非浏览器 TLS 指纹全 403。
            # 兜底走 CF Worker /osfetch 代抓（Cloudflare 出口指纹能过盾）。只对海尔系域名生效。
            if getattr(e, "code", 0) in (403, 404, 503) and _OS_HOST_RE.match(url or ""):
                try:
                    return _relay_fetch(url, headers, binary=binary, timeout=timeout)
                except Exception:
                    pass
            last = e
            if i < retries:
                time.sleep(0.8)
        except Exception as e:
            # 2026-11-10：image.haier.com 对本机出口是 TCP RST（不是 403），网络层异常
            # 同样可能是 IP 封禁——海尔系域名一律试一次 CF 代抓再认输。
            if _OS_HOST_RE.match(url or ""):
                try:
                    return _relay_fetch(url, headers, binary=binary, timeout=timeout)
                except Exception:
                    pass
            last = e
            if i < retries:
                time.sleep(0.8)
    raise last


# 海尔系官网域名（代抓兜底只对这些生效）
_OS_HOST_RE = re.compile(r"^https?://[^/]*(?:haier\.com|casarte\.com|leader\.com\.cn)/", re.I)

# 2026-11-21 用户令「IP 都被限制成爬虫了，解决下」：海尔 WAF 按 IP 封（casarte/haier 全站
# 403，真 Chrome 也一样 → 纯 IP 黑名单）。原逻辑每条请求都先直连挨一记 403 才走代抓——
# 白挨打还容易把封禁升级。加 403 冷却表：某域名吃一次 403 后 30 分钟内直连跳过、
# 直接走 CF 代抓（osfetch 实测 casarte 200）；冷却期内代抓也不成功才回直连试。
_RELAY_COOLDOWN = {}          # host -> 冷却截止 time.time()
_RELAY_COOLDOWN_SECS = 1800   # 30 分钟


def _relay_hot(url):
    """该 URL 的域名是否在 403 冷却期内（期内直连没意义，直接代抓）。"""
    if not _OS_HOST_RE.match(url or ""):
        return False
    host = urllib.parse.urlparse(url).netloc.lower()
    return time.time() < _RELAY_COOLDOWN.get(host, 0)


def _relay_mark(url):
    """记一笔 403：该域名进入 30 分钟冷却。"""
    if _OS_HOST_RE.match(url or ""):
        host = urllib.parse.urlparse(url).netloc.lower()
        _RELAY_COOLDOWN[host] = time.time() + _RELAY_COOLDOWN_SECS


def _relay_fetch(url, headers=None, binary=False, timeout=30):
    """经 CF Worker /osfetch 代抓（2026-11-11 统帅 WAF 兜底）。要登录令牌；失败抛原异常。"""
    from cloud import CLOUD_HOST, _CLOUD_UA, _cloud_token
    tok = _cloud_token()
    if not tok:
        raise RuntimeError("无云端令牌，代抓不可用")
    relay = CLOUD_HOST + "/osfetch?u=" + urllib.parse.quote(url, safe="")
    req = urllib.request.Request(relay)
    req.add_header("X-Token", tok)
    req.add_header("User-Agent", _CLOUD_UA)
    with urlopen_ssl(req, timeout=timeout) as r:
        raw = r.read()
        return raw if binary else raw.decode("utf-8", errors="replace")


def fetch(url, extra_headers=None, binary=False, retries=1, timeout=15):
    headers = {"User-Agent": UA, "Accept": "*/*", "Accept-Language": "zh-CN,zh;q=0.9",
               "Accept-Encoding": "gzip, deflate"}
    if extra_headers:
        headers.update(extra_headers)
    last = None
    for i in range(retries + 1):
        # 2026-11-21：冷却期内先试 CF 代抓，成则直接回（省一记 403，也少给 WAF 送指纹）
        if _relay_hot(url):
            try:
                return _relay_fetch(url, headers, binary=binary, timeout=timeout)
            except Exception as _re:
                last = _re    # 代抓也不成才落回直连
        _polite_wait(url)   # 藏着爬：直连前同域名排队
        try:
            req = urllib.request.Request(url, headers=headers)
            with urlopen_ssl(req, timeout=timeout) as r:
                raw = r.read()
                enc = r.headers.get("Content-Encoding", "")
                if enc and "gzip" in enc:
                    raw = gzip.decompress(raw)
                elif enc and "deflate" in enc:
                    try:
                        raw = zlib.decompress(raw, -zlib.MAX_WBITS)
                    except zlib.error:
                        pass
                return raw if binary else raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            # 2026-11-11：统帅站 leader.com.cn 挂 WAF，本机非浏览器 TLS 指纹全 403。
            # 兜底走 CF Worker /osfetch 代抓（Cloudflare 出口指纹能过盾）。只对海尔系域名生效。
            if getattr(e, "code", 0) in (403, 404, 503) and _OS_HOST_RE.match(url or ""):
                _relay_mark(url)   # 2026-11-21：吃 403 就进冷却，后续请求直接代抓
                try:
                    return _relay_fetch(url, headers, binary=binary, timeout=timeout)
                except Exception:
                    pass
            last = e
            if i < retries:
                time.sleep(0.8)
        except Exception as e:
            # 2026-11-10：image.haier.com 对本机出口是 TCP RST（不是 403），网络层异常
            # 同样可能是 IP 封禁——海尔系域名一律试一次 CF 代抓再认输。
            if _OS_HOST_RE.match(url or ""):
                try:
                    return _relay_fetch(url, headers, binary=binary, timeout=timeout)
                except Exception:
                    pass
            last = e
            if i < retries:
                time.sleep(0.8)
    raise last


# ---------------------------------------------------------------- 官网抓取
def site_search(sk, word):
    s = SITES[sk]
    q = urllib.parse.urlencode({
        'code': s['code'], 'siteId': s['siteId'], 'searchWord': word,
        'pageNumber': 1, 'pageSize': 20,
        'searchColumns': 'pcode,specifications,propic,promoteUrls,psale_time,productBigClassName',
        'psale_order': 0, 'promoteUrlCounts': 1})
    d = json.loads(fetch(f"{s['home']}/igs/front/search.jhtml?{q}", extra_headers={
        'Referer': f"{s['home']}/search/", 'X-Requested-With': 'XMLHttpRequest'}))
    return (d.get('page') or {}).get('content') or d.get('rows') or d.get('data') or []


def _strip_font(s):
    return re.sub(r'<[^>]+>', '', str(s or ''))


def match_row(rows, nm):
    for r in rows:
        m = norm_model(_strip_font(r.get('modelno') or r.get('modelno_extra') or ''))
        if m and (m in nm or nm in m):
            return r
    return None


TOKEN_RE = re.compile(r'<span class="name_text">(.*?)</span>|<div class="value">(.*?)</div>', re.S)


def parse_params_haier(html):
    """海尔模板：<div class="params js_params"> 名字→下一个值 顺序配对"""
    groups = []
    for m in re.finditer(r'<div class="params js_params">(.*?)(?=<div class="params js_params">|\Z)', html, re.S):
        block = m.group(1)
        tm = re.search(r'<span class="title_text">(.*?)</span>', block, re.S)
        gname = _clean(tm.group(1)) if tm else "参数"
        pairs, cur = [], None
        for t in TOKEN_RE.finditer(block):
            name_v, value_v = t.group(1), t.group(2)
            if name_v is not None:
                cur = _clean(name_v)
            elif cur is not None:
                v = _clean(value_v)
                if cur and v and v not in ('-', '—'):
                    pairs.append((cur, v))
                cur = None
        if pairs:
            groups.append((gname, pairs))
    return groups


def parse_spec_leader(seg):
    """统帅模板：h3.product_detail_title + product_detail_row 嵌套 item"""
    groups, cur, kv = [], None, []
    for t in re.finditer(
            r'<h3 class="product_detail_title"[^>]*>(.*?)</h3>'
            r'|<div class="product_detail_row">\s*<div class="product_detail_item">(.*?)</div>\s*'
            r'<div class="product_detail_item">(.*?)</div>', seg, re.S):
        h3, k, v = t.group(1), t.group(2), t.group(3)
        if h3 is not None:
            g = _clean(h3)
            if not re.search(r'推荐|相关|猜你|热门', g):
                if cur and kv:
                    groups.append((cur, kv))
                cur, kv = g, []
        elif cur is not None:
            kk, vv = _clean(k), _clean(v)
            if kk and vv and vv not in ('-', '—') and kk != vv:
                kv.append((kk, vv))
    if cur and kv:
        groups.append((cur, kv))
    return groups


def parse_spec_casarte(seg):
    """卡萨帝模板：h3>span 组名 + label/value 对"""
    groups, cur, kv = [], '基本参数', []
    for t in re.finditer(
            r'<h3>\s*<span>(.*?)</span>\s*</h3>'
            r'|<div class="label">(.*?)</div>\s*<div class="value">(.*?)</div>', seg, re.S):
        h3, label, value = t.group(1), t.group(2), t.group(3)
        if h3 is not None:
            g = _clean(h3)
            if not re.search(r'推荐|相关|猜你|热门', g):
                if kv:
                    groups.append((cur, kv))
                cur, kv = g, []
        elif label is not None:
            k, v = _clean(label), _clean(value)
            if k and v and v not in ('-', '—') and k != v:
                kv.append((k, v))
    if kv:
        groups.append((cur, kv))
    return groups


def parse_groups(html):
    """三模板自适应（collect.py 踩过的顺序：海尔 js_params → 统帅 row → 卡萨帝 label/value）"""
    groups = parse_params_haier(html)
    if not groups:
        m = re.search(r'sd_key="specifications"', html)
        if m:
            seg = html[m.start():m.start() + 30000]
            stop = re.search(r'<!--\s*(?:相关推荐|猜你喜欢|服务支持|产品介绍|更多推荐)\s*-->|hope-anchor-value=', seg)
            if stop:
                seg = seg[:stop.start()]
            groups = parse_spec_leader(seg) or parse_spec_casarte(seg)
    return groups


def parse_sellpoints(html):
    m = re.search(r'<div class="sell_point.*?">(.*?)<!--\s*卖点\s*end\s*-->', html, re.S)
    if m:
        pts = [_clean(v) for v in re.findall(r'<span class="value">(.*?)</span>', m.group(1), re.S)]
        pts = [p for p in pts if p]
        if pts:
            return pts
    m = re.search(r'<!--\s*产品基本\s*start\s*-->(.*?)<!--\s*产品基本\s*end\s*-->', html, re.S)
    if m:
        sp = [_clean(x) for x in re.findall(r'<span[^>]*>([^<]{2,12})</span>', m.group(1))]
        return [s for s in sp if re.search(r'[\u4e00-\u9fff]', s) and s != '参考价' and not s.endswith('：')]
    return []


IMG_RE = re.compile(r'<img[^>]+(?:data-src|data-original|lazy-src|src)="([^"]+\.(?:jpg|jpeg|png|webp))"', re.I)
# 2026-10-13 用户定稿「官网有多少张下多少张」：只剔真垃圾（logo/图标/占位/1px），
# 背面/侧面/细节图全要（之前删 back/rear/背面的规则废除）
BAD_IMG = re.compile(r'logo|icon|erweima|qrcode|sprite|placeholder|banner|bitmap|homePage|'
                     r'productDetail_phone|_bg_|nocomment|headSet|mask|template|1x1|pixel'
                     r'|favicon|weibo|weixin|share|avatar', re.I)


def extract_images(html, page_url=""):
    """官网图：域名白名单 + 去装饰 + www 死链域名自动换 image.* 救活（collect.py 经验）。

    2026-11-16 用户令「尺寸图都没抓取到」：leader 详情页的长图和尺寸线稿不在 <img src> 里，
    而是塞在 sd_data="[{&quot;src&quot;:&quot;RESOURCEDOMAINW020...jpg&quot;}]" 这种 JSON 属性中，
    占位符 RESOURCEDOMAIN 要换成 image 域名 + 页面所在目录。老逻辑只认 <img> → 这批图全漏。
    """
    urls, seen = [], set()
    for m in IMG_RE.finditer(html):
        u = m.group(1).strip()
        if u.startswith('//'):
            u = 'https:' + u
        if u not in seen:
            seen.add(u)
            urls.append(u)
    for m in re.finditer(r'srcset="([^"]+)"', html, re.I):
        for part in m.group(1).split(','):
            u = part.strip().split(' ')[0]
            if re.search(r'\.(jpg|jpeg|png|webp)(\?|$)', u, re.I) and u not in seen:
                seen.add(u)
                urls.append(u)
    # sd_data 等内联 JSON 里的图（leader 详情长图 / 尺寸线稿走这条）
    if page_url and "leader.com.cn" in page_url:
        _d = os.path.dirname(urllib.parse.urlparse(page_url).path).strip("/")
        _pfx = "https://image.leader.com.cn/" + (_d + "/" if _d else "")
        for m in re.finditer(r'sd_data="([^"]+)"', html):
            raw = _html_lib.unescape(m.group(1))
            for s in re.findall(r'"src"\s*:\s*"([^"]+)"', raw):
                s = s.strip()
                if not re.search(r'\.(jpg|jpeg|png|webp)$', s, re.I):
                    continue
                u = s.replace("RESOURCEDOMAIN", _pfx)
                if u not in seen:
                    seen.add(u)
                    urls.append(u)
    out = []
    stems = set()
    for u in urls:
        host = urllib.parse.urlparse(u).netloc.lower()
        if not (host.endswith('haier.com') or host.endswith('casarte.com') or host.endswith('leader.com.cn')):
            continue
        if BAD_IMG.search(u):
            continue
        # 同图去重（_1200/_600 双尺寸只留先出现的高清张，collect.py 经验）
        stem = re.sub(r'_(1200|600)\.\w+$', '', os.path.basename(urllib.parse.urlparse(u).path))
        if stem in stems:
            continue
        stems.add(stem)
        out.append(u)
    # www 死链域名 → image. 域名变体（下载时双保险，谁活着用谁）
    fixed = list(out)
    for u in out:
        m = re.match(r'(https://www\.(?:haier|casarte|leader)\.com(?:\.cn)?)/(.+)', u)
        if m:
            alt = (f'https://image.{m.group(1).split("www.")[1]}/{m.group(2)}'
                   if 'leader' not in m.group(1) else f'https://image.leader.com.cn/{m.group(2)}')
            if alt not in seen:
                fixed.append(alt)
    return fixed


_PAR_LOCAL = {"at": 0.0, "pars": None}

def _par_local():
    """云端参数库本地副本（par_cloud.json，cloud.par_pull_cloud 拉取落盘）。
    按 mtime 惰性重载；读不到/没同步过返回空 dict——文案回源爬官网，行为跟以前一样。"""
    try:
        p = wp("par_cloud.json")
        mt = os.path.getmtime(p)
        if _PAR_LOCAL["pars"] is None or mt != _PAR_LOCAL["at"]:
            with io.open(p, encoding="utf-8") as f:
                _PAR_LOCAL["pars"] = (json.load(f).get("pars") or {})
            _PAR_LOCAL["at"] = mt
    except Exception:
        if _PAR_LOCAL["pars"] is None:
            _PAR_LOCAL["pars"] = {}
    return _PAR_LOCAL["pars"]

def _official_page_data(model, nm, sk, url, log, pname=''):
    """官网详情页 URL → data（2026-11-25 从 fetch_official 主循环抽出共用）：
    抓页 → title/pname 防串页 → 参数组 → 型号自报闸门（页面标型号≠请求弃用，
    无型号行扫全文自报）→ 参数/卖点/图。任何一道闸不过返回 None。"""
    s = SITES[sk]
    try:
        html = fetch(url, extra_headers={'Referer': s['home'] + '/'})
    except Exception:
        return None
    title = _clean((re.search(r'<title>(.*?)</title>', html, re.S) or [None, ''])[1])
    if pname:
        if nm not in norm_model(title + ' ' + pname):
            return None  # 防串页
    elif nm not in norm_model(title) and nm not in norm_model(html):
        return None  # 手工登记路径：title 和全文都不含请求型号 = 别家页
    groups = parse_groups(html)
    # 2026-11-19 型号自报闸门（BCD-335WLDPGU1 实锤）：串页详情页 title/pname 可能都过不了
    # 严检但参数表里白纸黑字写着别的型号（页面标 BCD-342WLLFDEDW9U1 ≠ 请求 BCD-335WLDPGU1），
    # 参数/卖点/图全是别家机器的。页面自己报的「型号」跟请求对不上 → 整页弃用换下一候选。
    _pagem = ''
    for _g, _kv in groups:
        for _k, _v in (_kv or []):
            _ks = str(_k).strip().lstrip('：: ')
            if _ks in ('型号', '产品型号', '商品型号') and str(_v).strip():
                _pagem = str(_v).strip().lstrip('：: ')
                break
        if _pagem:
            break
    if _pagem and norm_model(_pagem) != nm:
        log("官网[%s]型号对不上（页面标 %s ≠ %s），弃用换下一个" % (s['name'], _pagem[:30], model))
        return None
    if not _pagem and ('leader.com.cn' in url or 'haier.com' in url or 'casarte.com' in url):
        # 2026-11-20 补：官网通用页连「型号」行都没有（335WLLFDEDBXU1 实锤串 342 页），拒
        # 2026-11-24 宽容闸（BCD-283WLHC357SW 实锤误杀）：海尔官网详情页改版后
        # 参数表不再印「型号」行（型号在 title/JS 配置/页面文案里）——参数表没找到
        # 不再一票拒，扫页面全文：norm 后全文含请求型号 = 页面自报吻合，放行；
        # 全文都不含 = title/pname 命中只是搜索行数据、内容页是别家机器
        # （335WLDPGU1 串 342 页实锤），照旧拒。
        if nm not in norm_model(html):
            log("官网[%s]页面没标型号（通用页/串页嫌疑），弃用换下一个" % s['name'])
            return None
        log("官网[%s]参数表无型号行，页面全文自报吻合放行" % s['name'])
    pname_out = _clean(_strip_font(str(pname))) or title or model
    log("官网[%s]命中：%s / 参数 %d 组" % (s['name'], pname_out[:30], len(groups)))
    return {'source': '官网', 'brand': s['name'], 'pname': pname_out, 'price': '',
            'url': url, 'groups': [[g, kv] for g, kv in groups],
            'sellpoints': parse_sellpoints(html), 'imgs': extract_images(html, url)}


def _registered_official_urls(model):
    """手工登记的官网详情页 URL（kitset/<型号>/官网/官网URL.txt，一行一个）。
    2026-11-25 用户令「怎么抓取不抓取官网的呢」（EC8005-MV5U1 实锤）：官网检索接口
    （产品库+说明书库）和产品 sitemap 全都只收「在架在售」，下架/老款的详情页是
    孤儿页——官网站内搜不到、必应/百度程序内也定位不到（RSS 废/反爬），但页面本身
    还在。用户搜索引擎找到 URL 贴进登记文件，抓取链就能按正式详情页解析（全闸门
    防串机）。返回 URL 列表，没有返回 []。"""
    out = []
    try:
        import paths as _paths
        _regp = os.path.join(_paths.data_base(), "kitset", norm_model(model) or model,
                             "官网", "官网URL.txt")
        if os.path.isfile(_regp):
            with io.open(_regp, encoding="utf-8") as f:
                out = [x.strip() for x in f.read().replace("；", "\n").replace(";", "\n").splitlines()
                       if x.strip().lower().startswith("http")]
    except Exception:
        pass
    return out


def _registered_official_params(model):
    """手工登记的官网参数（kitset/<型号>/官网/官网参数.txt，键=值 一行一对）。
    2026-11-25 用户令「说明书的参数一点都没有」（EC8005-MV5U1 实锤）：下架/老款
    官网详情页内容可能整个下掉（只剩通用壳，站内检索不收录、详情页数据接口挖不到），
    说明书 PDF 又是全系杂值表（整页 OCR 错位、铁律禁用防串值）——搜索引擎快照里
    官网参数还在，用户复制贴进登记文件，抓取链按官网参数正主收进 props。
    值带「尺寸(宽x深x高)」标签行时 _parse_dims 会照常权威拆 dims。
    返回 [(键, 值)] 列表，没有返回 []。"""
    out = []
    try:
        import paths as _paths
        _regp = os.path.join(_paths.data_base(), "kitset", norm_model(model) or model,
                             "官网", "官网参数.txt")
        if os.path.isfile(_regp):
            with io.open(_regp, encoding="utf-8") as f:
                for ln in f.read().splitlines():
                    ln = ln.strip()
                    if not ln or ln.startswith("#") or "=" not in ln:
                        continue
                    k, _, v = ln.partition("=")
                    k, v = k.strip(), v.strip()
                    if k and v and v not in ("暂无数据", "暂无", "无", "-"):
                        out.append((k, v))
    except Exception:
        pass
    return out


def fetch_official(model, log, need_imgs=False):
    """官网三站顺序找；命中详情页→参数/卖点/产品名/价/图。没命中返回 None。

    2026-11-10 用户令「写文案是不是不需要再抓取数据就能写」：入口先查云端参数库
    （par_cloud.json），型号命中（≥3 条参数）直接组 data 返回——完全不打官网，
    秒级出参数、防反爬；参数库里没有 sellpoints/图，价格靠欣盛兜底（原逻辑不变）。

    need_imgs=True（2026-11-16 用户令「所有的都抓取放到 R2 里面」）：参数库命中也不短路，
    照样打官网拿图/官网直链/卖点；官网没抓到再退回参数库那份（参数照旧、图空），两不误。"""
    _kv = None
    try:
        _kv = _par_local().get(norm_model(model))
    except Exception:
        _kv = None
    if _kv and len(_kv) >= 3:
        if not need_imgs:
            log("参数库命中（%d 条参数），跳过官网抓取" % len(_kv))
            # 2026-11-10 深夜修：groups 必须 [[组名,[[k,v]...]]] 两层——之前直接给扁平
            # [[k,v]...]，_facts_text/build_desc 里 for a,b in kv 拿字符串拆就炸
            # （XQGL120-L732EH 实锤 not enough values to unpack (expected 2, got 1)）
            return {'source': '云端参数库', 'brand': '', 'pname': model, 'price': '',
                    'url': '', 'groups': [["参数", [[k, v] for k, v in _kv.items()]]],
                    'sellpoints': [], 'imgs': []}
        log("参数库命中（%d 条），但图库要图，继续打官网" % len(_kv))
    nm = norm_model(model)
    for sk in ('haier', 'casarte', 'leader'):
        s = SITES[sk]
        row = None
        for w in (model, re.sub(r'[^0-9A-Za-z-]', '', model), nm[:6]):
            try:
                row = match_row(site_search(sk, w), nm)
            except Exception:
                row = None
            if row:
                break
            time.sleep(0.4)
        if not row:
            continue
        pname = _clean(_strip_font(str(row.get('pname') or '')))
        price = _clean(str(row.get('price') or ''))
        url = str(row.get('docPubUrl') or row.get('docPuburl') or row.get('url') or '').strip()
        if url and not url.startswith('http'):
            url = 'https://' + url.lstrip('/')
        if not url:
            continue
        data = _official_page_data(model, nm, sk, url, log, pname=pname)
        if not data:
            continue
        data['price'] = price or data.get('price') or ''
        return data
    # 2026-11-25 用户令「怎么又是官网说明书欣盛都没抓取到东西呢」：三站零命中原来
    # 全是静默 continue，日志一行不打、用户以为官网层根本没跑——落空必须说出来。
    log("官网三站（海尔/卡萨帝/统帅）搜索零命中「%s」——官网没收录这台" % model)
    # 2026-11-25 手工登记兜底（EC8005-MV5U1 实锤）：官网检索接口（产品库+说明书库）
    # 和产品 sitemap 全只收「在架在售」，下架/老款详情页是孤儿页（站内搜不到），但
    # 页面本身还在——kitset/<型号>/官网/官网URL.txt 贴上 URL 就按正式详情页解析。
    _reg = _registered_official_urls(model)
    if _reg:
        log("官网检索没收录，试手工登记的 %d 个详情页 URL…" % len(_reg))
        for url in _reg:
            sk2 = ('casarte' if 'casarte.com' in url
                   else ('leader' if 'leader.com.cn' in url else 'haier'))
            data = _official_page_data(model, nm, sk2, url, log)
            if data:
                return data
    else:
        log("提示：官网有页但检索不收录的下架/老款，把详情页 URL 贴进 "
            "kitset\\<型号>\\官网\\官网URL.txt（一行一个）即可自动抓")
    # 手工参数登记（2026-11-25 EC8005-MV5U1 实锤）：下架款详情页内容整个下掉只剩壳
    # （URL 在页也死的），但搜索引擎快照里官网参数还在——贴进 官网参数.txt 正主收编。
    _props_reg = _registered_official_params(model)
    if _props_reg:
        log("收编手工参数登记（官网参数.txt）%d 条" % len(_props_reg))
        return {'source': '官网', 'brand': '', 'pname': model,
                'price': '',
                'url': (_reg[0] if _reg else ''),
                'groups': [["参数", [[k, v] for k, v in _props_reg]]],
                'sellpoints': [], 'imgs': []}
    if _kv and len(_kv) >= 3:
        log("官网没抓到可用详情页，退回参数库（%d 条参数、无图）" % len(_kv))
        return {'source': '云端参数库', 'brand': '', 'pname': model, 'price': '',
                'url': '', 'groups': [["参数", [[k, v] for k, v in _kv.items()]]],
                'sellpoints': [], 'imgs': []}
    return None


# ---------------------------------------------------------------- 欣盛兜底
def _load_model_code_map():
    """payload.json 里 mo→code 对码表（卡片 YS物料编码 = 欣盛商品编码同一套）"""
    out = {}
    try:
        with io.open(wp("payload.json"), encoding="utf-8") as f:
            for r in (json.load(f).get("rows") or []):
                mo, code = r.get("mo") or "", r.get("code") or ""
                if mo and code:
                    out[norm_model(mo)] = code
    except Exception:
        pass
    return out


TOK_RE = re.compile(r'[A-Z]{1,4}\d[A-Z0-9\-]{4,}')


def fetch_xinsheng(model, log):
    """欣盛商城库（只读）：payload 对码 → 名字抠型号兜底。"""
    p = wp("xinsheng.sqlite3")
    if not os.path.isfile(p):
        return None
    nm = norm_model(model)
    try:
        con = sqlite3.connect("file:%s?mode=ro" % p.replace("\\", "/"), uri=True)
        code = _load_model_code_map().get(nm)
        row = None
        if code:
            row = con.execute("SELECT code,name,sale_price,album_urls,pid FROM products WHERE code=?",
                              (code,)).fetchone()
        if not row:
            for code, name, sp, al, pid in con.execute(
                    "SELECT code,name,sale_price,album_urls,pid FROM products "
                    "WHERE code IS NOT NULL AND code != ''"):
                toks = TOK_RE.findall((name or '').upper())
                if toks:
                    tn = norm_model(max(toks, key=len))
                    if tn and (tn == nm or tn in nm or nm.startswith(tn)):
                        row = (code, name, sp, al, pid)
                        break
        con.close()
    except Exception:
        return None
    if not row:
        log("欣盛商城没对上「%s」（YS编码/商品名零命中）" % model)
        return None
    code, name, sp, al, pid = row
    album = []
    try:
        album = [u for u in json.loads(al or "[]") if isinstance(u, str) and u.startswith("http")]
    except Exception:
        pass
    log("欣盛商城命中：%s" % (name or '')[:30])
    return {'source': '欣盛商城', 'brand': '', 'pname': name or model, 'price': str(sp or ''),
            'url': 'https://ys.longyangdq.cn/', 'groups': [], 'sellpoints': [], 'imgs': album,
            'pid': pid}   # pid 带出（2026-11-21：详情长图读参数要拿它请求 Products 接口）


# ---------------------------------------------------------------- 欣盛详情长图读参数
_XS_API_URL = ("https://ys.longyangdq.cn/client/Products/index?iShopId=&terminaltype=PC&token=&id=%s")
_XS_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
          "Chrome/131.0.0.0 Safari/537.36")
# ---------------------------------------------------------------- 海尔电子说明书站参数
# 2026-11-21 用户令「参数也可以去 hzy.haier.com/cn/vipcode/eleInstruction 找」：
# 链路 型号 → getProductBrandNameByProductCode（拿平台码 productCode/propertyExist）
#      → getProDescription（拿说明书 H5 页 URL，washerh5.haier.net）
#      → 同目录 prod.json「技术参数介绍」table_heng_2lie 结构化表（纯接口、秒级、零视觉）。
# 实锤：hzy.haier.com/washerh5.haier.net 都没被 WAF 封（被封的是 www.casarte/www.haier 主站）；
# CWC8-B57GHU1 13 行参数与欣盛详情图 8 条完全吻合。
_HZY_TABLE_CODES = {
    "rated_voltage": "额定电压",
    "rated_frequency": "额定频率",
    "rated_power": "额定输入功率",
    "water_pressure": "水压",
    "tableware_set_num": "餐具装载容量",
    "water_efficiency_level": "水效等级",
    "installation_method": "安装方式",
    "overall_width_depth_height": "整机外形尺寸(宽*深*高mm)",
    "openpore_width_depth_height": "最小开孔尺寸(宽*深*高mm)",
    "countertop_width_depth": "台面尺寸(宽*深mm)",
    "without_countertop_width_depth_height": "无台面尺寸(宽*深*高mm)",
    "door_body_occupancy_width_mm": "门体占用宽度(mm)",
}


# ---------------------------------------------------------------- 电子说明书站全量抓（宝窗口新链第二层）
# 2026-11-23 用户令「宝窗口找图跟数据全改：优先官网，官网没有的直接去说明书站，
# 把型号所有图片跟参数、使用说明下载下来再扔给 AI 写文案」：
#   ① rows      「技术数据/技术规格」节点 tr 表格参数
#   ② imgs      全树 SMO 页内 image/*.png|jpg（带节点名；装饰 artwork/ 与 svg/gif 排除）
#   ③ size_imgs 「尺寸/安装要求」节点页内图（尺寸线稿）
#   ④ manual    使用说明文字（安全/安装/保养…，给 AI 当真料）
# 实测（2026-11-23）：C1 HD10L5CLU1（pcode CEAAH9004_C）正面 3885×3829 透明底 PNG、
# LES50H-AC5（GA0SZR00P_A）外观图 3524×2215，全部原图尺寸可直进图池。
_BOOK_PARAM_NAMES = ("技术数据", "技术规格", "技术参数", "规格参数", "产品规格", "产品参数")
_BOOK_MANUAL_NAMES = ("安全注意", "注意事", "警告", "使用方法", "安装方法", "清洗保养",
                      "维护", "产品特色", "功能介绍", "洗涤注意", "使用方面", "疑难解答")
_BOOK_ROW_HEADS = ("项目", "内容", "项目名称", "参数名称", "名称", "条目")
_BOOK_TEXT_MAX = 30


def _book_find_entry(_post, model, nm, log):
    """型号 → 说明书站产品条目（防串机 + 模糊重试）。
    2026-11-23 用户令「说明书你搜索型号我不管是什么格式的全部下载下来」：
    站内机型登记常带空格（C8 U12G3 实锤，整码搜索 total=0，站内搜索是子串匹配
    『U12G3』才命中）；且收录标记不可信（CEABA2017 manualExist=0 但 PDF 真实存在，
    getProDescription 才是唯一的真话）——整码搜不到就逐字裁前缀重试，
    按归一化型号比对选回正确那台。命中返回 entry dict，没命中返回 {}。"""
    try:
        hits = _post("product/getProductBrandNameByProductCode",
                     {"productCode": model}).get("data") or []
    except Exception:
        hits = []
    e = next((x for x in hits
              if norm_model(x.get("productModel") or "") == nm), {})
    if not e:
        q = str(model)
        for _ in range(4):
            q = q[1:]
            if len(q) < 4:
                break
            try:
                hits = _post("product/getProductBrandNameByProductCode",
                             {"productCode": q}).get("data") or []
            except Exception:
                hits = []
            e = next((x for x in hits
                      if norm_model(x.get("productModel") or "") == nm), {})
            if e:
                log("说明书站模糊命中：%s（码 %s）"
                    % (e.get("productModel"), e.get("productCode")))
                break
    if not e:
        # 2026-11-25 源表手抖兜底（XQB120-B53VE1 ↔ 站上 XQB120-BS5VE1，5/S 打反
        # 实锤：机器真实在册但精确/裁前缀全查不着）。站内搜索=子串匹配且固定回
        # 字母序前 5 条（XQB120- total=33 只回 BA*，page/pageNum/pageSize 全无效
        # 实测）——策略=破折号后逐位前缀茎 + 易混字符替身（5↔S/8↔B/0↔O/1↔I/
        # 2↔Z/6↔G）生成一组短茎逐个查（~5 次 POST），命中并集里 difflib 挑最像
        # （≥0.88 且长度差 ≤1 才收）；命中型号由调用方接管防串机并打显式日志。
        import difflib
        _cnf = {"5": "S", "S": "5", "8": "B", "B": "8", "0": "O", "O": "0",
                "1": "I", "I": "1", "2": "Z", "Z": "2", "6": "G", "G": "6"}
        _s = str(model)
        _dash = _s.find("-")
        _stems = []
        if _dash >= 0:
            _head, _tail = _s[:_dash + 1], _s[_dash + 1:]
            for j in range(1, min(4, len(_tail)) + 1):
                _stems.append(_head + _tail[:j])
                for c in _cnf.get(_tail[j - 1], ""):
                    _stems.append(_head + _tail[:j - 1] + c)
        else:
            for j in range(4, min(9, len(_s)) + 1):
                _stems.append(_s[:j])
        _pool, _seen_s = [], set()
        for st in _stems:
            if not st or len(st) < 4 or st in _seen_s:
                continue
            _seen_s.add(st)
            try:
                _pool.extend(_post("product/getProductBrandNameByProductCode",
                                   {"productCode": st}).get("data") or [])
            except Exception:
                pass
        best, _bs = {}, 0.0
        for x in _pool:
            pm = norm_model(x.get("productModel") or "")
            if not pm or abs(len(pm) - len(nm)) > 1:
                continue
            r = difflib.SequenceMatcher(None, nm, pm).ratio()
            if r > _bs:
                best, _bs = x, r
        if best and _bs >= 0.88:
            e = best
            log("说明书站系列模糊命中 %s（请求 %s 相似度 %.2f——源数据疑似手抖）"
                % (best.get("productModel"), model, _bs))
    return e or {}


def _url_esc(u):
    """URL 里中文等非 ASCII 字符 percent-encode（2026-11-24 EC8002-MG3U1 实锤：
    VIP 码站 PDF 说明书地址带中文路径，Request 直接用 → http.client 对请求行
    ascii 编码炸 UnicodeEncodeError → PDF 链整体失效、说明书文件夹空。
    已编码的 %xx 原样保留，ASCII 部分（含保留字符）不动。"""
    try:
        return urllib.parse.quote(str(u), safe="%/:=&?~#+!$,;'@()*[]")
    except Exception:
        return u


def _book_pdf(model, url, pcode, log):
    """PDF 整本说明书（2026-11-23 用户令「不管什么格式的全部下载下来」）：
    下载存 kitset/<型号>/说明书/电子说明书.pdf（下过不再重下，限速礼貌抓），
    PyMuPDF 解析——参数页抠「名称 值」行，内嵌位图全导出，含「尺寸」+毫米数页
    整页 2x 渲染当尺寸线稿（矢量线稿抠不出位图只能整页渲）。"""
    url = _url_esc(url)
    try:
        import kitset as _ks
        mdir = os.path.join(_ks.model_dir(model), "说明书")
    except Exception:
        mdir = os.path.join("kitset", norm_model(model), "说明书")
    os.makedirs(mdir, exist_ok=True)
    pdf_fp = os.path.join(mdir, "电子说明书.pdf")
    if not os.path.isfile(pdf_fp):
        try:
            _polite_wait(url)
            req = urllib.request.Request(url, headers={
                "User-Agent": _XS_UA, "Referer": "https://hzy.haier.com/"})
            with urlopen_ssl(req, timeout=60) as r:
                raw = r.read()
            if len(raw) < 3000 or b"%PDF" not in raw[:300]:
                log("说明书 PDF 下载异常（%d 字节），放弃" % len(raw))
                return {}
            with io.open(pdf_fp, "wb") as f:
                f.write(raw)
            log("说明书 PDF 已下载（%.1f MB）→ %s" % (len(raw) / 1048576.0, pdf_fp))
        except Exception as ex:
            log("说明书 PDF 下载失败：%s" % str(ex)[:80])
            return {}
    try:
        import pymupdf as fitz  # PyMuPDF 新名（fitz 旧名已弃用）
    except Exception:
        try:
            import fitz
        except Exception:
            log("说明书 PDF 已存盘但缺解析库（requirements 里 PyMuPDF），参数图先不解析")
            return {}
    try:
        doc = fitz.open(pdf_fp)
    except Exception as ex:
        log("说明书 PDF 打不开：%s" % str(ex)[:80])
        return {}
    rows, manual, imgs, size_imgs, dts = [], [], [], [], []
    seen_r = set()
    # 先探有没有文字层：扫描版 PDF（C8U12G3 实锤 32 页 14 字符）没有文本，
    # 只能整页渲染当图——参数靠现有视觉链认，机图/尺寸线稿靠 _pick_prod 启发式+AI
    _tot_txt = 0
    try:
        for pi in range(doc.page_count):
            _tot_txt += len((doc.load_page(pi).get_text() or "").strip())
    except Exception:
        pass
    _scanned = _tot_txt < 200
    if _scanned:
        log("说明书 PDF 是扫描版（全 %d 页无文字层），整页渲染进图池" % doc.page_count)
    try:
        for pi in range(doc.page_count):
            if _scanned:
                try:
                    pix = doc.load_page(pi).get_pixmap(matrix=fitz.Matrix(2, 2))
                    fp = os.path.join(mdir, "pdf_p%02d.png" % (pi + 1))
                    pix.save(fp)
                    imgs.append(("说明书PDF 第%d页" % (pi + 1), fp))
                    pix = None
                except Exception:
                    pass
                continue
            page = doc.load_page(pi)
            # 内嵌位图全导出（小图/装饰在 _pick_prod 有 250px 尺寸闸，不用这层挑）
            try:
                for im in page.get_images(full=True):
                    try:
                        pix = fitz.Pixmap(doc, im[0])
                        if pix.width < 300 or pix.height < 300:
                            pix = None
                            continue
                        if pix.colorspace and pix.colorspace.n > 3:
                            pix = fitz.Pixmap(fitz.csRGB, pix)
                        fp = os.path.join(mdir, "pdf_p%d_%d.png" % (pi + 1, im[0]))
                        pix.save(fp)
                        imgs.append(("说明书PDF 第%d页" % (pi + 1), fp))
                        pix = None
                    except Exception:
                        continue
            except Exception:
                pass
            try:
                txt = page.get_text() or ""
            except Exception:
                txt = ""
            if not txt:
                continue
            # 参数行：「名称 值」两段式（中文/字母名称 2~14 字），只在参数页抠防噪音
            if any(w in txt for w in _BOOK_PARAM_NAMES) or "规格" in txt:
                for ln in txt.splitlines():
                    t = " ".join(ln.split())
                    m = re.match(r"^([\u4e00-\u9fa5A-Za-z／/（）()·\*x×]{2,14}?)\s+(.{1,40})$", t)
                    if not m:
                        continue
                    k, v = m.group(1).strip(), m.group(2).strip()
                    if k in seen_r or k in _BOOK_ROW_HEADS or not v \
                            or re.fullmatch(r"\d+", v):
                        continue
                    seen_r.add(k)
                    rows.append((k, v))
            # 说明要点（给 AI 当真料）
            if any(w in txt for w in _BOOK_MANUAL_NAMES):
                for ln in txt.splitlines():
                    t = " ".join(ln.split())
                    if 8 <= len(t) <= 100 \
                            and not t.lower().startswith(("http", "www")) \
                            and t not in manual:
                        manual.append(t)
                    if len(manual) >= _BOOK_TEXT_MAX:
                        break
            # 尺寸页：整页渲染当尺寸线稿（同页 a=825mm 式数值抠成 dim_table，图注合成用）
            _mm = re.findall(r"([a-dA-D])\s*[（(]?\s*mm\s*[）)]?\s*[=：:]?\s*(\d{3,4})", txt)
            if "尺寸" in txt:
                try:
                    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
                    fp = os.path.join(mdir, "pdf_size_p%d.png" % (pi + 1))
                    pix.save(fp)
                    imgs.append(("说明书PDF 尺寸图 第%d页" % (pi + 1), fp))
                    size_imgs.append(("说明书PDF 尺寸图 第%d页" % (pi + 1), fp))
                except Exception:
                    pass
                if len(_mm) >= 2:
                    dts.append({"node": "说明书PDF 第%d页" % (pi + 1),
                                "labels": [a.upper() for a, _v in _mm],
                                "vals": {model: [int(v) for _a, v in _mm]}})
                    log("说明书 PDF 尺寸页数值：%s"
                        % "；".join("%s=%s" % (a, v) for a, v in _mm))
    finally:
        doc.close()
    if _scanned:
        # 2026-11-23 用户令「视觉挑页做好，还是老样子，拼成一张大的让视觉去找」+
        # 「写文案的数据全部用说明书的数据，连保修时间也可以获取」：扫描版没有文字层，
        # 只能靠视觉——全部页拼大图挑出「产品尺寸示意图」页和「规格表」页，尺寸页进
        # size_imgs（+读毫米数字），规格页读出参数行（品类/容量/保修）当 props。
        try:
            _v_sz, _v_dt, _v_rows = _book_scanned_vision(imgs, mdir, model, log)
            if _v_sz:
                size_imgs.extend(_v_sz)
                imgs.extend(_v_sz)     # 尺寸页也进图池（_book_size_urls 强信号）
            if _v_dt:
                dts.extend(_v_dt)
            for _k, _v in (_v_rows or []):
                if all(_k != r[0] for r in rows):
                    rows.append((_k, _v))
        except Exception as _ve:
            log("扫描版视觉挑页失败（不影响出图）：%s" % str(_ve)[:80])
    log("说明书 PDF 解析：参数 %d 条 / 图 %d 张（尺寸页 %d）/ 说明要点 %d 条"
        % (len(rows), len(imgs), len(size_imgs), len(manual)))
    return {"rows": rows, "imgs": imgs, "size_imgs": size_imgs,
            "manual": manual, "dim_table": dts, "url": url, "pcode": pcode,
            "brand": "", "root": "电子说明书PDF", "scanned": _scanned}


def _book_dump(model, imgs, size_imgs, log):
    """说明书站图片全量落盘（2026-11-23 用户令「说明书站的下载我要的是全」）：
    以前只在 kitset 候选循环里顺手存，拿到主图+尺寸图就 break，几十页说明书只落几张
    （LES60H-AC5 实锤 3 张）。现在 book 抓到的每张图都存 说明书/。
    文件名直接用站上的原始图号（image/G795446.png → G795446.png）：天然唯一，
    重跑/并发都不会撞号重复（顺序号 src_N 两趟跑会各编一套，LES60H 实锤）；已存在跳过。"""
    try:
        import kitset as _ks
        _dir = os.path.join(_ks.model_dir(model), "说明书")
        os.makedirs(_dir, exist_ok=True)
    except Exception as e:
        if log:
            log("说明书图落盘目录失败：%r" % (e,))
        return
    urls = []
    for _n, u in list(imgs or []) + list(size_imgs or []):
        if u and u not in urls:
            urls.append(u)
    def _fn_of(u):
        pr = urllib.parse.urlparse(u)
        _bn = os.path.basename(urllib.parse.unquote(pr.path)) or ""
        _bn = re.sub(r"[^0-9A-Za-z._-]", "_", _bn)
        if _bn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            return _bn
        import hashlib
        return "img_%s%s" % (hashlib.md5(u.encode()).hexdigest()[:10],
                             os.path.splitext(_bn)[1] or ".jpg")

    added = 0

    def _small_img_ok(raw):
        """小体积图甄别（2026-11-28 CWC8 实锤 119x237 真内容图只有 1392 字节）：
        PNG 解宽高、JPEG 认图头——尺寸 >=60px 或体积 >=800 字节且是真图就留，
        真 1x1 占位/装饰 icon 才丢。"""
        if not raw or len(raw) < 300:
            return False
        try:
            if raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) >= 24:
                import struct as _s
                w, h = _s.unpack(">II", raw[16:24])
                return int(w) >= 60 and int(h) >= 60
            if raw[:2] == b"\xff\xd8":
                return len(raw) >= 800
            if raw[:4] in (b"RIFF", b"GIF8"):
                return len(raw) >= 800
        except Exception:
            return False
        return False

    def _grab(u, tmo):
        nonlocal added
        fp = os.path.join(_dir, _fn_of(u))
        if os.path.isfile(fp) and os.path.getsize(fp) > 3000:
            return True   # 已下过（幂等，不重下不重复）
        pr = urllib.parse.urlparse(u)
        hdr = {"User-Agent": _XS_UA, "Referer": "%s://%s/" % (pr.scheme, pr.netloc)}
        _polite_wait(u)
        try:
            with urlopen_ssl(urllib.request.Request(u, headers=hdr), timeout=tmo) as r:
                raw = r.read()
        except Exception:
            return False
        if not raw:
            return False
        if len(raw) < 3000 and not _small_img_ok(raw):
            return True   # 图标/占位小图不占席位
        try:
            with io.open(fp, "wb") as f:
                f.write(raw)
        except Exception:
            return False
        added += 1
        return True

    # 2026-11-28 用户令「说明书的图没有下载全面」：CWC8-B27WEU1 实锤 91 张落 77——
    # 下载失败静默 continue 没人管。第一轮过后对失败 URL 补漏重试一轮（超时放宽），
    # 终态还缺就明说缺几张，不再默默吞掉。
    _miss = [u for u in urls if not _grab(u, 20)]
    if _miss:
        if log:
            log("说明书图第一轮缺 %d 张，补漏重试…" % len(_miss))
        _miss = [u for u in _miss if not _grab(u, 40)]
    if log:
        log("说明书图落盘：新增 %d 张（目录现有 %d 张图）%s"
            % (added, len([f for f in os.listdir(_dir)
                           if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]),
               "" if not _miss else "；仍有 %d 张下载失败：%s"
               % (len(_miss), " ".join(_fn_of(u) for u in _miss[:6]))))


def _book_fetch(model, log):
    """电子说明书站全量抓。防串机：树根 name 必须含请求型号（norm 归一比对）。
    命中返回 dict（见上注释），没命中/失败返回 {}。"""
    nm = norm_model(model)
    hdrs = {"User-Agent": _XS_UA,
            "Referer": "https://hzy.haier.com/cn/vipcode/eleInstruction"}

    def _post(path, data):
        u = ("https://hzy.haier.com/vipCode/%s?vipCode_domainName=&vipCode_ssotoken="
             "&vipCode_userId=" % path)
        _polite_wait(u)
        req = urllib.request.Request(u, data=urllib.parse.urlencode(data).encode(),
                                     headers={**hdrs,
                                              "Content-Type": "application/x-www-form-urlencoded",
                                              "X-Requested-With": "XMLHttpRequest"})
        with urlopen_ssl(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8", "replace"))

    # 1. 型号 → 产品码（防串机 + 模糊重试，_book_find_entry 里有 11-23 实锤注释）
    try:
        e = _book_find_entry(_post, model, nm, log)
        if not e:
            log("说明书站没收录该型号（或对不上），跳过")
            return {}
        pcode = str(e.get("productCode") or "")
        if not pcode:
            return {}
    except Exception as ex:
        log("说明书站查询失败：%s" % str(ex)[:80])
        return {}
    # 2026-11-25 防串机基座换成命中机（XQB120-B53VE1→站上真机 XQB120-BS5VE1 实锤）：
    # 树根/参数页比对一律用命中型号，请求型号只留日志——命中机就是这台，比对继续用
    # 请求型号会把真机误当串机整链弃用。
    _pm_hit = str(e.get("productModel") or "").strip()
    model_eff = _pm_hit or model
    nm_eff = norm_model(model_eff) or nm
    if nm_eff != nm:
        log("说明书站命中机 %s ≠ 请求 %s（源数据疑似手抖），防串机按命中机走" % (model_eff, model))
    # 2. 产品码 → 说明书地址（type=1 H5 电子书 / type=2 PDF 整本，11-23 用户令
    # 「不管什么格式的全部下载下来」——PDF 走 _book_pdf 下载整本+解析）
    try:
        d2 = _post("product/getProDescription", {"code": pcode})
        url = str(d2.get("resultMsg") or "")
        _btype = str(d2.get("type") or "")
        if "http" not in url:
            return {}
    except Exception as ex:
        log("说明书 H5 页查询失败：%s" % str(ex)[:80])
        return {}
    if _btype == "2" or url.lower().split("?")[0].endswith(".pdf"):
        return _book_pdf(model, url, pcode, log)
    # 3. washerh5 洗衣机/干衣机壳（2026-11-25 新增：XQB120-BS5VE1 实锤——
    # washShare/ies/<码>/<版本>/web 是 Vite 壳，SUMEBookMap 解析器吃不到被
    # 「形态不符」跳过；数据=同目录 prod.json 物料树）
    if "/washShare/ies/" in url:
        return _book_washerh5(model, model_eff, url, pcode, nm_eff, hdrs, log)
    # 3.5 obs-cpzx 单页 H5 说明书（2026-12-02 CS34B2U1 实锤：getProDescription 返回
    # file.c.haier.net/obs-cpzx/materialprod/edocs/<物料码>/<物料码>.html——整本书就一页
    # HTML，内容按 section 分章（第一印象/用前准备/日常使用/维护保养/答疑解惑），
    # 图走相对路径 images/haier/<物料码>/*.jpg、懒加载 data-src。原四种形态全吃不到它
    # （走到 SUMEBookMap 检查报「不是 SUMEBookMap 形态」跳过 → 说明书目录全空）。
    # 收法：导航章节当节点名，img 按位置归属最近 section；title 做防串机（必须含型号）。
    # 2026-12-04 BCD-536WGHSSEDSD 实锤：条件里的 pr 从未定义——URL 含 /edocs/ 时
    # 短路求值不评估第二支不炸，同域名但 URL 不含 /edocs/ 的型号（obs-cpzx 新链
    # 全走 file.c.haier.net）直接 UnboundLocalError，说明书全量抓取整层报废。
    _pr_u = urllib.parse.urlparse(url)
    if "/edocs/" in url or "file.c.haier.net" in (_pr_u.netloc or ""):
        _polite_wait(url)
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urlopen_ssl(req, timeout=20) as r:
                html = r.read().decode("utf-8", "replace")
        except Exception as ex:
            log("单页说明书拉取失败：%s" % str(ex)[:80])
            return {}
        _t = re.search(r"<title>([^<]*)</title>", html, re.I)
        _root = str(_t.group(1) or "").strip() if _t else ""
        _root_nm = norm_model(_root.replace("说明书", "").replace("使用说明书", ""))
        if not (_root_nm and nm_eff in _root_nm):
            log("单页说明书型号对不上（title %s 不含 %s），弃用" % (_root, model_eff))
            return {}
        _base_u = url.rsplit("/", 1)[0] + "/"
        # 章节：导航 <a href="#id">标题</a>（去重保序）
        _secs = []
        for _sid, _ttl in re.findall(r'<a[^>]+href="#([\w-]+)"[^>]*>([^<]{2,20})</a>', html):
            if _ttl and ("#" + _sid) not in html[:html.find('href="#' + _sid + '"')] and \
                    all(_sid != s for s, _ in _secs):
                _secs.append((_sid, _ttl))
        _sec_pos = [(html.find('id="%s"' % s), t) for s, t in _secs]
        _sec_pos = [(p, t) for p, t in _sec_pos if p >= 0]
        imgs, size_imgs, manual = [], [], []
        seen_i = set()
        for m in re.finditer(r'<img[^>]+?(?:data-src|src)=["\']([^"\']+\.(?:jpe?g|png|webp))["\']',
                             html, re.I):
            sl = m.group(1).lower()
            if "blank.png" in sl or "icon" in sl or "logo" in sl or "favicon" in sl \
                    or re.search(r"(arr\d?|signal|saoma|mast_|clearicon|searchicon|"
                                 r"toptitle|eleinstruction|bottomimg)", sl):
                continue   # 壳装饰图（导航箭头/扫码引导等），不是说明书内容
            u2 = urllib.parse.urljoin(_base_u, m.group(1))
            if u2 in seen_i or not re.search(r"\.(png|jpe?g|webp)(\?|$)", u2, re.I):
                continue
            seen_i.add(u2)
            n = "说明书"
            for p, t in _sec_pos:
                if p < m.start():
                    n = t
            if any(w in n for w in ("尺寸", "安装", "用前准备", "参数")):
                size_imgs.append((n, u2))
            imgs.append((n, u2))
        if not imgs:
            log("单页说明书没有收到图（页面形态再变），跳过")
            return {}
        # 说明要点：章节标题+书名给个基本盘（单页书正文多为图，文字有限）
        manual = [_root] + [t for _, t in _secs]
        log("单页说明书全量：图 %d 张（尺寸/安装 %d）" % (len(imgs), len(size_imgs)))
        try:
            _book_dump(model, imgs, size_imgs, log)
        except Exception as _e:
            log("说明书图全量落盘异常：%r" % (_e,))
        return {"rows": [], "imgs": imgs, "size_imgs": size_imgs, "manual": manual,
                "dim_table": [], "url": url, "pcode": pcode, "brand": "", "root": _root}
    # 4. SUMEBookMap 树
    pr = urllib.parse.urlparse(url)
    segs = [s for s in pr.path.split("/") if s]
    ind = ""
    brand_seg = ""
    for i, s in enumerate(segs):
        if s == "app" and i + 2 < len(segs) and segs[i + 1] in ("casarte", "haier", "leader"):
            brand_seg = segs[i + 1]     # /app/{品牌}/{行业码}/…
            ind = segs[i + 2]
            break
    pc = (urllib.parse.parse_qs(pr.query).get("productCode") or [""])[0]
    if not ind or not pc:
        log("说明书页不是 SUMEBookMap 形态（%s），跳过" % pr.netloc)
        return {}
    base = "%s://%s/app/api/%s/casarteSUMEBookMap/%s/static/html-casarte/" % (
        pr.scheme, pr.netloc, ind, urllib.parse.quote(pc))
    try:
        _polite_wait(base)
        req = urllib.request.Request(base + "casarteSUMEBookMap.json", headers=hdrs)
        with urlopen_ssl(req, timeout=20) as r:
            tree = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as ex:
        log("说明书树拉取失败：%s" % str(ex)[:80])
        return {}
    # 2026-11-23 放宽：根标常带颜色/卖点前缀（星蕴银拉丝BCD-400WLLTDEDS9U1 实锤被
    # 全等比对误拒、整链失效）——改为根标 norm 后【包含】请求型号即放行；
    # 必须含完整型号才过，根标是别的型号时依然拦得住，防串机不放松。
    _root_nm = norm_model(str(tree.get("name") or "").replace("说明书", "").replace("使用说明书", ""))
    if not (_root_nm and nm_eff in _root_nm):
        log("说明书型号对不上（根标 %s 不含 %s），弃用" % (tree.get("name"), model_eff))
        return {}
    # 全树收节点（递归所有键——各品牌树键名不统一，probe 实锤 WAS/WAT 两形态都能收全）
    nodes = []

    def _walk(node):
        if isinstance(node, dict):
            h = str(node.get("href") or "").strip()
            n = str(node.get("name") or "").strip()
            if h and n and h.lower().endswith(".html"):
                nodes.append((n, h))
            for v in node.values():
                _walk(v)
        elif isinstance(node, list):
            for v in node:
                _walk(v)

    _walk(tree)
    nodes = nodes[:80]
    # 拉全部 SMO 页（藏着爬 2026-11-27：8 并发机枪式连发是 WAF 头号特征，
    # 改 2 路 + _polite_wait 同域随机间隔排队；慢一点但稳）
    pages = {}
    _hrefs = [h for _n, h in nodes]

    def _get(h):
        u = h if h.startswith("http") else base + h.lstrip("./")
        u = _url_esc(u)
        _polite_wait(u)
        try:
            req = urllib.request.Request(u, headers=hdrs)
            with urlopen_ssl(req, timeout=15) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            return ""

    try:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as ex:
            for (n, h), html in zip(nodes, ex.map(_get, _hrefs)):
                pages[h] = html
    except Exception:
        for n, h in nodes:
            pages[h] = _get(h)
    # 2026-11-28 用户令「说明书的图没有下载全面」：CWC8-B27WEU1 实锤书尾页
    # （程序运行/预约/智能物联/疑问解答）并发+限速下超时拉空，该页 img 全漏——
    # 拉空的页补一轮串行重试（单线程慢一点，但尾部页不会整页丢）。
    _empty = [h for h in _hrefs if not (pages.get(h) or "").strip()]
    if _empty:
        if log:
            log("说明书 %d 页第一轮拉空，串行补漏重试…" % len(_empty))
        for h in _empty:
            pages[h] = _get(h)
    # 逐页解析：参数行 / 图 / 说明文字 / 尺寸数值表
    imgs, size_imgs, rows, manual, dim_tables = [], [], [], [], []
    seen_i, seen_r = set(), set()
    for n, h in nodes:
        html = pages.get(h) or ""
        if not html:
            continue
        if any(w in n for w in _BOOK_PARAM_NAMES):
            for tr in re.findall(r"<tr[\s\S]*?</tr>", html, re.I):
                cells = [re.sub(r"<[^>]+>", "", c).strip()
                         for c in re.findall(r"<t[dh][^>]*>([\s\S]*?)</t[dh]>", tr, re.I)]
                cells = [c for c in cells if c]
                if len(cells) >= 2 and cells[0] not in seen_r \
                        and cells[0] not in _BOOK_ROW_HEADS:
                    seen_r.add(cells[0])
                    rows.append((cells[0], cells[1]))
        # 尺寸数值表（2026-11-23 LES50H-AC5 实锤：说明书线稿只标字母 a1/b1/d1，
        # 毫米数在同页表格里「型号 a（mm） b（mm）…」——图上没数字，_nums_gate 必挂，
        # 表格抠出来跟线稿合成才有真尺寸图）。表头行=「型号」开头且带「字母（mm）」列。
        _trs = [([re.sub(r"<[^>]+>", "", c).strip()
                  for c in re.findall(r"<t[dh][^>]*>([\s\S]*?)</t[dh]>", tr, re.I)])
                for tr in re.findall(r"<tr[\s\S]*?</tr>", html, re.I)]
        _trs = [[c for c in r if c] for r in _trs]
        _i = 0
        while _i < len(_trs):
            r0 = _trs[_i]
            if len(r0) >= 2 and "型号" in r0[0] \
                    and sum(1 for c in r0[1:] if re.fullmatch(r"[a-zA-Z]{1,3}\d?（mm）", c)) >= max(1, len(r0) - 2):
                labels = [re.sub(r"（mm）$", "", c) for c in r0[1:]]
                _i += 1
                vals = {}
                while _i < len(_trs):
                    r1 = _trs[_i]
                    if len(r1) == len(r0) and re.match(r"^[A-Za-z][A-Za-z0-9\- ]{3,}$", r1[0]) \
                            and all(re.fullmatch(r"\d+(\.\d+)?", c) for c in r1[1:]):
                        vals[r1[0]] = [float(v) if "." in v else int(v) for v in r1[1:]]
                        _i += 1
                    else:
                        break
                if vals:
                    dim_tables.append({"node": n, "labels": labels, "vals": vals})
                    log("说明书尺寸数值表（%s）：%s" % (n, "；".join(
                        "%s=%s" % (m, "/".join(str(x) for x in v)) for m, v in vals.items())))
                continue
            _i += 1
        for src in re.findall(r'<img[^>]+src=["\']([^"\']+)["\']', html, re.I):
            sl = src.lower()
            if "artwork/" in sl or sl.endswith((".svg", ".gif")):
                continue
            u2 = urllib.parse.urljoin(base, src)
            if not re.search(r"\.(png|jpe?g|webp)(\?|$)", u2, re.I) or u2 in seen_i:
                continue
            seen_i.add(u2)
            if any(w in n for w in ("尺寸", "安装要求", "安装方法")):
                size_imgs.append((n, u2))
            imgs.append((n, u2))
        if any(w in n for w in _BOOK_MANUAL_NAMES):
            body = re.sub(r"<(script|style)[\s\S]*?</\1>", "", html, flags=re.I)
            cnt = 0
            for m in re.findall(r"<(?:li|p)[^>]*>([\s\S]*?)</(?:li|p)>", body, re.I):
                t = re.sub(r"<[^>]+>", "", m)
                t = re.sub(r"\s+", " ", t).strip()
                if 6 <= len(t) <= 100 and not t.lower().startswith(("http", "www")) \
                        and t not in manual:
                    manual.append(t)
                    cnt += 1
                if cnt >= 8 or len(manual) >= _BOOK_TEXT_MAX:
                    break
    brand = {"casarte": "卡萨帝", "leader": "统帅", "haier": "海尔"}.get(brand_seg, "")
    # 图排序（C1 HD10L5CLU1 全树 192 张实锤）：机器形态/尺寸类节点排前，
    # 程序表/注意事项/APP 等操作截图垫后——视觉选图先吃高价值图，落盘编号也在前。
    _PRI = ("正面", "背面", "外观", "部件", "附件", "尺寸", "安装要求", "安装方法",
            "控制面板", "电气原理", "产品介绍", "品牌介绍")

    def _prio(it):
        n = it[0]
        return 0 if any(w in n for w in _PRI) else 1

    imgs.sort(key=_prio)
    size_imgs.sort(key=_prio)
    # 数值表所在节点的图就是带字母标注的结构线稿（LES50H「外观及部件介绍」实锤：
    # 节点名不含「尺寸/安装」进不了 size_imgs，合成图注会配到挂板安装图上）——
    # 插到队首（数值表跟线稿同源，字母对得上；稳定排序会把它排到第 5 位取不到）
    _dt_nodes = {t.get("node") for t in dim_tables}
    if _dt_nodes:
        _dt_imgs = [(_n, _u) for _n, _u in imgs
                    if _n in _dt_nodes and (_n, _u) not in size_imgs]
        size_imgs[:0] = _dt_imgs
        size_imgs.sort(key=_prio)
    # 参数防串机（官方一本多型号共用参数页实锤：LES50H/LES60H 同一本手册，
    # 参数页只标 LES50H-AC5 → 60L 机型照抄会写出 50L 错参数，CWC8 教训照守）。
    # 2026-11-23 用户令「LES60H 这种就是两个容量而已」：同系列变体放行——
    # 剥掉数字后的字母骨架一致（LES-H-AC 同）= 同平台双容量 → 剥掉型号行与容量行，
    # 其余通用参数（功率/能效/水压/温度…）保留；骨架不一致 → 整组弃用。
    _pm = dict(rows).get("产品型号") or dict(rows).get("产品系列") or ""

    def _skel(s):
        return re.sub(r"[0-9.\-]", "", norm_model(s) or "")

    if _pm and norm_model(_pm) != nm_eff:
        if _skel(_pm) and _skel(_pm) == _skel(model_eff):
            _n0 = len(rows)
            rows = [(k, v) for k, v in rows
                    if str(k) not in ("产品型号", "产品系列") and "容量" not in str(k)]
            log("说明书参数页标 %s ≠ 命中机 %s：同系列变体（就是容量差），剥型号/容量行放行 %d 条通用参数"
                % (_pm, model_eff, len(rows)))
        else:
            log("说明书参数页标 %s ≠ 命中机 %s（非同系列），参数弃用防串机" % (_pm, model_eff))
            rows = []
    log("说明书全量：参数 %d 条 / 图 %d 张（尺寸线稿 %d）/ 说明要点 %d 条"
        % (len(rows), len(imgs), len(size_imgs), len(manual)))
    # 2026-11-23 用户令「下载要全」：全部图无差别落盘（不再等主图/尺寸图够了就停）
    try:
        _book_dump(model, imgs, size_imgs, log)
    except Exception as _e:
        log("说明书图全量落盘异常：%r" % (_e,))
    return {"rows": rows, "imgs": imgs, "size_imgs": size_imgs,
            "manual": manual, "dim_table": dim_tables, "url": url, "pcode": pcode,
            "brand": brand, "root": str(tree.get("name") or "")}


def _book_washerh5(model, model_eff, url, pcode, nm_eff, hdrs, log):
    """洗衣机/干衣机 washerh5 电子说明书全量抓（2026-11-25 新增）。
    XQB120-BS5VE1 实锤：washShare/ies/<码>/<版本>/web/index.html 是 Vite 壳
    （SUMEBookMap 解析器吃不到，原被「形态不符」跳过）；数据=同目录 prod.json
    物料树：product_introduce（部件/配件/「产品尺寸介绍」=尺寸线稿图+
    table_lie_2hang 结构化宽深高）、quick_start（快速入门）、use_reading（安装
    指导/清洁保养/安全事项…），图全是绝对 URL。返回 dict 形状与 SUMEBookMap
    分支一致；防串机按命中型号 model_eff。"""
    pr = urllib.parse.urlparse(url)
    _base = "%s://%s%s" % (pr.scheme, pr.netloc, pr.path.rsplit("/", 1)[0] + "/")
    try:
        _polite_wait(_base)
        req = urllib.request.Request(_url_esc(_base + "prod.json"), headers=hdrs)
        with urlopen_ssl(req, timeout=20) as r:
            tree = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as ex:
        log("washerh5 prod.json 拉取失败：%s" % str(ex)[:80])
        return {}
    root_pm = str(tree.get("product_model") or "").strip()
    _root_nm = norm_model(root_pm)
    if not (_root_nm and nm_eff in _root_nm):
        log("washerh5 树型号 %s 不含命中机 %s，弃用防串机" % (root_pm or "?", model_eff))
        return {}
    imgs, size_imgs, rows, manual, dim_tables = [], [], [], [], []
    seen_i, seen_m = set(), set()

    def _walk(node, ctx):
        if isinstance(node, dict):
            t = node.get("material_text")
            nctx = ctx
            if isinstance(t, str) and t.strip() \
                    and node.get("material_type") in ("title", "image_text_title", "image") \
                    and re.match(r"^[\u4e00-\u9fa5A-Za-z0-9（）()、·\-]{2,16}$", t.strip()):
                nctx = t.strip()
            mp = node.get("material_path")
            # 首页机器渲染图（product_image/product_background_image）显式抬 ctx：
            # 它们挂在 content 字典下、路径上没有中文标题节点，ctx 会是空串排进
            # prio 1 梯队；XQB120-BS5VE1 实锤这台说明书全是操作示意图，唯一能当
            # 主图的就是这张纯白底整机渲染，必须进「产品介绍」prio 0 梯队让 AI
            # 选图先吃。
            if node.get("material_code") in ("product_image", "product_background_image") \
                    and isinstance(mp, str) and mp:
                nctx = "产品介绍"
            if isinstance(mp, str) and mp not in seen_i \
                    and re.search(r"\.(png|jpe?g|webp)(\?|$)", mp, re.I):
                seen_i.add(mp)
                if any(w in nctx for w in ("尺寸", "安装", "空间")):
                    size_imgs.append((nctx, mp))
                imgs.append((nctx, mp))
            if node.get("material_type") in ("table_lie_2hang", "table_heng_2lie") \
                    and isinstance(t, list):
                # 结构化键值表：尺寸表（table_lie_2hang：name「宽度\nW」）+ 整机规格表
                # （table_heng_2lie：产品型号/额定电压/额定频率/进水水压/额定洗涤容量/
                #   额定脱水容量/洗涤噪音/脱水噪音/能效等级——2026-11-25 用户令
                #   「参数卖点抓下来给AI，你就抓了个尺寸」实锤全漏的是这张）。
                # rows 记中文名（宽度=580，规格卡用），dim_table 记尾字母列头
                # （W/W1/D/D1/H/H1，与 SUMEBookMap「字母（mm）」口径一致）
                labels, vals, rows2 = [], [], []
                for it in t:
                    if not isinstance(it, dict):
                        continue
                    # 产品型号行不进参数（防串机校验在树根 root_pm 已做；
                    # _hard_points 废键黑名单虽然挡得住，别让脏键进 props）
                    if "产品型号" in str(it.get("name") or ""):
                        continue
                    # name「宽度\nW」先按空白拆段再清洗——先去空白会把换行吃掉
                    # 导致中英拆不开（W/W1 列头口径丢，2026-11-25 实测修正）
                    _parts = [p.strip() for p in re.split(r"[\s\n]+", str(it.get("name") or "")) if p.strip()]
                    _iv = it.get("value")
                    v2 = (_iv or {}).get("material_text") if isinstance(_iv, dict) else None
                    if not _parts or v2 in (None, ""):
                        continue
                    _cn = _parts[0]
                    _tm = re.search(r"([A-Za-z0-9]+)$", _parts[-1])
                    _en = _tm.group(1) if len(_parts) > 1 and _tm else _parts[-1]
                    # 规格表 name 常是「额定电压\n额定电压」双行同文（官方源数据如此）——
                    # 尾段与首段相同就不拼，别出「额定电压额定电压」这种键
                    if _en == _cn:
                        _en = ""
                    try:
                        _v = float(str(v2)) if "." in str(v2) else int(str(v2))
                    except Exception:
                        _v = str(v2)
                    labels.append(_en)
                    vals.append(_v)
                    rows2.append((_cn + _en, str(v2)))
                if node.get("material_type") == "table_heng_2lie":
                    # 规格表值多为字符串（220V~ / (0.03~1.0)MPa / 60dB(A计权)），
                    # 不设数字闸直接进 rows——数字闸会把整表 9 条全杀掉
                    rows.extend(rows2)
                    if rows2:
                        log("washerh5 整机规格表 %d 条：%s" % (
                            len(rows2), "；".join("%s=%s" % (k, v) for k, v in rows2)))
                elif vals and all(isinstance(v, (int, float)) for v in vals):
                    # 尺寸表（table_lie_2hang）：全数字才进，另记 dim_table
                    rows.extend(rows2)
                    dim_tables.append({"node": nctx or "产品尺寸", "labels": labels,
                                       "vals": {root_pm or model_eff: vals}})
                    log("washerh5 结构化尺寸表（%s）：%s" % (nctx or "产品尺寸", "；".join(
                        "%s=%s" % (labels[i], vals[i]) for i in range(len(labels)))))
            elif node.get("material_type") == "table" and isinstance(t, dict):
                # 程序/容量表（table）：程序清单 + 容量场景示例都是文案真料——
                # 「最大容量12kg：3件T恤+2件裙子…」「程序：智慧洗、速洗、手搓净…」
                # 转成说明要点进 manual（fetch 里拼「官方说明书要点」喂 AI）
                _heads = [str(x).strip() for x in (t.get("table_head_name") or []) if str(x).strip()]
                _codes = [str(x).strip() for x in (t.get("table_head_code") or []) if str(x).strip()]
                _drows = [r for r in (t.get("table_data") or []) if isinstance(r, dict)]
                if _drows and "program_name" in _codes:
                    _names = []
                    for r in _drows:
                        _nm = str(r.get("program_name") or "").strip()
                        if _nm and _nm not in _names:
                            _names.append(_nm)
                    if _names:
                        _t2 = ("洗涤程序：" + "、".join(_names[:16]))[:120]
                        if _t2 not in seen_m and len(manual) < _BOOK_TEXT_MAX:
                            seen_m.add(_t2)
                            manual.append(_t2)
                elif _drows and _codes and _heads:
                    r0 = _drows[0]
                    _cells = []
                    for _ci, _code in enumerate(_codes):
                        _v3 = r0.get(_code)
                        if _v3 in (None, ""):
                            continue
                        _hn = _heads[_ci] if _ci < len(_heads) else _code
                        _cells.append("%s %s" % (_hn, str(_v3).replace("\n", " ").strip()))
                    if _cells:
                        _t2 = "；".join(_cells)[:120]
                        if _t2 not in seen_m and len(manual) < _BOOK_TEXT_MAX:
                            seen_m.add(_t2)
                            manual.append(_t2)
            elif isinstance(t, str) and t != root_pm \
                    and node.get("material_type") in ("text", "text_note", "text_bold"):
                t2 = re.sub(r"\s+", " ", t).strip()
                # 2026-11-25 XQB120-BS5VE1 手册实锤：按钮操作说明（按此键/此标识亮起）、
                # 法务句（使用前请仔细阅读/外观图仅为示意/保留解释权）对卖货文案零价值，
                # 却能把 30 席占满挤掉程序/容量摘要——黑名单直接跳；纯数值散字
                # （(0.03~1.0)MPa / 12.0kg，规格表 rows 已收全）也跳。
                if any(w in t2 for w in ("按此键", "轻按此键", "此标识亮起", "使用前请仔细阅读",
                                         "外观图仅为示意", "保留说明书解释权", "只适合在中国")):
                    pass
                elif 14 <= len(t2) <= 100 and t2 not in seen_m and len(manual) < _BOOK_TEXT_MAX:
                    seen_m.add(t2)
                    manual.append(t2)
            for v in node.values():
                _walk(v, nctx)
        elif isinstance(node, list):
            for v in node:
                _walk(v, ctx)

    _walk(tree, "")
    _PRI = ("正面", "背面", "外观", "部件", "附件", "尺寸", "安装要求", "安装方法",
            "控制面板", "电气原理", "产品介绍", "品牌介绍")

    def _prio(it):
        n = it[0]
        return 0 if any(w in n for w in _PRI) else 1

    imgs.sort(key=_prio)
    size_imgs.sort(key=_prio)
    brand = {"casarte": "卡萨帝", "leader": "统帅", "haier": "海尔"}.get(
        str(tree.get("brand") or ""), "")
    log("washerh5 全量：参数 %d 条 / 图 %d 张（尺寸线稿 %d）/ 说明要点 %d 条"
        % (len(rows), len(imgs), len(size_imgs), len(manual)))
    try:
        _book_dump(model, imgs, size_imgs, log)
    except Exception as _e:
        log("说明书图全量落盘异常：%r" % (_e,))
    return {"rows": rows, "imgs": imgs, "size_imgs": size_imgs,
            "manual": manual, "dim_table": dim_tables, "url": url, "pcode": pcode,
            "brand": brand, "root": root_pm}


def _hzy_params(model, log):
    """海尔电子说明书站参数。成功返回 [(中文名, 值)...]，没命中/失败返回 []。
    product_model 行只用来防串机（平台码对应型号≠请求型号 → 整包弃用），不进参数。"""
    nm = norm_model(model)
    hdrs = {"User-Agent": _XS_UA, "Content-Type": "application/x-www-form-urlencoded",
            "Referer": "https://hzy.haier.com/cn/vipcode/eleInstruction",
            "X-Requested-With": "XMLHttpRequest"}

    def _post(path, data):
        u = ("https://hzy.haier.com/vipCode/%s?vipCode_domainName=&vipCode_ssotoken="
             "&vipCode_userId=" % path)
        _polite_wait(u)
        req = urllib.request.Request(u, data=urllib.parse.urlencode(data).encode(),
                                     headers=hdrs)
        with urlopen_ssl(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8", "replace"))

    # 1. 型号 → 产品码（productModel 必须等于请求型号，防串机；模糊重试同 _book_fetch）
    try:
        e = _book_find_entry(_post, model, nm, log)
        if not e:
            log("电子说明书没收录该型号（或对不上），跳过")
            return []
        pcode = str(e.get("productCode") or "")
        if not pcode:
            return []
    except Exception as ex:
        log("电子说明书查询失败：%s" % str(ex)[:80])
        return []
    # 2. 平台码 → 说明书 H5 页 → 同目录 prod.json；拉不到 JSON（返回 SPA 兜底页）
    # 时走 SUMEBookMap 接口链（2026-11-22 CWC16-B07BK 实锤：WAS 型说明书数据在
    # /app/api/{行业码}/casarteSUMEBookMap/{产品码}/static/html-casarte/ 下，
    # 树里「技术参数」节点 href 指向 SMO*.html，tr 表格 8 条真参数）。
    url = ""
    try:
        d2 = _post("product/getProDescription", {"code": pcode})
        url = str(d2.get("resultMsg") or "")
        if "http" not in url:
            return []
    except Exception as ex:
        log("电子说明书 H5 页查询失败：%s" % str(ex)[:80])
        return []

    def _sumebook_rows(u):
        """SUMEBookMap 型电子说明书：树找「技术参数」→ SMO*.html → tr 表格行。"""
        try:
            pr = urllib.parse.urlparse(u)
            segs = [s for s in pr.path.split("/") if s]
            ind = ""
            for i, s in enumerate(segs):
                if s == "app" and i + 2 < len(segs) and segs[i + 1] in ("casarte", "haier", "leader"):
                    ind = segs[i + 2]
            pc = (urllib.parse.parse_qs(pr.query).get("productCode") or [""])[0]
            if not ind or not pc:
                return []
            base = "%s://%s/app/api/%s/casarteSUMEBookMap/%s/static/html-casarte/" % (
                pr.scheme, pr.netloc, ind, urllib.parse.quote(pc))
            _polite_wait(base)
            req = urllib.request.Request(base + "casarteSUMEBookMap.json",
                                         headers={"User-Agent": _XS_UA, "Referer": u})
            with urlopen_ssl(req, timeout=20) as r:
                tree = json.loads(r.read().decode("utf-8", "replace"))
            # 防串机：根 name 必须含请求型号（2026-11-23 放宽为包含比对——根标带
            # 颜色/卖点前缀时全等比对误拒，星蕴银拉丝BCD-400WLLTDEDS9U1 实锤）
            _root_nm = norm_model(str(tree.get("name") or ""))
            if not (_root_nm and nm in _root_nm):
                log("SUMEBookMap 型号对不上（根标 %s 不含 %s），弃用" % (tree.get("name"), model))
                return []
            targets = []

            def _walk2(node):
                if str(node.get("name") or "").strip() in ("技术参数", "规格参数", "产品规格"):
                    h = str(node.get("href") or "").strip()
                    if h:
                        targets.append(h)
                for k in ("casarteSUMEBookMap", "PartGroup", "PartNode"):
                    v = node.get(k)
                    if isinstance(v, list):
                        for c in v:
                            _walk2(c)
                    elif isinstance(v, dict):
                        _walk2(v)

            _walk2(tree)
            rows2, seen2 = [], set()
            for h in targets[:3]:
                try:
                    _polite_wait(h if h.startswith("http") else base)
                    req2 = urllib.request.Request(
                        base + h.lstrip("./") if not h.startswith("http") else h,
                        headers={"User-Agent": _XS_UA, "Referer": u})
                    with urlopen_ssl(req2, timeout=20) as r2:
                        html2 = r2.read().decode("utf-8", "replace")
                except Exception:
                    continue
                for tr in re.findall(r"<tr[\s\S]*?</tr>", html2, re.I):
                    cells = [re.sub(r"<[^>]+>", "", c).strip()
                             for c in re.findall(r"<t[dh][^>]*>([\s\S]*?)</t[dh]>", tr, re.I)]
                    cells = [c for c in cells if c]
                    if len(cells) >= 2 and cells[0] not in seen2:
                        seen2.add(cells[0])
                        rows2.append((cells[0], cells[1]))
            if rows2 and log:
                log("SUMEBookMap 技术参数页命中 %d 条" % len(rows2))
            return rows2
        except Exception as ex:
            log("SUMEBookMap 链失败：%s" % str(ex)[:80])
            return []

    try:
        purl = url.split("?")[0].rsplit("/", 1)[0] + "/prod.json"
        _polite_wait(purl)
        req = urllib.request.Request(purl, headers={"User-Agent": _XS_UA,
                                                    "Referer": url})
        with urlopen_ssl(req, timeout=20) as r:
            raw = r.read().decode("utf-8", "replace")
        if raw.lstrip().startswith(("{", "[")):
            prod = json.loads(raw)
        else:
            prod = None
            if log:
                log("prod.json 是 SPA 兜底页，走 SUMEBookMap 接口链")
    except Exception as ex:
        prod = None
        log("prod.json 拉取失败：%s" % str(ex)[:80])
    if prod is None:
        _srows = _sumebook_rows(url)
        if not _srows:
            return []
        rows = list(_srows)
        pm = ""     # 根 name 已在 _sumebook_rows 里防串机
        out = []
        _CODE2CN = dict(_HZY_TABLE_CODES) if _HZY_TABLE_CODES else {}
        for k, v in rows:
            out.append((k, v))
        return out
    # 3. 递归找「技术参数介绍」表格节点
    rows = []

    def _collect(t):
        for r in (t.get("material_text") or []):
            if not isinstance(r, dict):
                continue
            code = str(r.get("code") or "")
            val = r.get("value")
            txt = ""
            if isinstance(val, dict):
                txt = str(val.get("material_text") or "")
                if not txt:
                    for c in (val.get("content") or [] if isinstance(val.get("content"), list) else []):
                        if isinstance(c, dict) and c.get("material_text"):
                            txt = str(c["material_text"])
                            break
            elif val is not None:
                txt = str(val)
            txt = txt.strip()
            if code and txt:
                rows.append((code, txt))

    def _walk(node):
        if isinstance(node, dict):
            if str(node.get("material_type") or "").startswith("table") \
                    and node.get("material_lable") == "技术参数介绍":
                _collect(node)
            for v in node.values():
                _walk(v)
        elif isinstance(node, list):
            for v in node:
                _walk(v)

    _walk(prod)
    # 防串机：product_model 行必须等于请求型号
    pm = dict(rows).get("product_model") or ""
    if pm and norm_model(pm) != nm:
        log("电子说明书型号对不上（prod.json 标 %s ≠ %s），弃用" % (pm[:30], model))
        return []
    out = []
    for code, txt in rows:
        if code == "product_model":
            continue
        cn = _HZY_TABLE_CODES.get(code)
        if cn and txt:
            out.append((cn, txt))
    if out:
        log("电子说明书命中参数 %d 条（平台码 %s）" % (len(out), pcode))
    return out


def _xs_api_via_browser(pid, log):
    """Playwright 拉欣盛商品接口 JSON（2026-11-21 实锤：阿里云盾只认真浏览器 TLS，
    纯 urllib/curl/CF 中继全 404；页面里框架带 XSRF 请求才 200）。没装 playwright
    /chromium 或超时返回 None（静默降级，不挡主链）。"""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        log("playwright 未安装，欣盛详情参数跳过")
        return None
    data = None
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True, args=["--no-proxy-server"])
            pg = b.new_context(user_agent=_XS_UA).new_page()
            got = {}

            def _on_resp(r):
                if "Products/index" in r.url:
                    try:
                        got["d"] = json.loads(r.text())
                    except Exception:
                        pass

            pg.on("response", _on_resp)
            pg.goto("https://ys.longyangdq.cn/detail?goods_id=%s" % pid,
                    wait_until="domcontentloaded", timeout=45000)
            pg.wait_for_timeout(5000)
            b.close()
        data = ((got.get("d") or {}).get("data") or {})
    except Exception as e:
        log("欣盛接口浏览器拉取失败：%s" % str(e)[:80])
        return None
    return data or None


def _prop_lines_vision(txt, out):
    """从 4.6V-Flash 回答里抠「参数名:值」行，去重追加进 out（ [(k,v)] ）。"""
    for line in (txt or "").splitlines():
        line = re.sub(r"^[\s*`\-•\d.、)]+", "", line.strip())
        m = re.match(r"^([\u4e00-\u9fa5A-Za-z0-9（）()／/]{2,16})[：:]\s*(\S{1,40})$", line)
        if not m:
            continue
        k, v = m.group(1).strip(), m.group(2).strip("；;，,。 ")
        if not v or len(v) > 30:
            continue
        if any(w in v.lower() for w in ("http", "www.", ".com", ".cn")):
            continue
        if (k, v) not in out:
            out.append((k, v))


def _xs_img_params(model, xs, log):
    """欣盛详情长图读参（2026-11-27 用户令复活：「欣盛看图读参数的也给他一个，
    这一下就有很多参数」）。视觉模型 = 硅基 Qwen3.5-4B（pei_core._vision_call
    现役通道；GLM-4.6V-Flash 免费档带图 429 实锤后用户拍板「不要了」，已拆）。
    图源：kitset 详情图目录（欣盛 → 官网）两级，前 8 张。
    两级提取：拼图一次调用 → 读空逐张前 3 张。返回 [(k, v)]（可能空，不拦出图）。"""
    try:
        import kitset as _ks
        import pei_core
        from PIL import Image, ImageDraw, ImageFont

        def _vis(du, prompt, _lg=None):
            return pei_core._vision_call(_ks._vision_key(), du, prompt, log=log)

        nm = _ks.norm_model(model)
        cands = []
        for sub in ("欣盛", "官网"):
            dd = os.path.join(_ks.kit_root(), nm, sub)
            if os.path.isdir(dd):
                for f in sorted(os.listdir(dd)):
                    # 主图/尺寸图/手选图是选图面板落盘的成品（用户拍的照片），
                    # 不是详情参数长图——喂给视觉只会读出一堆尺寸数字
                    if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) \
                            and not f.startswith("_") \
                            and not any(w in f for w in ("主图", "尺寸图", "手选", "product", "sizeimg")):
                        cands.append(os.path.join(dd, f))
            if cands:
                break
        if not cands:
            log("欣盛图读参：详情图目录是空的，跳过")
            return []
        cands = cands[:8]
        log("欣盛图读参（Qwen3.5 看图）：%d 张详情图参与" % len(cands))
        props, seen = [], set()
        # —— 第 1 级：拼一版，1 次调用直接提取 ——
        if len(cands) >= 3:
            try:
                tiles = []
                for p in cands:
                    t = Image.open(p).convert("RGB")
                    t.thumbnail((640, 640), Image.LANCZOS)
                    tiles.append(t)
                COLS = 4
                ROWS = max(1, (len(tiles) + COLS - 1) // COLS)
                cw = max(t.width for t in tiles) + 8
                ch = max(t.height for t in tiles) + 30
                board = Image.new("RGB", (cw * COLS, ch * ROWS), "white")
                dr = ImageDraw.Draw(board)
                try:
                    fnt = ImageFont.truetype(_ui_yahei(26, bold=True))   # 2026-12-04 铁律：拼图标签也用微软雅黑
                except Exception:
                    fnt = ImageFont.load_default()
                for i, t in enumerate(tiles):
                    r, c = divmod(i, COLS)
                    x, y = c * cw, r * ch
                    board.paste(t, (x + (cw - t.width) // 2, y + 28 + (ch - 28 - t.height) // 2))
                    dr.rectangle([x, y, x + 46, y + 27], fill=(200, 0, 0))
                    dr.text((x + 12, y + 1), str(i + 1), fill="white", font=fnt)
                buf = io.BytesIO()
                board.save(buf, "JPEG", quality=88)
                du = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                txt = _vis(du,
                    "这张大图里有 %d 个红色数字编号的格子，每格是一张家电产品详情图。"
                    "凡印有「产品参数/规格」的格子（参数表格、规格表、成段的参数名+数值文字），"
                    "把其中的参数逐条列出，每行格式严格为「参数名:值」（如「额定容积:100L」）。"
                    "多个格子的参数合并连续输出；只输出图中明确印出的参数，不要编造；"
                    "纯产品照片、卖点海报、场景图里的宣传语和大数字不要输出。"
                    "整张图里没有任何参数就只输出两个字：无" % len(tiles), log)
                if txt and txt.strip()[:1] != "无":
                    _prop_lines_vision(txt, props)
                log("欣盛图读参：拼图直接读出 %d 条" % len(props))
            except Exception as e:
                log("欣盛图读参：拼图提取失败（%s），退回逐张读" % str(e)[:60])
        # —— 第 2 级：拼图没读出 → 逐张前 3 张高清兜底 ——
        if not props:
            for i in range(min(3, len(cands))):
                try:
                    im = Image.open(cands[i]).convert("RGB")
                    im.thumbnail((1100, 1100), Image.LANCZOS)
                    buf = io.BytesIO()
                    im.save(buf, "JPEG", quality=90)
                    du = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                    txt = _vis(du,
                        "这是家电产品详情图。把图中印出的「产品参数/规格」逐条列出，"
                        "每行格式严格为「参数名:值」，例如「额定容积:100L」。"
                        "只输出图中明确印出的参数表格/规格文字，不要编造；"
                        "宣传卖点、省多少钱、节能百分比这类营销数字不要输出。"
                        "图中没有参数信息就只输出两个字：无", log)
                    if not txt or txt.strip()[:1] == "无":
                        continue
                    _prop_lines_vision(txt, props)
                    if props:
                        break
                except Exception as e:
                    log("欣盛图读参：第 %d 张失败（%s）" % (i + 1, str(e)[:60]))
        log("欣盛图读参：合计 %d 条" % len(props))
        return props
    except Exception as e:
        log("欣盛图读参失败（不影响主链）：%s" % str(e)[:80])
        return []


def _ocr_pick(pages, mdir, model, log):
    """边扫边判找尺寸页（命中即停）。返回 ((页码,文本,分), (规格页码,文本), 全部文本) 或 None"""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception:
        log("OCR 挑页跳过：没装 rapidocr_onnxruntime")
        return None
    cache = os.path.join(mdir or "", "ocr_pages.json")
    texts = {}
    if mdir and os.path.isfile(cache) and os.path.getmtime(cache) > time.time() - 30 * 86400:
        try:
            with io.open(cache, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("model") == model:
                texts = {int(k): str(v) for k, v in (d.get("pages") or {}).items()}
        except Exception:
            texts = {}
    _st = {"ocr": None, "n": 0}

    def _tp(n, fp):
        if n in texts:
            return texts[n]
        if _st["ocr"] is None:
            try:
                _st["ocr"] = RapidOCR()
            except Exception as e:
                log("OCR 初始化失败：%s" % e)
                return ""
        try:
            res, _ = _st["ocr"](fp)
            t = " ".join(x[1] for x in (res or []))
        except Exception as e:
            log("OCR 第%d页失败：%s" % (n, str(e)[:50]))
            t = ""
        texts[n] = t
        _st["n"] += 1
        return t

    maxn = max(n for n, _ in pages)
    # 尺寸页几乎都在书末（合格证/技术数据之前）→ 末 10 页倒着扫，其余按顺序补
    ordered = [x for x in pages if x[0] >= maxn - 9][::-1] + [x for x in pages if x[0] < maxn - 9]
    size_hit = spec_hit = None
    t0 = time.time()
    for n, fp in ordered:
        t = _tp(n, fp)
        if not t:
            continue
        sc, _h = _ocr_score(t)
        mmnums = re.findall(r"(\d{3,4})\s*(?:mm|毫米)", t)
        is_size = any(k in t for k in ("产品尺寸", "外形尺寸", "整机尺寸", "安装尺寸"))
        if not size_hit and is_size and sc >= 60 and len(mmnums) >= 2:
            size_hit = (n, t, sc)
        if not spec_hit and ("技术数据" in t or "规格表" in t or ("型号" in t and "额定" in t)):
            spec_hit = (n, t)
        if size_hit and spec_hit:
            break
    if mdir and _st["n"] and texts:
        try:
            with io.open(cache, "w", encoding="utf-8") as f:
                json.dump({"model": model, "pages": {str(k): v for k, v in texts.items()},
                           "ts": time.time()}, f, ensure_ascii=False)
        except Exception:
            pass
    log("OCR 挑页：扫 %d 页 / 尺寸页 %s / 规格页 %s（%.0fs）"
        % (_st["n"], size_hit[0] if size_hit else 0, spec_hit[0] if spec_hit else 0, time.time() - t0))
    return size_hit, spec_hit, texts


def _ocr_spec_regex(t):
    """规格页 OCR 原文 → 确定性参数（正则打底，不依赖模型，每次结果一致）"""
    flat = re.sub(r"\s+", "", t or "")
    out = []
    m = re.search(r"([1-3])\s*级", flat)
    if m:
        out.append(("能效等级", m.group(1) + "级"))
    m = re.search(r"(\d{3})V[～~/\-\s]*?(\d{2})Hz", flat)
    if m:
        out.append(("额定电压", "%sV/%sHz" % (m.group(1), m.group(2))))
    _up = re.findall(r"上筒(\d+(?:\.\d+)?)kg", flat)
    _dn = re.findall(r"下筒(\d+(?:\.\d+)?)kg", flat)
    if _up or _dn:
        _p = (["上筒%s kg" % _up[0]] if _up else []) + (["下筒%s kg" % _dn[0]] if _dn else [])
        out.append(("洗涤容量", "+".join(_p)))
    m = re.search(r"(\d\.\d{1,2})[-~](\d\.\d{1,2})", flat)
    if m:
        out.append(("进水水压", "%s-%s MPa" % (m.group(1), m.group(2))))
    _db = sorted(int(x) for x in re.findall(r"(\d{2})\s*dB", flat, re.I))
    if len(_db) >= 2:
        out.append(("洗涤噪音", "%ddB" % _db[0]))
        out.append(("脱水噪音", "%ddB" % _db[-1]))
    m = re.search(r"(\d{3,4})\s*(?:rpm|转)", flat, re.I)
    if m:
        out.append(("转速", m.group(1) + " rpm"))
    return out


def _ocr_spec_rows(spec_t, log):
    """说明书「技术数据」页 OCR 原文 → 参数行。
    用文本模型抽取（不花视觉钱），并且**每条值的数字/字母必须能在原文里找到**——
    找不到就丢掉，防止 AI 把参数表读成编造。返回 [(参数名, 值)]"""
    if not spec_t or len(spec_t) < 40:
        return []
    rows = _ocr_spec_regex(spec_t)   # 确定性打底：能效/电压/容量/水压/噪音/转速
    try:
        out = _chat(
            "下面是一份家电说明书「技术数据」页的 OCR 原文（表格按行扫出来，顺序可能错乱、"
            "列头和数据会交叉）。请只把原文里真实存在的产品规格抄出来，格式严格为「参数名=参数值」，"
            "一行一条。优先抄这些项：产品类型 / 型号 / 能效等级 / 额定电压 / 额定频率 / 额定功率 / "
            "洗涤容量 / 脱水容量 / 容量 / 转速 / 噪音 / 净重 / 毛重 / 产品尺寸 / 进水水压 / 加热功率 / 保修。"
            "绝对不许推断、不许补齐、不许把两个数拼成一个；原文没有的项一条都不要写。不要输出任何解释。\n\n"
            "【OCR 原文】\n" + spec_t[:2500])
    except Exception as e:
        log("说明书规格 OCR 抽参数失败：%s" % str(e)[:60])
        return rows
    flat = re.sub(r"\s+", "", spec_t)
    for ln in str(out or "").splitlines():
        mm = re.match(r"\s*([\u4e00-\u9fa5A-Za-z（）()·／/]{2,14})\s*[=:：]\s*(.{1,40}?)\s*$", ln)
        if not mm:
            continue
        k, v = mm.group(1).strip(), mm.group(2).strip()
        if not v or len(v) > 40:
            continue
        if not any(w in k for w in ("产品类型", "型号", "能效", "电压", "频率", "功率", "容量", "容积",
                                    "转速", "噪音", "噪声", "净重", "毛重", "重量", "尺寸", "水压",
                                    "保修", "耗电", "洗净", "脱水", "加热")):
            continue
        # 型号行一律不收：一本说明书覆盖多个型号（C8U12G3 这本表里第一个是 C8 U12W3），
        # 抽出来必串型号；标题/尺寸图本来就用请求型号全码，不缺这一项
        if "型号" in k:
            log("跳过说明书里的型号行（%s）——防串型号" % v)
            continue
        # 抗编造硬门：值里的数字/英文字母必须真在 OCR 原文里出现过
        _tok = re.findall(r"[A-Za-z0-9]+", v)
        if _tok and not all(t.lower() in flat.lower() for t in _tok):
            log("丢弃说明书里查不到的参数：%s=%s" % (k, v))
            continue
        if all(k != r[0] for r in rows) and all(v.strip() != r[1].strip() for r in rows):
            rows.append((k, v))
    # 表头和数据列错位是 OCR 常态：洗涤噪音 < 脱水噪音（物理常识），读反了就换回来
    _wn = _dn = None
    for i, (k, v) in enumerate(rows):
        mm = re.search(r"(\d{1,2})", v)
        if not mm:
            continue
        if "洗涤噪音" in k:
            _wn = (i, int(mm.group(1)))
        elif "脱水噪音" in k:
            _dn = (i, int(mm.group(1)))
    if _wn and _dn and _wn[1] > _dn[1]:
        i1, v1 = rows[_wn[0]]
        i2, v2 = rows[_dn[0]]
        rows[_wn[0]] = (i1, v2)
        rows[_dn[0]] = (i2, v1)
        log("噪音串位已纠正：洗涤%s / 脱水%s" % (v2, v1))
    # 键名规范：容量（kg) 这类带单位的列头统一成 洗涤容量
    rows = [("洗涤容量" if ("容量" in k and ("kg" in k.lower() or "公斤" in k)) else k, v)
            for k, v in rows]
    # 垃圾行剔除：「产品尺寸=见"产品尺寸"」这种交叉引用、以及重复的容量单筒行
    rows = [r for r in rows if not re.match(r"^见", str(r[1]).strip())]
    if any("+" in str(v) for k, v in rows if "容量" in k):
        rows = [r for r in rows if "容量" not in r[0] or "+" in str(r[1])]
    # 键名去掉括号单位后去重（进水水压 / 进水水压(MPa) 只留一条）
    _seen, _out2 = set(), []
    for k, v in rows:
        _nk = re.sub(r"[（(].*?[)）]", "", str(k)).strip()
        if _nk in _seen:
            continue
        _seen.add(_nk)
        _out2.append((_nk, v))
    return _out2


def _ocr_rows(size_t, spec_t):
    """从 OCR 文本里取品类（说明书权威）和保修期"""
    rows = []
    blob = (spec_t or "") + " " + (size_t or "")
    for c in _OCR_CATS:
        if c in blob:
            rows.append(("产品类型", c))
            break
    m = re.search(r"(?:保修|包修)[^。；\n]{0,24}?(\d{1,2})\s*年", blob)
    if m:
        rows.append(("保修期", m.group(1) + "年"))
    return rows


def _ocr_score(t):
    s, hits = 0, []
    for cat in _OCR_W.values():
        for w, wt in cat:
            if w in t:
                s += wt
                hits.append(w)
    for w, wt in _OCR_NEG:
        if w in t:
            s += wt
            hits.append("[排]" + w)
    return s, hits


def _ocr_dims(t, model):
    """从尺寸页 OCR 文本里读尺寸数字：优先 宽/高/深 标签，其次 W/H/D 字母；读不准不编"""
    vals, labels = {}, []
    for lab, pat in (("W", r"[宽W]\s*[:：]?\s*(\d{3,4})"), ("H", r"[高H]\s*[:：]?\s*(\d{3,4})"),
                     ("D", r"[深D]\s*[:：]?\s*(\d{3,4})")):
        m = re.search(pat, t)
        if m:
            vals[lab] = int(m.group(1))
            labels.append(lab)
    if len(vals) >= 2:
        return [{"node": "说明书PDF 尺寸页", "labels": labels, "vals": {model: [vals[k] for k in labels]}}]
    return []


def _book_scanned_vision(imgs, mdir, model, log):
    """扫描版说明书视觉挑页 + 读参数（2026-11-23 用户令「视觉挑页做好，还是老样子，
    拼成一张大的让视觉去找」「写文案的数据全部用说明书的数据，连保修时间都可以获取」）。

    做法：全部页拼成一张带页码的大图 → 一次问出「产品尺寸示意图页」和「产品规格表页」
    （严格 A:/B: 两行格式）→ 尺寸页必须读出 ≥2 个毫米数才算（毫米数字硬门，防误认）→
    规格页逐行读「参数名=值」，只收真规格项（安装距离之类丢掉）。结果缓存
    kitset/<型号>/说明书/book_vision.json，同一本只问一次（30 天）。
    返回 (size_imgs, dim_table, rows)。全部失败返回空，不影响出图。"""
    pages = []
    for name, fp in (imgs or []):
        m = re.search(r"第(\d+)页", str(name))
        if not m or not os.path.isfile(fp):
            continue
        pages.append((int(m.group(1)), fp))
    if len(pages) < 3:
        return [], [], []
    cache = os.path.join(mdir or "", "book_vision.json")
    if mdir and os.path.isfile(cache) and os.path.getmtime(cache) > time.time() - 30 * 86400:
        try:
            with io.open(cache, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("model") == model:
                return d.get("size_imgs") or [], d.get("dim_table") or [], d.get("rows") or []
        except Exception:
            pass
    size_imgs, dims, rows = [], [], []
    page_fp = dict(pages)

    # ⓿ OCR 优先（2026-11-23 用户方案实测：C8U12G3 32 页里 p30 得 80 分唯一过阈值，
    #    零误判，还顺带读出品类「滚筒洗衣机」；比视觉挑页快且准）→ 命中即返回，视觉兜底
    try:
        _picked = _ocr_pick(pages, mdir, model, log)
    except Exception as _e:
        _picked = None
        log("OCR 挑页异常：%s" % str(_e)[:80])
    if _picked:
        _sh, _ph, _tx = _picked
        if _sh and page_fp.get(_sh[0]):
            size_imgs.append(("说明书PDF 尺寸图 第%d页" % _sh[0], page_fp[_sh[0]]))
            dims = _ocr_dims(_sh[1], model)
            log("OCR 挑页：尺寸页 = 第 %d 页（%d 分）" % (_sh[0], _sh[2]))
        for _r in _ocr_rows(_sh[1] if _sh else "", _ph[1] if _ph else ""):
            if all(_r[0] != x[0] for x in rows):
                rows.append(_r)
        # 规格页 OCR 原文再抽一轮真参数（品类有了、容量/能效/电压/噪音全靠它）
        if _ph:
            for _r in _ocr_spec_rows(_ph[1], log):
                if all(_r[0] != x[0] for x in rows):
                    rows.append(_r)
        if rows:
            log("OCR 读参数：%s" % "，".join("%s=%s" % r for r in rows))
        if size_imgs:
            if mdir:
                try:
                    with io.open(cache, "w", encoding="utf-8") as f:
                        json.dump({"model": model, "size_imgs": size_imgs, "dim_table": dims,
                                   "rows": rows, "src": "ocr", "ts": time.time()},
                                  f, ensure_ascii=False)
                except Exception:
                    pass
            log("扫描版 OCR 挑页完成：尺寸页 %d / 参数 %d 条" % (len(size_imgs), len(rows)))
            return size_imgs, dims, rows

    # 2026-11-27 用户令「视觉链全部删除」：拼图找页/读表视觉支已撤——
    # OCR 挑页（_ocr_pick）命中的上面早退已返回；没命中的直接空手而归
    # （尺寸走官网/ZOL 层，参数走官网/欣盛 API/ZOL 层），不挡出货。
    if mdir:
        try:
            with io.open(cache, "w", encoding="utf-8") as f:
                json.dump({"model": model, "size_imgs": [], "dim_table": [],
                           "rows": [], "src": "novision", "ts": time.time()}, f, ensure_ascii=False)
        except Exception:
            pass
    log("视觉挑页已下马（2026-11-27），OCR 没命中，说明书参数/尺寸走其他层")
    return [], [], []

# ---------------------------------------------------------------- GLM 文案
def _chat(prompt):
    k = _api_key()
    if not k:
        raise RuntimeError("没拿到 GLM key（云端没配 / 没登录 / 本机无 glm_key.txt）")
    body = json.dumps({"model": GLM_MODEL, "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.7, "thinking": THINK_OFF}).encode("utf-8")
    req = urllib.request.Request(API_URL, data=body, headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + k})
    with urlopen_ssl(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"]


def _chat_web(prompt, timeout=150):
    """GLM 联网对话（2026-11-27 用户令「没有参数和卖点的就把型号给AI让他去找」）：
    带 web_search 工具真上网搜。**模型保持 glm-4.5-flash**——2026-11-27 下午对照
    实验实锤：4.6V-Flash 免费档一挂 web_search 就 429（纯文本却正常），
    4.5-flash 挂搜索一直正常。免费档限频 → 35s 退避重试，最多 4 次。"""
    k = _api_key()
    if not k:
        raise RuntimeError("没拿到 GLM key（云端没配 / 没登录 / 本机无 glm_key.txt）")
    body = json.dumps({"model": GLM_MODEL, "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.3, "thinking": THINK_OFF,
                       "tools": [{"type": "web_search",
                                  "web_search": {"enable": True, "search_count": 8}}]}).encode("utf-8")
    req = urllib.request.Request(API_URL, data=body, headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + k})
    for _i in range(4):
        try:
            with urlopen_ssl(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"]
        except Exception as e:
            if "429" in str(e) and _i < 3:
                time.sleep(35)
                continue
            raise


Z1_MODEL = "Qwen/Qwen3-8B"   # 2026-11-27 用户拍板换模型：A/B 实锤 Qwen3-8B 卖点 4/5 全真 vs Z1-9B 0/5 全空话（_ab_result.json）


def _z1_chat(prompt, timeout=240):
    """硅基流动 Qwen/Qwen3-8B（2026-11-27 用户拍板换模型：A/B 实锤 Qwen3-8B 卖点
    4/5 全真 vs GLM-Z1-9B 0/5 全空话；科科份/东星斑份同走此函数）。不联网——参数
    卖点必须由调用方喂真实资料，裸发型号它必编。key 走 aikeys.sf_key（env →
    本机 sf_key.txt → 云端 /aikey 下发）。返回正文文本或抛异常。"""
    import aikeys as _ak
    k = (_ak.sf_key() or "").strip()
    if not k:
        raise RuntimeError("没拿到硅基流动 key（env/本机 sf_key.txt/云端都没配）")
    body = json.dumps({"model": Z1_MODEL,
                       "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.6, "max_tokens": 4096}).encode("utf-8")
    req = urllib.request.Request("https://api.siliconflow.cn/v1/chat/completions",
                                 data=body, headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + k})
    with urlopen_ssl(req, timeout=timeout) as r:
        d = json.loads(r.read().decode("utf-8"))
    msg = ((d.get("choices") or [{}])[0].get("message") or {})
    txt = str(msg.get("content") or "")
    # 保险剥思维链（个别版本 <think> 会混进 content；正常版本正文本来就干净）
    txt = re.sub(r"<think>[\s\S]*?</think>", "", txt).strip()
    # Z1-9B JSON 瑕疵自愈（2026-11-27 实锤：偶发把 "k": 写成 "k:"——键名引号吞冒号，
    # json.loads 直接炸）。修法：引号内以冒号结尾的短键名（"k:"/"v:"）补回闭引号。
    txt = re.sub(r'"([A-Za-z_]\w{0,8}):"', r'"\1":', txt)
    return txt


# 万金油套话闸（2026-12-10 用户令「文案写的一点都不是卖点的」，与 PROMPT 禁令同源双保险）：
# AI 屡教不改（Qwen3-8B 实测仍写「满足全家食材存储需求」）——质量闸直接剔，不靠 prompt 自觉。
_CLICHE_RE = re.compile(
    r"满足.{0,8}需求|效率出众|显著提升|优化布局|稳定运行|节能高效|环保高效|"
    r"表现出众|品质生活|智能生活|生活新选择|尽显|彰显|臻|赋能")


PROMPT = """你是闲鱼家电卖家文案写手。产品：{pname}（型号 {model}）。【铁律】
1) 只能使用【真实数据】里出现的参数、功能和数字，绝对禁止编造数据里没有的参数、功能或数字。{no_params}
2) titles：闲鱼标题三条（三选一）。分段式、段与段之间一个空格；不带价格、不带emoji、不带#话题；每条≤30字；三条开头语序必须各不同；
   品类/能源词必须照【真实数据】参数写（有「加热方式：加热管/储水式/横式」就是电热水器，绝不许写「燃气」；燃气热水器参数必有「燃气类/气源」字样）——
   门体/结构词（三门/对开门/双门/十字对开/四门/单门等）必须照【真实数据】参数写（类别/门体/结构行有「对开门」就写对开门），参数里没有门体信息就一个门体词都不许出现（2026-12-10 实锤：BCD-473 对开门被参考版式带偏写成「三门」）；
   每条都必须有：型号全码 + 成色词（正品写「全新机」，样机写「展示样机」）+ 服务词（全国联保/原厂正品联保）。参考版式（版式参考用，品牌/容量/品类/门体词照【真实数据】换，示例里的词不许照抄）：
   {brand} 冰箱 {model} 全新机 全国联保
   全新机 {brand} 冰箱 {model} 原厂正品联保
   {brand}冰箱 {model} 全新机 家用 全国联保
   {kk_titles}
3) points：正好5-8条卖点（聚光用）。【真实数据】是你唯一的事实来源：每条必须锚定至少一个真实参数（数字或参数名/参数值），数字一个都不许编、参数表里没有的维度一个字都不许写，每条≤36字。
   写法（2026-12-10 用户令「文案写的一点都不是卖点的」——推翻 2026-11-20 纯参数复述令）：每条必须是**真卖点**，不是参数表复读——先给利益/亮点（这台机器凭什么值得买，一句话点到即止），真实参数（参数名+参数值）嵌进句子作佐证。示例句式（数字为示例，实际照【真实数据】写）：「冷藏276L+冷冻175L，一家人的食材分开放不串味」「38分贝轻音，夜里运转不打扰睡眠」「风冷无霜，全年不用手动除霜」。
   硬性禁令：①「参数名，数值，四字泛评」复读体一条不许有（「冷冻室容积，197L，分区存储更合理」这种句式直接毙）；②万金油套话禁用——「满足…需求」「效率出众」「显著提升」「优化布局」「稳定运行」「节能高效」「环保高效」「表现出众」这类空话一个不许出现；③数字仍一个不许编；场景/利益只能一句话点到即止，不许堆心理描写和使用画面；④把尺寸/外形/净重当卖点、极限词、括号标注参数名照旧禁止。
   服务/物流/保障类一句不许写（2026-11-27 用户令）：发货地、原厂发货、全国联保、正品保障、售后、
   送货安装——这些是标题服务词的事，不是卖点；卖点只写机器本身的参数和功能。
   差异化硬要求（2026-11-14 用户令「卖点全是大同小异的要AI干嘛」）：先从【真实数据】里找出这台机器跟同品类其他型号**最不一样**的
   2-3 个参数（容量档位、功率、能效等级、核心技术、特色功能、适用场景数字），把它们写成前 2-3 条；
   所有同品类机型都一样的基础参数（如普通保温、常规安全防护）最多写 1 条；五条卖点放在一起必须能看出「这是这一台，不是随便哪台」。
   维度按下面【品类档案】的顺序挑，参数表里没有的维度一个字都不许写。
4) 输出纯 JSON（不要 markdown 代码块）：
{{"titles":["","",""],"points":["","","","",""]}}

【品类档案】
{cat_block}

【真实数据】
{facts}"""


def _kk(kind):
    """kind 归一：l=聚光全新机 / s=样机 / x=第三种文案（2026-11-17 文案三列）。"""
    return 's' if kind == 's' else ('x' if kind == 'x' else 'l')


# 第三种文案（2026-11-17 用户令「文案三也是第三种文案」）：家庭贴心风，
# 跟聚光款（参数直给）错开——追加到 PROMPT 尾部，铁律照旧。
STYLE3_X = """

【本单特殊要求——第三种文案（行家卖点体）】
这一单是同一台机器的第三套文案，写法必须跟聚光款拉开距离（2026-12-10 用户令「文案写的一点都不是卖点的」同步升级）：
- 写法：像懂行卖家给买家挑机器列的卖点清单——每条先给一个利益/亮点角度（容量分储/静音/省电/保鲜锁鲜/风冷无霜等轮着来），真实参数（参数名+参数值）嵌进句子作佐证；挑的角度跟聚光款错开（聚光款先写主参数，这单先写差异化参数），措辞和语序完全不同；
- 禁止：「参数名，数值，四字泛评」复读体；「满足…需求」「效率出众」「显著提升」「优化布局」这类万金油套话；生活场景只能一句话点到即止，「周末采购一周食材」堆画面式写法、「我觉得/真省心/我家实测」第一人称感受、「看到就回/随时在线」回复时效承诺一律不写；数字照旧一个不许编；
- 标题三条仍守铁律（型号全码+成色词+服务词，门体词照【真实数据】参数、没有就不写），但语序换一种排法，别跟常规版式一样。
"""


def _facts_text(data, model):
    lines = ["型号: " + model]
    # 品类喂给 AI（2026-11-17：不喂就出「家用热水器/电器」这种瞎猜品类标题）
    _cat = str(data.get('cat') or '').strip()
    if _cat and _cat not in ('电器', '家电'):
        lines.insert(1, "品类: " + _cat)
    if data.get('pname'):
        lines.append("产品名: " + data['pname'])
    if data.get('price'):
        lines.append("价格: " + str(data['price']))
    for g, kv in (data.get('groups') or []):
        # 2026-11-10 防御：groups 里混进非两层结构（扁平键值对/字符串）就跳过这组，
        # 绝不让文案整单炸（参数库捷径形状实锤过 not enough values to unpack）
        if not isinstance(kv, (list, tuple)):
            continue
        # 2026-11-27 ZQD 实锤：「发货地/销售平台/APP:手册」垃圾行不喂 AI
        # （AI 看见发货地就写出「山东原厂发货」伪卖点）。同 kitset._param_row_ok 闸。
        try:
            import kitset as _ksf
            _pairs_all = [x for x in kv if isinstance(x, (list, tuple)) and len(x) == 2]
            _pairs = [x for x in _pairs_all if _ksf._param_row_ok(x[0], x[1])]
            # 2026-12-03 CS34B2U1 实锤：出闸只管新并入，v3.0.110 之前存量脏池的
            # 微波炉键照样从这里直喂 AI——facts 入口再滤一道品类矛盾键。
            _pairs = [x for x in _pairs
                      if not _ksf._cat_key_banned(model, str(x[0]), None)]
        except Exception:
            _pairs = [x for x in kv if isinstance(x, (list, tuple)) and len(x) == 2]
        if not _pairs:
            continue
        lines.append("[%s] %s" % (g, "；".join("%s:%s" % (a, b) for a, b in _pairs)))
    if data.get('sellpoints'):
        lines.append("官网卖点: " + "、".join(data['sellpoints']))
    # 说明书要点（2026-11-23 新链）：官方使用说明转述给 AI 当真料——数字全真，
    # 进 facts 后数字闸放行；尺寸类行有 _is_size_line 一票否决兜底。
    _ml = [str(m).strip() for m in (data.get('manual') or []) if str(m).strip()]
    if _ml:
        lines.append("官方说明书要点(真实资料可转述): " + "；".join(_ml[:16]))
    # 2026-12-02 用户令「科科都读取到尺寸了怎么东星斑读取不到」：外形尺寸喂进
    # 真实数据（蓝底链说明书线稿 OCR 的真三围，glm_copy 侧从 set.json cfg 并入
    # data['dims']），参数干货体照实可写；AI 编的三围照样一票否决（见 _verify）。
    if data.get('dims'):
        try:
            _d3 = [int(round(float(x))) for x in list(data['dims'])[:3]]
            lines.append("外形尺寸(宽×高×深mm): %d×%d×%d" % (_d3[0], _d3[1], _d3[2]))
        except Exception:
            pass
    return "\n".join(lines)


NUM_RE = re.compile(r"\d+(?:\.\d+)?")
SHIPY_RE = re.compile(r"发货|可发|物流|运费|包邮|偏远|送装|到家")
# 2026-11-14 用户令「640*420*390mm 横式壁挂节省空间算什么卖点」：尺寸/外形类一票否决。
# 两把尺：① 外形尺寸类词（外形尺寸/产品尺寸/机身尺寸/净重/毛重/装箱尺寸…）；
#          ② 两段以上数字用 ×/*/x 拼一起的长宽高（640*420*390、750×433×405）。
SIZE_WORD_RE = re.compile(
    r"外形尺寸|产品尺寸|机身尺寸|外机尺寸|内机尺寸|包装尺寸|装箱尺寸|安装尺寸|净重|毛重|重量|"
    r"横式壁挂|竖式安装|壁挂安装|外形.*mm|尺寸.*mm")
SIZE_NUM_RE = re.compile(r"\d+(?:\.\d+)?\s*[*×xX]\s*\d+(?:\.\d+)?\s*[*×xX]\s*\d+(?:\.\d+)?")


def _real_dims_in(line, dims):
    """真尺寸行判定（2026-12-02 用户令「科科都读取到尺寸了怎么东星斑读取不到」）：
    行里 ×/*/x 连写的三围数字与真实 dims（蓝底说明书线稿 OCR，set.json cfg）对上
    才算真尺寸行；AI 编出来的三围数字对不上 = 照旧一票否决。"""
    try:
        _d3 = [float(int(round(float(x)))) for x in list(dims or [])[:3]]
    except Exception:
        return False
    m = SIZE_NUM_RE.search(str(line))
    if not m:
        return False
    _ln = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", m.group(0))]
    return bool(_ln) and len(_ln) >= 2 and all(n in _d3 for n in _ln)
# 用户令「怎么文案里还会有全新原封」：这个词从词表里整体除名，标题/卖点出现即剔。
NO_WORDS = ("全新原封", "全新未拆封", "全新未开封")
# 2026-11-20 用户令「不要有这些什么鬼，全部按参数来写」（实锤「周末采购一周食材，冰箱
# 轻松装满不拥挤」「百搭又耐看，摆哪都显质感」）：场景/生活画面/心理感受类套话一票剔除
# ——prompt 已明令禁止，这里硬闸兜底，AI 不听话就整句毙。
SCEN_WORDS = ("周末采购", "一周食材", "一次买齐", "买齐", "囤", "聚会", "装满", "不拥挤",
              "百搭", "耐看", "显质感", "质感", "摆哪", "高级配色", "有档次", "有面子",
              "口感", "更新鲜", "保鲜期延长", "幸福感", "仪式感", "拿得出手")

_FACT_FLOATS = {}


def _fact_floats(facts):
    key = id(facts)
    if key not in _FACT_FLOATS:
        _FACT_FLOATS[key] = [float(x) for x in NUM_RE.findall(facts)]
    return _FACT_FLOATS[key]


def _is_size_line(line):
    """尺寸类卖点判定（2026-11-14）：长宽高连写 / 尺寸词命中都算。"""
    s = str(line or "")
    if SIZE_NUM_RE.search(s):
        return True
    if SIZE_WORD_RE.search(s):
        return True
    return False


def _verify(ai, facts, nums_set, bans=(), grounded=(), model=''):
    """防编造：titles/points 整行剔除。
    2026-11-14 加两道闸（用户令「谁看得懂啊」+「这种肯定不是卖点」）：
      · 参数直给卖点每条必须含数字，光有形容词的空话直接扔；
      · 品类禁写词（保证/绝对/隔夜还…）命中即扔，绝不承诺做不到的事。
    2026-11-14 再加两道（用户令「尺寸算什么卖点」+「怎么还有全新原封」）：
      · 尺寸/外形类整行扔（SIZE 判定）；
      · 「全新原封/全新未拆封」等被除名的词命中即扔。
    2026-11-17 补一条（用户令「蓝底都能写怎么到聚光就写不了」）：无数字的行如果
      命中【真实参数值/参数名】（grounded，如「洗烘一体」「一级能效」）也算数——
      防编造防的是凭空冒出来的，不是真参数不带数字。
    2026-11-20 加型号闸（BCD-335WLLFDEDBX1 丢 U 实锤）：行里出现长得像型号的串
      （大写字母数字+连字符）就必须跟真型号全码精确一致——AI 缩写/漏字母的串号
      型号比不写还毒，差一个字符整行毙。数字闸拦不住它（335/1 都是「真数字」）。"""
    fl = _fact_floats(facts)
    # 句子级品类矛盾闸（2026-12-03 CS34B2U1 实锤）：灶具写「容量/内胆/烧烤模式/
    # 一家五口」——不管数字真假，品类先验说矛盾整句毙。
    try:
        import kitset as _ksb
        _line_ban = _ksb._cat_line_ban_re(model)
    except Exception:
        _line_ban = None
    _true_models = {str(model or '').strip().upper()}
    try:
        _true_models.add(norm_model(model or '').upper())
    except Exception:
        pass
    _true_models.discard('')

    def _real_dims_line(line):
        # 2026-12-02 用户令「科科都读取到尺寸了怎么东星斑读取不到」：行内 ×/*/x
        # 连写三围数字全部在真实数据里（外形尺寸已进 facts）= 真尺寸行放行；
        # AI 编的三围数字对不上 fl = 照旧一票否决。
        m = SIZE_NUM_RE.search(str(line))
        if not m:
            return False
        _ln = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", m.group(0))]
        return bool(_ln) and len(_ln) >= 2 and all(n in fl for n in _ln)

    def ok(line):
        if _line_ban is not None and _line_ban.search(str(line)):
            return False
        # 2026-12-11 用户令「文案乱语买家看不懂」：小模型同字连写（省省省省心/
        # 心心念念念）正则硬闸——任一字符连写 3 次以上整行毙。
        if re.search(r"(.)\1{2,}", str(line)):
            return False
        if _is_size_line(line) and not _real_dims_line(line):
            return False
        # 2026-11-27 晚 A/B 实锤：ZQD 真数据没有能效，Z1/Qwen 两家标题都编出
        # 「家用一级能效/一级节能标准」——中文声明词（X级/能效/变频/风冷/无霜）
        # 数字闸拦不住，单独过闸：facts 里找不到这个声明就不许写。
        for _c in re.findall(r"[一二三四五]级|能效|变频|定频|风冷|无霜|水效", str(line)):
            if _c not in facts:
                return False
        for w in NO_WORDS:
            if w in line:
                return False
        for w in SCEN_WORDS:
            if w in line:
                return False
        # 型号闸：像型号的串必须全码对上真型号
        for _c in re.findall(r'[A-Z0-9]{2,}(?:-[A-Z0-9]+)+', str(line).upper()):
            if _c not in _true_models:
                return False
        for n in NUM_RE.findall(line):
            if n in facts or n in nums_set:
                continue
            try:
                if float(n) in fl:
                    continue
            except ValueError:
                pass
            return False
        return True

    def ok_pt(line):
        if not ok(line):
            return False
        # 2026-11-27 晚 ZQD 实锤「山东原厂发货，质量有保障」上卖点卡：服务/物流/保障
        # 类不算卖点——那是标题服务词的活。卖点只许写机器本身。
        if re.search(r"发货|联保|保修|正品|原厂|售后|上门|送装|送货|安装", str(line)):
            return False
        if not NUM_RE.search(line):      # 没数字：真参数命中可过，纯形容词空话照剔
            if not any(g and g in line for g in grounded):
                return False
        for b in bans:
            if b and b in line:
                return False
        return True

    out = {}
    out['titles'] = [t for t in ai.get('titles') or [] if isinstance(t, str) and ok(t)][:3]
    out['points'] = [p for p in ai.get('points') or [] if isinstance(p, str) and ok_pt(p)][:8]
    out['xhs'] = []
    return out


def _fix_titles(titles, brand, model, log=None, tag=''):
    """2026-12-01 用户令「三个标题一定要有品牌，型号」：AI 出口统一硬闸。
    每条标题——
      · 缺型号全码：整条毙（型号闸 _verify 只拦「像型号的串写错」，拦不住
        「干脆不写型号」——BCD-385WLCZ2M4H7U1 那条实锤）；
      · 缺品牌：当场把品牌补到开头。不设 30 字上限杀——用户令品牌/型号是硬要求，
        实际在用的标题本就 40+ 字（东星斑样板实锤），长度让位。
    返回净化后的列表。"""
    _brand = str(brand or '').strip()
    _model = str(model or '').strip().upper()
    out = []
    _fx = 0
    for t in titles or []:
        s = str(t or '').strip()
        if not s:
            continue
        if _model and _model not in s.upper():
            if log:
                log('%s标题缺型号全码，毙：%s' % (tag, s))
            continue
        if _brand and _brand not in s:
            s = _brand + ' ' + s
            _fx += 1
        out.append(s)
    if _fx and log:
        log('%s标题补品牌 %d 条' % (tag, _fx))
    return out


def glm_copy(model, kind, data, log):
    # 2026-12-02 CS34B2U1 实锤「科科都读取到尺寸了怎么东星斑读取不到」+「燃气灶写成
    # 电热水器」：蓝底链说明书线稿 OCR 的 dims 与价格表 brand/cat/title 都落在
    # set.json cfg——文案链自己没抓到（官网零命中机型）时直接复用，零新增抓取，
    # AI 不再裸写跑偏、参数干货体拿得到真三围。
    try:
        _scfg = _load_setjson_cfg(model) or {}
    except Exception:
        _scfg = {}
    if _scfg:
        if not str(data.get('cat') or '').strip() and _scfg.get('cat'):
            data['cat'] = _scfg['cat']
        if not str(data.get('brand') or '').strip() and _scfg.get('brand'):
            data['brand'] = _scfg['brand']
        if not data.get('pname') and _scfg.get('title'):
            data['pname'] = _scfg['title']
        if not data.get('dims') and _scfg.get('dims'):
            data['dims'] = _scfg['dims']
    # 2026-12-04 groups 脏行过滤（CS34B2U1 实锤：联网搜参把别家产品参数
    # 「34L/额定功率700W」混进参数池，三列文案跟着崩）：facts 是 AI 唯一事实源，
    # 脏行进了 facts 数字闸拦不住——先认具体类型，再把两类脏行整行剔掉：
    # ①键值含互斥类型词的行（热水器/洗碗机等串台键）；
    # ②容量行挂错品类（电磁灶没有 34L——口径对齐 kitset._build_cfg 的 _CAP_TYPES），
    #   以及「洗涤/烘干」特征键挂到非洗洗碗品类上。
    try:
        import kitset as _kdt0
        _type0 = (_kdt0.known_type(model) or _kdt0.detect_type(
            data.get('pname'), _scfg.get('title'), _scfg.get('line1'), _scfg.get('line2'),
            "；".join(str(x) for x in (data.get('manual') or []))))
        _conf0 = (_kdt0.type_conflict_words(
            str(data.get('cat') or '') + str(data.get('pname') or ''), _type0)
            if _type0 else ())
        _cat_now = str(data.get('cat') or '') + (_type0 or '')
        _is_cap = any(t in _cat_now for t in (
            "冰箱", "冷柜", "酒柜", "洗衣机", "干衣机", "洗碗机", "电热水器",
            "燃气热水器", "热水器", "微波炉", "烤箱", "净水器"))
        _is_wash = any(t in _cat_now for t in ("洗碗机", "洗衣机", "干衣机"))
        _cap_kv_re = re.compile(r'^\d+(\.\d+)?\s*(L|升)$')
        if _conf0 or not _is_cap or not _is_wash:
            _g0 = []
            for _gg, _kv in (data.get('groups') or []):
                if isinstance(_kv, (list, tuple)):
                    _kv2 = []
                    for a, b in _kv:
                        _ab = str(a or '') + str(b or '')
                        if any(w in str(a or '') or w in str(b or '') for w in _conf0):
                            continue
                        if not _is_cap and ('容量' in str(a or '') or _cap_kv_re.match(str(b or '').strip())):
                            continue
                        if not _is_wash and any(w in str(a or '') for w in ('洗涤', '烘干', '漂洗')):
                            continue
                        _kv2.append((a, b))
                    if _kv2:
                        _g0.append((_gg, _kv2))
                else:
                    _g0.append((_gg, _kv))
            data['groups'] = _g0
        # 大类升级成具体类型：facts 里的「品类:」跟真类型走，AI 不再裸猜
        if _type0 and str(data.get('cat') or '').strip() in ('', '厨电', '电器', '家电'):
            data['cat'] = _type0
    except Exception:
        pass
    facts = _facts_text(data, model)
    has_params = bool(data.get('groups'))
    no_params = ("（本次没有抓到参数表，只有型号：文案里绝不允许出现任何具体参数和数字，"
                 "只写成色/交易保障/通用卖点）" if not has_params else "")
    brand = (data.get('brand') or '').strip() or '品牌'
    # 品类档案（2026-11-14）：认出品类的必讲维度/禁写词，认不出走通用兜底
    _props = []
    for _g, _kv in (data.get('groups') or []):
        if isinstance(_kv, (list, tuple)):
            _props += [x for x in _kv if isinstance(x, (list, tuple)) and len(x) == 2]
    try:
        import copy_cats as _cc
        cat_block = _cc.dims_text("%s %s" % (data.get('pname') or '', model), _props)
        bans = _cc.ban_words("%s %s" % (data.get('pname') or '', model), _props)
    except Exception:
        cat_block, bans = "品类：未识别（只写参数表里真实存在的项）", ()
    # 跨品类护栏（2026-11-20 实锤「开着空调也不心疼电费」出现在冰箱文案里）：
    # 认出品类就禁提别的大家电，AI 串台词一票剔除。
    # 2026-12-04 品类整改（CS34B2U1 三列全崩实锤：科科写燃气灶/文案三写电热水器/
    # 东星斑搬来 700W 洗碗机参数）：从标题/品名/参数/说明书要点认**具体品类**，
    # 全品类互斥 ban（不再只有冰箱有这道闸），并把大类（厨电/电器）升级成具体类型。
    _type_full = ""
    try:
        import kitset as _kdt
        _type_full = (_kdt.known_type(model) or _kdt.detect_type(
            data.get('pname'), _scfg.get('title'), _scfg.get('line1'), _scfg.get('line2'),
            "；".join(str(x) for x in (data.get('manual') or [])),
            "；".join("%s:%s" % (a, b) for _g, _kv in (data.get('groups') or [])
                      if isinstance(_kv, (list, tuple))
                      for a, b in _kv if isinstance(a, str) and isinstance(b, str))))
    except Exception:
        _type_full = ""
    if '冰箱' in (str(data.get('cat') or '') + str(data.get('pname') or '')):
        bans = tuple(bans) + ('空调', '洗衣机', '电视', '微波炉', '洗碗机')
    if _type_full:
        bans = tuple(bans) + tuple(_kdt.type_conflict_words(
            str(data.get('cat') or '') + str(data.get('pname') or ''), _type_full))
        # 大类升级成具体类型：文案的品类词/事实里的「品类:」都跟真类型走
        if str(data.get('cat') or '').strip() in ('', '厨电', '电器', '家电'):
            data['cat'] = _type_full
    kk_titles = ('注意：这是正品全新机——标题里必须用「全新机」，绝不许出现「展示样机/样机/全新原封」字样。'
                 if kind != 's' else
                 '注意：这是展示样机——标题里必须用「展示样机/功能完好」，绝不许出现「全新机/全新/全新原封」字样。')
    # 2026-11-23 LES50H-AC5 实锤「50L电水式」：AI 把品类词「电热水器」写变形——
    # 品类词必须逐字完整，禁任何缩写/变形/拼错。
    _kat = str(data.get('cat') or '').strip()
    if _kat and _kat not in ('电器', '家电'):
        kk_titles += ('\n品类词必须完整写「%s」，禁止任何缩写/变形/拼错'
                      '（绝不允许出现「电水式」「水热器」这类变形），标题里的品类词与「%s」逐字一致。'
                      % (_kat, _kat))
    # 2026-11-22 CWC16-B07BK 实锤：AI 把「装载容量 8套/每抽屉」整段写进标题/卖点，
    # 跟品名整机口径 16套 打架——容量一律用整机总量，禁出现「每抽屉」口径
    if '每抽屉' in str(_props) or '每抽屉' in str(data.get('pname') or ''):
        bans = tuple(bans) + ('每抽屉',)
    nums_set = set(NUM_RE.findall(norm_model(model)))
    # 2026-11-20 三列撞车治理：其他列（含蓝底口径那份）已发出的句子列成禁复用清单，
    # 直接喂给 AI——它看不见别列写了什么才是全列撞车的病根。
    _kk2 = _kk(kind)
    _others = _other_copy_lines(model, _kk2) + (_blue_points(model) or [])
    # 2026-12-02 锚点级禁写：蓝底/科科已用掉的「数字+单位」事实（8套/920W/2级），
    # 本列绝不再写（换皮也算撞）。仅对 l 列启用——x 是 l 的排版衍生、s 是同机样机
    # 口径，事实重叠是设计内，不做锚点互斥。
    _used_anchors = set()
    if _kk2 == 'l':
        for _ol in _blue_points(model) or []:
            _used_anchors |= _line_anchors(_ol, model)
    _ban_block = ""
    if _others:
        _ban_block = ("\n\n【另一列已发出的文案——禁复用清单】下面这些句子已经用在别的列了，"
                      "你不许再写意思相同或连续7字以上相同的句子（型号/品牌/容积这类硬指标数字除外），"
                      "每条卖点必须换角度、换句式、换措辞重新写（仍只许写参数事实，不许编场景）：\n"
                      + "\n".join("- " + o for o in _others[:30]))
    _ban_block += _anchors_block(_used_anchors, '科科/蓝底')
    # 真参数词表（2026-11-17）：参数值/参数名里 ≥3 字的实词——无数字卖点命中即放行
    # （「洗烘一体」「一级能效」是真参数不带数字，不该被当空话剔）。值为「暂无数据」
    # 的参数整条不算（机器可能压根没有，AI 提了反而是编造）。
    grounded = set()
    try:
        import kitset as _ksf          # 2026-11-27：垃圾键（发货地/销售平台）不进 grounded，
        _row_ok = _ksf._param_row_ok   # 否则「山东青岛」当真参数放行无数字伪卖点
    except Exception:
        _row_ok = lambda a, b: True
    for _g, _kv in (data.get('groups') or []):
        if not isinstance(_kv, (list, tuple)):
            continue
        for _k2, _v2 in _kv:
            if not _row_ok(str(_k2 or ''), str(_v2 or '')):
                continue
            _v2 = str(_v2 or '').strip()
            if not _v2 or _v2 in ('暂无数据', '暂无', '无', '-', '/', '不支持'):
                continue
            _k2s = str(_k2 or '').strip()
            if len(_k2s) >= 3:
                grounded.add(_k2s)
            for _tok in re.split(r'[，,、/；;\s]+', _v2):
                _tok = _tok.strip()
                if len(_tok) >= 3 and not NUM_RE.fullmatch(_tok):
                    grounded.add(_tok)
    # 2026-12-04 用户令「AI 自己写不行，他不能自己联网搜索吗」：参数池稀薄时写手
    # 生成前先联网搜一轮该型号公开资料（glm-4.5-flash web_search 免费）。收料口径
    # 极严防串机：句长 8-60、不带互斥类型词、必须锚在已有真数据上（含 facts 已有
    # 数字或 ≥3 字真参数词）——素材只提供安装/使用/场景的角度和表述，数字仍必须
    # 来自【真实数据】（数字闸兜底：引用了 facts 没有的数字照剔）。
    _webmat = []
    try:
        _nrows = sum(len(_kv) for _g, _kv in (data.get('groups') or [])
                     if isinstance(_kv, (list, tuple)))
        if _nrows < 20:          # 参数池普遍 10-20 条：绝大多数型号都补一轮联网素材
            _wt = _chat_web(
                "搜索家电型号「%s %s」的产品资料：参数、功能特点、安装使用要求、"
                "适合的使用场景。只输出与该型号直接相关的事实性短句，最多 8 行，"
                "每行一条，搜不到的不要编造。" % (str(data.get('brand') or '').strip(), model))
            if _wt:
                import kitset as _kw
                _conf_w = _kw.type_conflict_words(_type_full, _type_full) if _type_full else ()
                _fl0 = set(_fact_floats(facts))
                _gw = [g for g in grounded if len(g) >= 3]
                for _ln in _wt.splitlines():
                    _ln = _ln.strip().lstrip('-•·、 ')
                    _ln = re.sub(r'^\d+[.、)]\s*', '', _ln)
                    if len(_ln) < 8 or len(_ln) > 60:
                        continue
                    if any(w in _ln for w in _conf_w):
                        continue
                    _lnums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", _ln)]
                    if _lnums and not all(n in _fl0 for n in _lnums):
                        continue          # 带 facts 没有的数字 → 别家参数风险，整句不要
                    if not (_lnums or any(g in _ln for g in _gw)):
                        continue          # 锚不到真数据 → 空话素材不要
                    _webmat.append(_ln)
                _webmat = list(dict.fromkeys(_webmat))[:6]
                if _webmat and log:
                    log("联网素材：%d 条锚定真数据的公开资料进入写作素材" % len(_webmat))
    except Exception:
        _webmat = []
    # 2026-10-13 用户反馈「小红书/闲鱼拉胯」整改：质量闸（剔空洞口号/一句话配文）
    # + 质量不够自动重试一次（两次取分高那次），AI 解析失败也不再炸整单
    best, best_score = None, -1
    try:
        import aikeys as _ak
        _has_z1 = bool((_ak.sf_key() or "").strip())
    except Exception:
        _has_z1 = False
    if not _has_z1:
        log("没拿到硅基流动 key（env/本机 sf_key.txt/云端都没配）：AI 裸写跳过，只用官网实抓 + 欣盛兜底")
    for attempt in range(2):
        try:
            _ptxt = PROMPT.format(model=model, pname=data.get('pname') or model, brand=brand,
                                  no_params=no_params, kk_titles=kk_titles, facts=facts,
                                  cat_block=cat_block)
            if _ban_block:
                _ptxt += _ban_block
            if _webmat:
                _ptxt += ("\n\n【联网公开资料（写作素材）】以下是刚联网搜到的该型号公开资料，"
                          "供你取安装/使用/场景角度的表述灵感，让卖点跟另一列写出完全不同的"
                          "视角；但每个数字仍然必须来自【真实数据】，资料与真实数据冲突的"
                          "内容一律不用：\n" + "\n".join("- " + w for w in _webmat))
            if kind == 'x':
                _ptxt += STYLE3_X
            # 2026-11-27 用户拍板：文案模型切硅基 Qwen3-8B（A/B 实锤比 GLM-Z1-9B 强）
            raw = _z1_chat(_ptxt)
            m = re.search(r'\{.*\}', raw, re.S)
            ai = json.loads(m.group(0)) if m else {}
        except Exception as e:
            log("AI 第 %d 次生成失败：%s" % (attempt + 1, e))
            ai = {}
        res = _verify(ai, facts, nums_set, bans, grounded, model=model)
        # 价格尾巴兜底：AI 没听话写出 1649.0元 → 1649元（4.5kg 这类真小数不受影响）
        for _k in ('titles', 'points'):
            res[_k] = [re.sub(r'(\d)\.0+(?=[^\d]|$)', r'\1', s) for s in res[_k]]
        # 质量闸：卖点 8-40 字（参数直给不写长句，剔口水话）
        res['points'] = [p for p in res['points'] if 8 <= len(p) <= 40]
        # 2026-12-10 万金油套话闸（用户令「文案写的一点都不是卖点的」）：复读体/套话行直接剔
        res['points'] = [p for p in res['points'] if not _CLICHE_RE.search(p)]
        # 2026-11-20 三列撞车：重复句重罚（一条 -3），两次生成取「跟其他列最不像」那次。
        # 基线 +10：AI 哑火吐空档时（两次都解析失败/全被闸剔）得分恒为最低，
        # 绝不许空档赢过带撞车罚分的实档（335 实锤：实档 -5 被空档 0 翻盘）。
        if not res['points'] and not res['titles']:
            score = -100
            _nd = 0
        else:
            _nd = sum(1 for _l in (res['titles'] + res['points'])
                      if _is_dup_line(_l, _others, model, brand)) if _others else 0
            # 2026-12-02：锚点级撞车同样计入罚分（换皮重复一条 -2，与文字撞车同权压）
            _na = 0
            if _used_anchors:
                for _l in (res['points'] or []):
                    if _line_anchors(_l, model) & _used_anchors:
                        _na += 1
            score = 10 + len(res['points']) + len(res['titles']) - 3 * _nd - 2 * _na
        if score > best_score:
            best, best_score = res, score
        if len(res['points']) >= 5 and (not _others or (_nd <= 1 and _na == 0)):
            break
        if _others and (_nd or _na):
            log("第 %d 次生成跟其他列撞车（文字 %d 条 / 换皮参数 %d 条），重试换角度"
                % (attempt + 1, _nd, _na))
        log("第 %d 次生成质量不够（卖点 %d/5，空话或无数字被剔）" % (attempt + 1, len(res['points'])))
    res = best or {'titles': [], 'points': [], 'xhs': []}
    dropped = ((3 - len(res['titles'])) + (8 - len(res['points'])))
    if dropped > 0:
        log("防编造/质量闸共剔除 %d 条不合格内容" % dropped)
    return res


# ---------------------------------------------------------------- 聚光卖点（2026-11-11 用户令）
def _resolve_model(model):
    """别名纠偏（2026-11-17 HRF-H575SEDU1 实锤）：发布记录里的型号串打错/官网口径
    不一致时，kitset 目录不存在 → 模糊匹配唯一近似目录名（≥0.88 且唯一才算）。
    匹配不上原样返回，不猜。"""
    try:
        import kitset as _ks
        if _ks.model_dir(model) and os.path.isdir(_ks.model_dir(model)):
            return model
        import difflib
        root = _ks.model_dir("X")
        root = os.path.dirname(root) if root else None
        if not root or not os.path.isdir(root):
            return model
        names = [n for n in os.listdir(root)
                 if os.path.isdir(os.path.join(root, n))]
        hits = difflib.get_close_matches(model, names, n=2, cutoff=0.88)
        if len(hits) == 1:
            return hits[0]
    except Exception:
        pass
    return model


def _load_setjson_cfg(model):
    """蓝底 set.json 的 cfg 快照（读不到返回 {}）——品类/品牌/尺寸数字的权威口径。"""
    try:
        import kitset as _ks
        p = os.path.join(_ks.model_dir(_resolve_model(model)), "set.json")
        if os.path.isfile(p):
            return json.load(io.open(p, encoding="utf-8")).get("cfg") or {}
    except Exception:
        pass
    return {}


def _blue_params(model):
    """蓝底 set.json 的真实参数表（cfg.params_rows / params），读不到返回 []。
    2026-11-17 用户问「蓝底都能写怎么到聚光就写不了」：官网/欣盛这条文案链没抓到
    参数（欣盛 groups 空），AI 没料可写 → 质量闸把仅剩的卖点剔到 1 条。蓝底抓取链
    明明抓到了参数（params_rows 8 条），同一台机器直接拿来喂文案 + 垫质量闸。"""
    try:
        import kitset as _ks
        p = os.path.join(_ks.model_dir(_resolve_model(model)), "set.json")
        if os.path.isfile(p):
            j = json.load(io.open(p, encoding="utf-8"))
            cfg = j.get("cfg") or {}
            rows = cfg.get("params_rows") or []
            out = []
            for r0 in rows:
                if isinstance(r0, (list, tuple)) and len(r0) >= 2:
                    k2, v2 = str(r0[0]).strip(), str(r0[1]).strip()
                    if k2 and v2 and v2 not in ("暂无数据", "暂无", "无", "-"):
                        try:
                            if not _ks._param_row_ok(k2, v2):   # 2026-11-27 垃圾键同闸
                                continue
                        except Exception:
                            pass
                        out.append((k2, v2))
            if not out:
                for k2, v2 in (cfg.get("params") or {}).items():
                    v2 = str(v2).strip()
                    if v2 and v2 not in ("暂无数据", "暂无", "无", "-"):
                        out.append((str(k2).strip(), v2))
            return out
    except Exception:
        pass
    return []


def _blue_points(model):
    """蓝底文案已用的卖点一话一行（kitset set.json 的 points），读不到返回 []。
    聚光卖点要跟蓝底「尽量不要写的一样」，先把蓝底那份拿来做撞车比对。"""
    try:
        import kitset as _ks
        p = os.path.join(_ks.model_dir(_resolve_model(model)), "set.json")
        if os.path.isfile(p):
            j = json.load(io.open(p, encoding="utf-8"))
            return [str(x).strip() for x in (j.get("points") or []) if str(x).strip()]
    except Exception:
        pass
    return []


def _ptkey(s):
    """卖点比对键：去标点/空白、公斤→kg、统一小写——「10公斤大容量」和
    「10kg大容量，床单被罩一次洗完」这类换皮重复也要拦住。"""
    t = re.sub(r"[，,。；;：:、\s]+", "", str(s))
    return t.replace("公斤", "kg").replace("KG", "kg").lower()


# ---------- 参数锚点级撞车（2026-12-02 用户令「两列写的是一样的」实锤）----------
# 「8套容量，一家五口的食材装得下」vs「餐具装载容量8套，满足家庭日常使用需求」
# 连续 7 字比对抓不住（最长公共段 6 字），实质是同一参数事实换皮复读。
# 判定粒度升到「数字+单位」锚点：8套 / 920W / 2级 / 0.05~1MPa——
# 一个参数事实只许一列用，另一列必须换参数（型号里的数字不算，先剥型号再抓）。
_ANCHOR_RE = re.compile(
    r'(\d+(?:\.\d+)?(?:[~～–-]\d+(?:\.\d+)?)?)\s*'
    r'(套|件|L|升|[kK][gG]|公斤|W|瓦|[kK][W]|V|伏|Hz|MPa|dB|分贝|mm|毫米|cm|厘米|'
    r'寸|级|位|人|口|度|匹|年|月|小时|分钟|根|支|层|格|瓶|碗|次)')
_ANCHOR_UNIT_NORM = {'公斤': 'kg', 'KG': 'kg', 'kG': 'kg',
                     '升': 'L', '瓦': 'W', 'KW': 'kw', 'kW': 'kw',
                     '伏': 'V', '分贝': 'dB', '毫米': 'mm', '厘米': 'cm'}


def _line_anchors(line, model=''):
    """抽一行文案里的参数锚点集 {(数值, 规范单位)}；型号全码先剥掉再抓。"""
    s = str(line or '')
    for _m in {str(model or '').strip()}:
        if _m:
            s = s.replace(_m, ' ')
    try:
        _nm = norm_model(model or '')
        if _nm and _nm != str(model or '').strip():
            s = s.replace(_nm, ' ')
    except Exception:
        pass
    out = set()
    for m in _ANCHOR_RE.finditer(s):
        v = m.group(1).replace('～', '~').replace('–', '-')
        out.add((v, _ANCHOR_UNIT_NORM.get(m.group(2), m.group(2))))
    return out


def _anchors_block(used, who='另一列'):
    """喂给 AI 的「已占用参数事实」禁写清单段。"""
    if not used:
        return ""
    _txt = "、".join(v + u for v, u in sorted(used)[:24])
    return ("\n\n【已被%s用掉的参数事实——禁写清单】下面这些「数字+单位」参数事实已经写进另一列的卖点，"
            "你绝不再围绕它们写（怎么改写措辞都算撞）：\n%s\n"
            "你的卖点必须换别的参数写；参数不够用就从「用了省什么麻烦/好在哪」的角度写别的参数，"
            "绝不许把上面这些数字再复述或换皮一遍。" % (who, _txt))


# 2026-11-16 用户令「括号里面的加进去了干什么呢」：AI 爱在卖点后面补一句参数原名标注，
# 「12kg超大洗涤容量（洗涤容量12kg），轻松应对…」括号纯属重复。凡括号里带冒号/等号或数字的，
# 整段括号剥掉（正常括号如「（一级能效）」不动，因为后面没数字也不是 key:value）。
_META_PAREN_RE = re.compile(r"[（(][^（()）]{0,30}?(?:[:：=]|\d)[^（()）]{0,30}[）)]")
_ANY_PAREN_RE = re.compile(r"[（(]([^（()）]{1,30})[）)]")
# 来源标注词（2026-11-27 ZQD 实锤「（参数表实测）/（执行标准证书）」印上卖点卡）：
# 括号里是 AI 自报的证据来源不是卖点，一律剥
_SRC_PAREN_RE = re.compile(r"[（(][^（()）]{0,20}?(?:实测|证书|标注|参数表|说明书|官网|来源|执行标准|认证)[^（()）]{0,20}[）)]")


def _strip_meta_paren(line):
    """剥掉卖点里的参数原名括号标注，并清理留下的多余空格/重复标点。

    三把尺：① 括号里带「参数名:值」或数字 → 剥（（洗净比:1.28）、（12kg））；
            ② 括号内容在括号前已经写过 → 剥（一级能效等级（一级能效）这种纯重复）；
            ③ 括号里带来源标注词（（参数表实测）（执行标准证书））→ 剥。
    """
    s = str(line or "")
    for _ in range(3):                      # 可能连着两层括号
        before = s
        s = _META_PAREN_RE.sub("", s)
        s = _SRC_PAREN_RE.sub("", s)

        def _rep(m):
            inner, head = m.group(1), s[:m.start()]
            k = _ptkey(inner)
            return "" if k and k in _ptkey(head) else m.group(0)

        s = _ANY_PAREN_RE.sub(_rep, s)
        if s == before:
            break
    s = re.sub(r"\s+([，,。；;])", r"\1", s)
    s = re.sub(r"([，,。；;])\1+", r"\1", s)
    return s.strip().strip("，,。；; ")


def _dedupe_vs_blue(pts, blue, cap=5):
    """聚光卖点跟蓝底去重（整句 + 首段两把尺），再砍到 ≤cap 条（用户令「不能超过五条」）。
    「尽量不要一样」：全撞车时保底用原序前 cap 条——条数合规优先，差异尽力而为。"""
    bk = {_ptkey(b) for b in (blue or [])}
    bk1 = {_ptkey(re.split(r"[，,]", b)[0]) for b in (blue or [])}
    out = []
    for p in (pts or []):
        if _ptkey(p) in bk or _ptkey(re.split(r"[，,]", p)[0]) in bk1:
            continue
        if _ptkey(p) in {_ptkey(x) for x in out}:
            continue
        out.append(p)
    if not out:
        out = list(pts or [])
    return out[:cap]


# 2026-11-20 三列大同小异实锤（用户令「能不能改一改」）：科创列=蓝底口径、东里列=kind=l、
# 文案三列=kind=x，三列各写各的 → 「400L大容量」「冷藏261L+冷冻139L」全列撞车。
# 治法：① AI prompt 里喂「其他列已发出的句子」当禁复用清单；② 打分时重复句重罚，
# 两次生成取「跟其他列最不像」的那次；③ generate() 末尾再硬过滤一遍换皮重复。

def _lcs_len(a, b):
    """最长公共连续子串长度（中文卖点换皮比对用）。"""
    if not a or not b:
        return 0
    if len(a) > len(b):
        a, b = b, a
    prev = [0] * (len(b) + 1)
    best = 0
    for ca in a:
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b):
            if ca == cb:
                cur[j + 1] = prev[j] + 1
                if cur[j + 1] > best:
                    best = cur[j + 1]
        prev = cur
    return best


def _cmp_line(line, model, brand):
    """比对键：剥掉型号全码/品牌词/标点空白，只留实义文字再比。"""
    s = str(line or "")
    for w in (norm_model(model) or "", str(brand or "").strip(), "品牌"):
        if w and w in s:
            s = s.replace(w, "")
    return re.sub(r"[\s，,。；;：:、！!？?·\-—()（）/\+]+", "", s)


def _is_dup_line(line, others, model, brand):
    """换皮重复判定：剥掉型号/品牌后连续 7 字以上撞上其他列的句子即算。"""
    a = _cmp_line(line, model, brand)
    if len(a) < 8:
        return False
    for o in others:
        b = _cmp_line(o, model, brand)
        if b and _lcs_len(a, b) >= 7:
            return True
    return False


def _other_copy_lines(model, kk):
    """其他列已发出的句子清单（kind 缓存 l/s/x 互查，供禁复用/硬过滤）。
    2026-12-02 修实锤：生成写 v7 缓存这里却只读 v4——跨列禁复用清单一直是空的，
    三列撞车治理形同虚设。先读 v7，老档再回退 v4。"""
    nm = _safe_dir(norm_model(model) or model)
    out = []
    for k2 in ("l", "s", "x"):
        if k2 == kk:
            continue
        f = os.path.join(copy_root(), "%s_%s_v7.json" % (nm, k2))
        if not os.path.isfile(f):
            f = os.path.join(copy_root(), "%s_%s_v4.json" % (nm, k2))
        if not os.path.isfile(f):
            continue
        try:
            d = json.load(io.open(f, encoding="utf-8"))
        except Exception:
            continue
        for key in ("titles", "points"):
            for t in (d.get(key) or []):
                if isinstance(t, str) and t.strip():
                    out.append(t.strip())
    return out


def _load_kind_cache(model, k):
    """读指定列的文案缓存（读不到/坏了返回 {}），供文案三「按参数、改排版」复用。
    2026-12-02：先读 v7（现行），老档回退 v4。"""
    nm = _safe_dir(norm_model(model) or model)
    f = os.path.join(copy_root(), "%s_%s_v7.json" % (nm, k))
    if not os.path.isfile(f):
        f = os.path.join(copy_root(), "%s_%s_v4.json" % (nm, k))
    if not os.path.isfile(f):
        return {}
    try:
        return json.load(io.open(f, encoding="utf-8"))
    except Exception:
        return {}


# 2026-11-20 用户令「文案就是不肯给我改是吧」实锤：x/l 列卖点「700mm超薄机身」
# 同开头整词撞车（规格词就那几个，AI 禁了还写）。撞车的开头规格句自动「换装」：
# 数字挪进句中换种说法（400L大容量，… → 容量一次给到400L，…），换完不再撞才收。
_REWORD_OPENERS = (
    ("大容量", "容量一次给到"),
    ("超薄机身", "机身厚度压到"),
    ("窄机身", "机身宽度只有"),
    ("合适高度", "高度正好卡在"),
    ("高级配色", "颜色用的是"),
    ("配色", "颜色用的是"),
)


def _reword_opener(line):
    s = str(line)
    m = re.match(r"^(\d+(?:\.\d+)?)(L|升|mm|分贝|W|kg|KG)([^，,]*)[，,]\s*(.+)$", s)
    if m:
        num, unit, desc, rest = m.group(1), m.group(2), m.group(3).strip(), m.group(4).strip()
        for k, v in _REWORD_OPENERS:
            if k in desc:
                return "%s%s%s，%s" % (v, num, unit, rest)
    m = re.match(r"^([一-龥]{2,4})(?:高级)?配色[，,]\s*(.+)$", s)
    if m:
        return "颜色用的是%s，%s" % (m.group(1), m.group(2))
    m = re.match(r"^([12一二]级)能效([^，,]*)[，,]\s*(.+)$", s)
    if m:
        return "能效%s%s，%s" % (m.group(1), m.group(2).strip(), m.group(3))
    m = re.match(r"^运行噪音\s*(\d+(?:\.\d+)?)\s*分贝[^，,]*[，,]\s*(.+)$", s)
    if m:
        return "噪音控制在%s分贝，%s" % (m.group(1), m.group(2))
    return s


# ---------------------------------------------------------------- 描述拼装
def build_desc(model, kk, data, pts, ship='nat'):
    """商品描述加厚版式（2026-10-13 用户拿参考文案定稿）：【产品名】型号 / ·卖点×N（全量加厚条）
    / 【参数】【官网价】【交易】 / 结尾话术 + 可发货地区。
    ship='nat' 全国版；'rep' 报备版（深圳/东莞/惠州/广州）。"""
    brand = (data.get('brand') or '').strip() or '原厂'
    nm = str(model).strip()
    head = re.sub(r'\s*' + re.escape(nm) + r'\s*', ' ', str(data.get('pname') or '')).strip()
    head = re.sub(r'\s{2,}', ' ', head) or (brand + '家电')
    L = ['【%s】型号 %s' % (head, nm), '']
    for p in (pts or [])[:15]:
        L.append('·' + p)
    L.append('')
    flat = []
    try:
        import kitset as _ksf          # 2026-11-27 ZQD 实锤：发货地/销售平台垃圾行不进【参数】行
        _row_ok = _ksf._param_row_ok
    except Exception:
        _row_ok = lambda a, b: True
    for _g, kv in (data.get('groups') or []):
        # 同 _facts_text 的防御：喂歪的组直接跳过（2026-11-10 参数库捷径实锤）
        if not isinstance(kv, (list, tuple)):
            continue
        for x in kv:
            if not (isinstance(x, (list, tuple)) and len(x) == 2):
                continue
            if not _row_ok(str(x[0]), str(x[1])):
                continue
            a, b = x
            s = '%s %s' % (a, b)
            if s not in flat:
                flat.append(s)
    if flat:
        L.append('【参数】' + ' | '.join(flat[:10]))
    if str(data.get('price') or '').strip():
        # 2026-11-21 实锤：x（文案三）被落成「展示样机」——文案三也是全新机口径（与
        # 1039 行标题规则/1782 行 AI 规则对齐），只有 s（样机列）才用展示样机
        L.append('【官网价】%s （本店售价见标价，%s）'
                 % (data['price'], '展示样机' if kk == 's' else '全新机'))
    L.append('【交易】先验后签收，破损拒收')
    L.append('')
    if kk == 'l':
        L.append('%s官方正品，全新机，全国联保' % brand)
        L.append('品质保证，放心购买，售后无忧')
    elif kk == 'x':
        # 文案三结尾措辞与聚光必异（三列意思可同措辞必异），口径同为全新机
        L.append('%s官方正品，全新机，全国联保' % brand)
        L.append('功能完好，放心拍，售后无忧')
    else:
        L.append('%s官方正品，展示样机，功能完好' % brand)
        L.append('外观可能有轻微展示痕迹，介意慎拍')
    L.append('支持专业送货安装，当地售后师傅上门安装')
    L.append('让您买得放心，用得安心！')
    L.append('可发货地区：全国' if ship == 'nat' else '可发货地区：深圳/东莞/惠州/广州（可送装到位）')
    return '\n'.join(L)


# ---------------------------------------------------------------- 图片落盘
def dl_images(pairs, mdir, log):
    """配图落盘（2026-10-13 用户定稿：官网图+欣盛图两路全下，一张不扔）：
    pairs = [(url, 来源), ...]；copy/<型号>/01.jpg、02.jpg… 编号命名，
    返回 [{"f":"01.jpg","src":"官网"}, ...]（前端按来源分组展示）。"""
    os.makedirs(mdir, exist_ok=True)
    for old in os.listdir(mdir):
        try:
            os.remove(os.path.join(mdir, old))
        except Exception:
            pass
    saved = []
    for u, src in pairs:
        ext = os.path.splitext(urllib.parse.urlparse(u).path)[1].lower() or ".jpg"
        ext = ext if ext in ('.jpg', '.jpeg', '.png', '.webp') else '.jpg'
        try:
            # 图片 CDN 要带自身域名的 Referer，否则 403（实测）
            raw = fetch(u, extra_headers={'Referer': urllib.parse.urlparse(u).scheme + '://' +
                                          urllib.parse.urlparse(u).netloc + '/'},
                        binary=True, timeout=20)
            if len(raw) < 3000:
                continue
            name = "%02d%s" % (len(saved) + 1, ext)
            with open(os.path.join(mdir, name), "wb") as f:
                f.write(raw)
            saved.append({"f": name, "src": src or "官网"})
        except Exception:
            continue
    n_off = sum(1 for x in saved if x['src'] == '官网')
    log("配图落盘 %d 张（官网 %d + 说明书 %d）" % (len(saved), n_off, len(saved) - n_off))
    return saved


def make_featured(mdir, price, log):
    """促销首图（2026-10-13 学用户上货工具）：主图 01.* 居中白底 + 左下价格角标 → 0_主图_卖点拼版.jpg"""
    srcs = [f for f in os.listdir(mdir) if re.match(r'^01\.(jpe?g|png|webp)$', f, re.I)]
    if not srcs:
        return ''
    try:
        from PIL import Image, ImageDraw, ImageFont   # PyInstaller: hiddenimports 已含 PIL（openpyxl 依赖 pillow）
    except Exception:
        log('Pillow 没装，跳过促销首图')
        return ''
    try:
        im = Image.open(os.path.join(mdir, srcs[0])).convert('RGB')
        canvas = Image.new('RGB', (900, 900), (250, 250, 250))
        scale = min(820.0 / im.width, 820.0 / im.height, 1.0)
        im2 = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))))
        canvas.paste(im2, ((900 - im2.width) // 2, (900 - im2.height) // 2))
        p = str(price or '').strip()
        if p:
            try:
                pf = float(p)
                p = str(int(pf)) if pf == int(pf) else str(round(pf, 2))
            except ValueError:
                pass
            font = None
            # 2026-12-04 用户铁律「所有用到的字体都用微软雅黑」：assets 内置雅黑优先
            _ya = _ui_yahei(46, bold=True)
            try:
                for fn in (None, 'C:/Windows/Fonts/msyhbd.ttc', 'C:/Windows/Fonts/msyh.ttc',
                           '/System/Library/Fonts/STHeiti Medium.ttc', '/System/Library/Fonts/PingFang.ttc'):
                    if fn is None:
                        font = _ya
                        break
                    try:
                        font = ImageFont.truetype(fn, 46)
                        break
                    except Exception:
                        continue
            except Exception:
                font = None
            d = ImageDraw.Draw(canvas)
            if font:
                txt = '+ ' + p
                bb = d.textbbox((0, 0), txt, font=font)
                tw, th = bb[2] - bb[0], bb[3] - bb[1]
                x, y = 56, 900 - 56 - th - 30
                d.rounded_rectangle([x, y, x + tw + 52, y + th + 30], radius=18, fill=(26, 32, 48))
                d.text((x + 26, y + 13), txt, font=font, fill=(255, 255, 255))
        out = os.path.join(mdir, '0_主图_卖点拼版.jpg')
        canvas.save(out, quality=88)
        return os.path.basename(out)
    except Exception as e:
        log('促销首图合成失败：%s' % e)
        return ''


# ---------------------------------------------------------------- 主入口
def generate(model, kind='l', force=0, log=None):
    log = log or (lambda s: None)
    nm = _safe_dir(norm_model(model) or model)
    kk = _kk(kind)
    cache = os.path.join(copy_root(), "%s_%s_v7.json" % (nm, kk))   # v7：图四层/参数两层新链（旧缓存不读）
    if not force and os.path.isfile(cache):
        try:
            with io.open(cache, encoding="utf-8") as f:
                res = json.load(f)
            res["cached"] = True
            # 2026-12-01 用户令「三个标题一定要有品牌，型号」：旧缓存直读也过标题硬闸
            # （缺型号毙、缺品牌补开头），补完回写缓存——秒出的也是修好的
            _t_changed = False
            try:
                _tfx = _fix_titles(res.get("titles"),
                                   str((_load_setjson_cfg(model) or {}).get('brand') or '').strip(),
                                   model, log=log, tag='[缓存]')
                if _tfx != res.get("titles"):
                    res["titles"] = _tfx
                    _t_changed = True
            except Exception:
                pass
            # 2026-11-16 用户实锤「啥都没改到」：缓存直读绕过了括号剥离——旧档在这里再兜一道，
            # 剥完跟原档不一致就回写，desc 逐行剥（卖点块/正文里残留的参数原名括号）。
            _pt = [p for p in (_strip_meta_paren(x) for x in (res.get("points") or [])) if p]
            _dl = lambda t: "\n".join(_strip_meta_paren(x) for x in str(t or "").split("\n"))
            if _pt != res.get("points") or _t_changed:
                res["points"] = _pt
                res["desc_nat"] = _dl(res.get("desc_nat"))
                res["desc_rep"] = _dl(res.get("desc_rep"))
                try:
                    with io.open(cache, "w", encoding="utf-8") as f:
                        json.dump(res, f, ensure_ascii=False)
                except Exception:
                    pass
            return res
        except Exception:
            pass
    # 2026-12-11 用户令「全部都走聚水潭的」：文案素材同口径——绑定过聚水潭的机器
    # 先打聚水潭商品档案（参数/图一体，权威三围在里面），命中即整包接管，
    # 官网/欣盛/说明书站/中关村层全跳；没抓到就停下提示登录（同 kitset 唯一源闸，
    # 绝不静默换源退旧链——12-10 实锤：静默退说明书 → 权威三围丢了三格全空）。
    # 完全没绑定聚水潭的机器维持旧链（官网/说明书保底）。
    _jdata = None
    _jerr = None
    _is_bound = False
    try:
        import jsh as _cjsh
        _is_bound = _cjsh.bound()
        if _is_bound:
            if not _cjsh.logged_in():
                if not _cjsh.ensure_login(log):
                    raise _cjsh.JshAuthError("聚水潭等待人工绑定（窗口已打开）")
            _jinfo, _jimgs = _cjsh.gather(model, log)
            if _jinfo:
                _jdata = {'source': '聚水潭',
                          'brand': str(_jinfo.get('brand') or ''),
                          'pname': str(_jinfo.get('title') or model),
                          'price': '', 'url': '',
                          'groups': [("参数", list(_jinfo.get("props") or []))],
                          'sellpoints': [],
                          'imgs': [u for u, _t in (_jimgs or [])]}
                if _jinfo.get('cat'):
                    _jdata['cat'] = str(_jinfo['cat'])
                # 2026-12-11 用户令「读取他的详细图来写文案」：详情长图 OCR 素材
                # （gather 挂在 selling）直接当卖点原文喂 AI
                _jsp = [str(x).strip() for x in (_jinfo.get('selling') or []) if str(x).strip()]
                if _jsp:
                    _jdata['sellpoints'] = _jsp[:20]
                log("文案素材接管：聚水潭商品档案（参数 %d 条，图 %d 张）"
                    % (len(_jinfo.get("props") or []), len(_jdata['imgs'])))
    except Exception as _je:
        _jerr = _je
        log("文案聚水潭源没抓到：%s" % _je)
    if _jerr is not None and _is_bound:
        raise RuntimeError(
            "聚水潭是唯一商品源：文案素材没抓到（%s）——请先完成聚水潭登录"
            "（窗口已打开就输验证码点登录），按用户令不退官网/欣盛旧链" % _jerr)
    if _jdata is not None:
        data = _jdata
        log("按用户令跳过官网/欣盛/说明书站层（聚水潭为唯一商品源，文案素材）")
    elif kind == 'z':
        # 婷宝版配文专用老链（2026-11-23 用户令「宝是宝婷是婷」分家）：官网+欣盛，
        # v3.0.87 原版行为；宝三文案（l/s/x）走下面的官网→说明书新链，互不影响
        data = fetch_official(model, log)
        xs = fetch_xinsheng(model, log)
        if not data and not xs:
            log("官网+欣盛都没命中，AI 只按型号裸写（禁参数）")
            data = {'source': '无数据', 'brand': '', 'pname': model, 'price': '',
                    'url': '', 'groups': [], 'sellpoints': [], 'imgs': []}
        elif not data:
            data = xs
            xs = None
        elif xs and not str(data.get('price') or '').strip() and str(xs.get('price') or '').strip():
            data['price'] = xs['price']   # 官网没挂价 → 欣盛价兜底
        # 抓取链 0 参数时的补强顺序（2026-11-21）：① 海尔电子说明书站（纯接口秒级零成本）
        # → ② 欣盛详情长图视觉读参（~2 分钟）。都是真参数，AI 铁律不编造照旧。
        if not data.get('groups'):
            _hzy_rows = _hzy_params(model, log)
            if _hzy_rows:
                data['groups'] = [("参数", _hzy_rows)]
        if not data.get('groups'):
            _xs_pid = data.get('pid') or (xs or {}).get('pid')
            if _xs_pid:
                _xs_rows = _xs_img_params(model, {'pid': _xs_pid}, log)
                if _xs_rows:
                    data['groups'] = [("参数", _xs_rows)]
    else:
        # 2026-11-23 用户令（宝窗口新链）：参数=官网→说明书站两层；图=官网→说明书→
        # 欣盛→中关村四层；R2 图库/pubwork/必应/GLM/欣盛读参 全下线。
        # 官网优先（need_imgs=True：云端参数库命中也要打官网拿图）；
        # 说明书站恒打补缺（2026-11-24 用户令「官网数据跟说明书数据合并给AI」）。
        data = fetch_official(model, log, need_imgs=True)
        _book = None
        if not data:
            log("官网没命中，转说明书站兜底")
            data = {'source': '无数据', 'brand': '', 'pname': model, 'price': '',
                    'url': '', 'groups': [], 'sellpoints': [], 'imgs': []}
        # 2026-11-24 用户令「把官网的数据跟说明书的数据合并给AI」（见上）：恒打说明书站
        if True:
            _book = _book_fetch(model, log)
            if _book:
                # 参数：官网有的键不覆盖，缺的整组追加（官网优先，说明书补缺）
                # 2026-11-24 跨源键名归一：官网「总容积(L)」vs 说明书「总容积」字面不同
                # 但语义相同——比对时剥掉括号段再比，参数集不养语义重复行。
                _normk = lambda k: re.sub(r"[（(].*?[)）]", "", str(k)).replace(" ", "").strip()
                if _book.get('rows'):
                    if not data.get('groups'):
                        data['groups'] = [("参数", _book['rows'])]
                        if log:
                            log("参数全量来自说明书站：%d 条" % len(_book['rows']))
                    else:
                        _have = set()
                        for _g, kv in (data.get('groups') or []):
                            if isinstance(kv, (list, tuple)):
                                for k, _v in kv:
                                    _have.add(_normk(k))
                        _add = [(k, v) for k, v in _book['rows'] if _normk(k) not in _have]
                        if _add:
                            data['groups'].append(("参数", _add))
                            if log:
                                log("说明书补缺参数 %d 条" % len(_add))
                # 图：官网一张没有 → 说明书全量顶上；官网有图 → 只补尺寸线稿（官网详情页没有线稿）
                # 扫描版 PDF（scanned）例外：页面全是线稿/文字当不了主图，留给中关村层
                if (not (data.get('imgs') or []) and _book.get('imgs')
                        and not _book.get('scanned')):
                    data['imgs'] = [u for _n, u in _book['imgs']]
                    data['_book_imgs'] = True
                    if log:
                        log("官网无图，说明书图 %d 张顶上" % len(data['imgs']))
                elif _book.get('size_imgs'):
                    data['_book_size'] = [u for _n, u in _book['size_imgs']
                                          if u not in (data.get('imgs') or [])]
                    if log and data['_book_size']:
                        log("说明书补尺寸线稿 %d 张（追加在官网图之后）" % len(data['_book_size']))
                # 使用说明文字 → AI 素材
                if _book.get('manual'):
                    data['manual'] = _book['manual']
                # 官网整没命中时，品牌/品名用说明书口径兜底（树根 name=「型号说明书」）
                if data['source'] == '无数据':
                    data['source'] = '说明书'
                    data['url'] = _book.get('url') or ''
                    if _book.get('brand') and not data.get('brand'):
                        data['brand'] = _book['brand']
                    _bn = re.sub(r'说明书\s*$', '', str(_book.get('root') or '')).strip()
                    if _bn and norm_model(_bn) == norm_model(model):
                        data['pname'] = _bn
        # 图片兜底两层（2026-11-23 用户令「图片加一个中关村的，参数只抓说明书网站的」）：
        # 参数只走 官网→说明书（欣盛详情长图读参砍掉——一张 30 秒起步，是文案慢的大头）；
        # 欣盛/中关村只补图不补参，图全空才依次打。
        # 2026-11-23 补：扫描版 PDF 说明书整页渲染全是线稿/文字页，不算「有真机图」。
        _scanned_book = bool((_book or {}).get('scanned'))
        if not (data.get('imgs') or []) or _scanned_book:
            _xs = fetch_xinsheng(model, log)
            if _xs and (_xs.get('imgs') or []) and not (data.get('imgs') or []):
                data['imgs'] = list(_xs['imgs'])
                if log:
                    log("欣盛商城图 %d 张顶上" % len(data['imgs']))
            # 2026-12-09 用户令「怎么还有中关村的啊，不要其他的了」：
            # 中关村图兜底整段删除。文案链图源只走 聚水潭→官网→说明书→欣盛，
            # 中关村彻底不再碰（用户明确不要）。
            _xs = _xs or {}
            if data['source'] == '无数据' and _xs.get('pname'):
                data['source'] = '欣盛商城'
                data['pname'] = _xs['pname']
                data['price'] = str(_xs.get('price') or '')
    # 蓝底参数直给（2026-11-17 用户令「不是抓不到时才兜底，直接把蓝底 set.json 的
    # 真实参数给聚光，不要我去抓了」）：聚光文案的参数源固定为蓝底 set.json 快照——
    # 有就直接用（覆盖官网/欣盛抓来的），抓取链只补价格/图，不再决定参数有没有。
    # 质量闸口径跟蓝底一致：真参数（含不带数字的参数词）都算数，不凭空加严。
    _bp = _blue_params(model)
    if _bp:
        # 2026-11-24 用户令「把官网的数据跟说明书的数据合并给AI」：蓝底快照从「整体
        # 覆盖」降为「补缺」——上面官网 groups（改版页闸门修复后含能效等级等 24 条）
        # + 说明书补缺是最新真源；蓝底 set.json 只是上次蓝底抓取的老快照。覆盖会把
        # 官网新抓的能效等级/产品尺寸全丢掉（BCD-243WGHC2E7SW 实锤），改为只补
        # 官网+说明书合并集里没有的键（11-17 用户令「参数够用」的初衷照样保住）。
        _normk = lambda k: re.sub(r"[（(].*?[)）]", "", str(k)).replace(" ", "").strip()
        _have = set()
        for _g, kv in (data.get('groups') or []):
            if isinstance(kv, (list, tuple)):
                for k, _v in kv:
                    _have.add(_normk(k))
        _add = [(k, v) for k, v in _bp if _normk(k) not in _have]
        if _add:
            data['groups'].append(("参数", _add))
            if log:
                log("蓝底快照补缺参数 %d 条（官网+说明书合并集之外）" % len(_add))
        elif log:
            log("蓝底快照无新增键（官网+说明书合并集已覆盖），不覆盖")
    # 品类补强（2026-11-17 HRF-H57SSEDU1 实锤「家用热水器/电器」）：info.json 的 cat
    # 常是「电器」废词，蓝底 set.json 的 cfg.cat 是抓取链认过的正经品类——直接喂文案，
    # 标题品类词跟蓝底口径一致。
    try:
        _cfg = (_load_setjson_cfg(model) or {})
        _cat = (_cfg.get('cat') or '').strip()
        if _cat and _cat != '电器' and (data.get('cat') or '') in ('', '电器', '家电'):
            data['cat'] = _cat
            data['pname'] = data.get('pname') or ((_cfg.get('brand') or '') + _cat)
            if log:
                log("品类补强：文案品类用蓝底口径「%s」" % _cat)
        # 品牌补强（2026-11-20 kind=l 缓存标题出现占位词「品牌」实锤）：leader 这类
        # 官网抓不到品牌的机器，标题里绝不让「品牌」两个字占位——用蓝底 cfg.brand 兜底。
        if not str(data.get('brand') or '').strip():
            _bd = (_cfg.get('brand') or '').strip()
            if _bd:
                data['brand'] = _bd
                if log:
                    log("品牌补强：文案品牌用蓝底口径「%s」" % _bd)
        # 裸型号 pname 升级（2026-11-22 CWC16-B07BK 实锤）：官网/欣盛全无数据的型号
        # pname 只剩裸型号，AI 拿不到品类语境瞎猜出「家用热水器」标题。蓝底 set.json
        # 顶层 name（品类自愈后=品牌+品类+型号）是权威：带品类词且含型号才升级。
        # 顺手把蓝底真卖点（品类自愈后的容量/双子抽屉等）喂给 AI 当料——无数据型号
        # sellpoints 是空的，不喂 AI 就没东西可写。
        _CATW = ('洗碗机', '冰箱', '洗衣机', '热水器', '空调', '电视', '油烟机',
                 '燃气灶', '消毒柜', '蒸箱', '烤箱', '微蒸烤', '酒柜', '冷柜',
                 '净水', '茶吧机', '饮水机')
        try:
            import kitset as _ks2
            _sj = (json.load(io.open(os.path.join(
                _ks2.model_dir(_resolve_model(model)), "set.json"),
                encoding="utf-8")) or {})
        except Exception:
            _sj = {}
        _sjname = str(_sj.get('name') or '').strip()
        _pn = str(data.get('pname') or '').strip()
        if (_sjname and nm in _sjname
                and any(w in _sjname for w in _CATW)
                and not any(w in _pn for w in _CATW)):
            data['pname'] = _sjname
            if log:
                log("pname 升级：裸型号 → 蓝底口径「%s」" % _sjname)
        if not (data.get('sellpoints') or []):
            _bpts = [p for p in (_sj.get('points') or []) if p and str(p).strip()]
            if _bpts:
                data['sellpoints'] = _bpts
                data['_blue_pts'] = _bpts
                if log:
                    log("卖点喂料：文案卖点用蓝底 set.json 的 %d 条真卖点" % len(_bpts))
    except Exception:
        pass
    # 价格统一整数显示：抓来的 "1649.0" 直接进标题会带小数尾巴（2026-10-12 实锤）
    _pr = str(data.get('price') or '').strip()
    try:
        _f = float(_pr)
        data['price'] = str(int(_f)) if _f == int(_f) else str(round(_f, 2))
    except ValueError:
        pass
    # 2026-11-20 用户令「全部按参数来弄，改排版即可」：文案三（kind=x）不再单独让
    # AI 另写一套（参数就那几条，写出来还是大同小异），直接复用聚光（kind=l）同一份
    # 参数事实做排版级变换——开头换装 + 分句轮换（A，B，C→B，C，A）+ 顺序轮换，
    # 标题倒序重排。事实同一份、措辞和排版必异。
    ai = None
    _x_layout = False
    _lsrc = None
    if kk == 'x':
        # 2026-12-03 用户令「三个文案写的都一样的手法，改一改」：改排版老令（2026-11-20）
        # 降级为兜底——文案三恢复 AI 直出（STYLE3_X 卖家干货体+禁复用清单都在）。
        # AI 出不来合格句式（<3 条），或出来的一半以上跟聚光换皮撞车（剥型号/品牌后
        # 连续 7 字重合），才落回排版级变换保底。
        _lsrc = _load_kind_cache(model, 'l')
        ai = glm_copy(model, kk, data, log)
        _xpts = [p for p in (ai.get('points') or []) if isinstance(p, str)]
        _lp = [p for p in ((_lsrc or {}).get('points') or []) if isinstance(p, str)]
        _ok_x = len(_xpts) >= 3
        if _ok_x and _lp:
            _brand_x = str(data.get('brand') or '').strip()
            # 2026-12-04 CS34B2U1 实锤：any() 包了裸 bool 必 TypeError——l 缓存一存在
            # 文案三整列炸（后台线程吞异常，界面只见空白列）。_is_dup_line 本身就是
            # 「p 与 l 列任一行换皮撞车」的判定，直接当布尔用。
            _dupn = sum(1 for p in _xpts
                        if _is_dup_line(p, _lp, model, _brand_x))
        if _ok_x and _lp and _dupn > len(_xpts) // 2:
            _ok_x = False
            if log:
                log("文案三 AI 直出过半与聚光换皮撞车（%d/%d），落回排版变换" % (_dupn, len(_xpts)))
        if _ok_x:
            if log:
                log("文案三恢复 AI 直出（卖家干货体）：%d 条卖点" % len(_xpts))
        elif _lsrc and (_lsrc.get('points') or _lsrc.get('titles')):

            def _layout(p):
                q = _reword_opener(p)
                parts = [x.strip() for x in re.split(r"[，,]", q) if x.strip()]
                if len(parts) >= 3:
                    q = "，".join(parts[1:] + parts[:1])
                return q

            _px = [_layout(p) for p in _lp]
            if len(_px) >= 3:
                _px = _px[2:] + _px[:2]
            ai = {'titles': list((_lsrc.get('titles') or [])[::-1]), 'points': _px}
            _x_layout = True
            if log:
                log("文案三兜底：复用聚光参数事实，换装+分句轮换+顺序轮换")
    if ai is None:
        ai = glm_copy(model, kk, data, log)
    # 2026-12-01 用户令「三个标题一定要有品牌，型号」：所有文案列（含文案三复用
    # 聚光缓存那条路）出口统一过闸——缺型号毙、缺品牌补。
    ai['titles'] = _fix_titles(ai.get('titles'),
                               str(data.get('brand') or '').strip(),
                               model, log=log, tag='[%s]' % kk)
    mdir = os.path.join(copy_root(), nm)
    if kind == 'z':
        # 图片合并（婷老链 v3.0.87 原版）：官网图在前、欣盛图在后，URL 去重后全部落盘
        pairs, _seen = [], set()
        for u in (data.get('imgs') or []):
            if u and u not in _seen:
                _seen.add(u)
                pairs.append((u, '官网'))
        if xs:
            for u in (xs.get('imgs') or []):
                if u and u not in _seen:
                    _seen.add(u)
                    pairs.append((u, '欣盛'))
        images = dl_images(pairs, mdir, log)
    else:
        # 图片合并（2026-11-23 新链）：官网图在前；官网无图时说明书图顶上（标签「说明书」）；
        # 官网有图时把说明书的尺寸线稿追加在尾部（官网详情页没有线稿，用户令「尺寸图也在说明书找」）
        pairs, _seen = [], set()
        _pair_src = '说明书' if data.get('_book_imgs') else '官网'
        for u in (data.get('imgs') or []):
            if u and u not in _seen:
                _seen.add(u)
                pairs.append((u, _pair_src))
        for u in (data.get('_book_size') or []):
            if u and u not in _seen:
                _seen.add(u)
                pairs.append((u, '说明书'))
        images = dl_images(pairs, mdir, log)
    # 2026-10-24 用户令：0_主图_卖点拼版.jpg 所有的都不用做，自动合成已停
    # 卖点：AI 从真实参数提炼的加厚条优先（2026-10-13 用户定稿，官网 sellpoint 是
    # 「智能生活新选择」类空洞口号不要）；AI 全被剔才拿官网卖点兜底
    pts = ai['points'][:15] or [p for p in (data.get('sellpoints') or []) if p][:15]
    # 2026-11-16 用户令「括号里面的加进去了干什么呢」：剥掉「（洗涤容量12kg）」这类
    # 参数原名括号标注（prompt 侧已禁写，这里对缓存/旧档再兜一道），剥空的整条丢掉。
    pts = [p for p in (_strip_meta_paren(x) for x in pts) if p]
    # 2026-11-14 用户令「聚光的卖点尽量不要跟蓝底的写的一样，也是在5条以下，不能超过五条」：
    # 先跟蓝底 set.json 的卖点去重（整句/首段归一比对，换皮重复也拦），再统一砍到 ≤5 条；
    # 卖点 tab、描述里的 ·卖点 块、一键复制全吃这份，口径一致。
    # 2026-11-14 用户令「640*420*390mm 横式壁挂节省空间算什么卖点」：尺寸/外形类
    # 兜底再扫一遍（AI 闸在 _verify，这条兜官网 sellpoints 直通的漏网）。
    # 2026-12-02 例外（用户令「科科都读取到尺寸了怎么东星斑读取不到」）：三围与
    # 蓝底链 OCR 真尺寸（data['dims']，set.json cfg）完全对上的行放行。
    _pts0 = _dedupe_vs_blue(pts, _blue_points(model), cap=5)
    pts = [p for p in _pts0 if (not _is_size_line(p) or _real_dims_in(p, (data or {}).get('dims')))
           and "每抽屉" not in p
           and not any(w in p for w in NO_WORDS) and not any(w in p for w in SCEN_WORDS)]
    # 2026-11-22 无数据型号保底（CWC16-B07BK 实锤「东星斑都没有数据了」）：全网零参数
    # 型号 AI 只有蓝底几条真卖点当料，质量闸/两列去重剔完只剩 1 条——蓝底喂料在
    # 3 条以下时换装补回（_reword_opener 换开头，不跟蓝底整句一样，11-14 两列
    # 不同口径照守），凑够卖点条数优先。
    if len(pts) < 3 and data.get('_blue_pts'):
        for _bp in data['_blue_pts']:
            if len(pts) >= 5:
                break
            _bp2 = _reword_opener(_bp)
            _k2 = _bp2.split("，")[0]
            # 首段撞头也算双胞胎（16套大容量×2 实锤）：开头规格句一样的不补
            if _bp2 and not any((_x in p or p in _x) for p in pts for _x in (_bp, _bp2)) \
                    and not any(p.split("，")[0] in _k2 or _k2 in p.split("，")[0]
                                for p in pts) \
                    and not _is_size_line(_bp2) \
                    and not any(w in _bp2 for w in NO_WORDS + SCEN_WORDS):
                pts.append(_bp2)
        if log and len(pts) >= 3:
            log("无数据型号卖点保底：蓝底喂料换装补到 %d 条" % len(pts))
    # 2026-12-02 锚点级硬过滤（先于文字撞车过滤）：东星斑（l）卖点把蓝底/科科已用
    # 的「数字+单位」参数事实换皮复读 → 整条扔（模型 8套/920W/水效2级 全撞实锤）；
    # 剔完不足 3 条才保留原序（条数优先）。
    if kk == 'l' and not _x_layout:
        _ua0 = set()
        for _ol in (_blue_points(model) or []):
            _ua0 |= _line_anchors(_ol, model)
        if _ua0:
            _ak2 = [p for p in pts if not (_line_anchors(p, model) & _ua0)]
            if len(_ak2) >= 3 and len(_ak2) < len(pts):
                if log:
                    log("换皮参数撞车剔除 %d 条（锚点已被科科/蓝底用掉）" % (len(pts) - len(_ak2)))
                pts = _ak2
    # 2026-11-20 三列撞车治理：AI 写完再硬过滤一遍——跟其他列/蓝底连续 7 字撞车的
    # 换皮句整条扔；剔完不足 3 条就回退（条数优先，撞车靠 prompt 禁复用清单压）。
    _oth2 = _other_copy_lines(model, kk) + (_blue_points(model) or [])
    if _oth2 and not _x_layout:
        _bd0 = str(data.get('brand') or '')
        _kept, _rw = [], 0
        for _p in pts:
            if _is_dup_line(_p, _oth2, model, _bd0):
                _p2 = _reword_opener(_p)
                if not _is_dup_line(_p2, _oth2, model, _bd0):
                    _kept.append(_p2)
                    _rw += 1
                # 换装后还撞 → 整条扔
                continue
            _kept.append(_p)
        if _rw and log:
            log("撞车卖点开头换装 %d 条（同开头规格句换说法）" % _rw)
        if len(_kept) >= 3:
            if len(_kept) < len(pts) and log:
                log("跟其他列撞车的卖点剔掉 %d 条（连续7字换皮比对）" % (len(pts) - len(_kept)))
            pts = _kept
        elif log:
            log("撞车卖点剔完只剩 %d 条，保留原序 %d 条（禁复用清单兜底）" % (len(_kept), len(pts)))
    res = {"ok": True, "cached": False, "model": model, "kind": kk,
           "source": data['source'], "source_url": data['url'],
           "pname": data['pname'], "price": data['price'],
           "titles": ai['titles'], "points": pts,
           "desc_nat": build_desc(model, kk, data, pts, 'nat'),
           "desc_rep": build_desc(model, kk, data, pts, 'rep'),
           "xhs": ai.get('xhs') or [],
           "images": images}
    try:
        with io.open(cache, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False)
    except Exception:
        pass
    return res


# ------------------------------------------------ AI 润色/自检（2026-10-13 对齐闲鱼配文pro）
POLISH_TITLES_PROMPT = """你是闲鱼标题润色师。下面是同一型号的三条备选标题，请在不改变事实的前提下重写润色：
- 只能使用原标题和【真实数据】里出现的参数/数字，禁止编造
- 每条≤30字、分段式（段与段之间一个空格）、不带价格、不带emoji、不带#话题
- 三条开头语序必须各不同；保留型号全码和成色词（{kk_rule}）
- 比原标题更顺口、更有点击欲
输出纯 JSON（不要 markdown）：{{"titles":["","",""]}}

【真实数据】
{facts}

【原标题】
{orig}"""

POLISH_DESC_PROMPT = """你是闲鱼商品描述润色师。请润色下面这段商品描述：
- 只能使用描述原文和【真实数据】里出现的参数/数字，禁止编造任何新参数新数字
- 保留原有版式（【产品名】行、·卖点条目、【参数】【官网价】【交易】、结尾话术、可发货地区都保留）
- 卖点条目可以改写得更顺口更打动人，但条数不许减少
- 不加 emoji，不加 #话题
只输出润色后的完整描述正文，不要任何解释。

【真实数据】
{facts}

【原描述】
{orig}"""

REWRITE_DESC_PROMPT = """你是闲鱼商品描述写手。把下面这段商品描述**推倒重写**——换一套完全不同的结构和写法，开场白、卖点措辞、段落顺序、结尾话术都要换新写法，跟原文差异越大越好，不要照抄原句：
- 只能使用描述原文和【真实数据】里出现的参数/数字，禁止编造任何新参数新数字
- 必须保留的要素（一个都不能少）：【产品名】行（型号全码保留）、·卖点条目（条数不许减少）、【参数】行、【官网价】行、【交易】行、结尾话术、可发货地区行
- 仍然分段式排版、一话一行、每段之间空一行
- 成色词口径：{kk_rule}
- 不加 emoji，不加 #话题，不出现「最好/第一/顶级」等极限词
只输出重写后的完整描述正文，不要任何解释。

【真实数据】
{facts}

【原描述】
{orig}"""

QA_PROMPT = """你是闲鱼文案审核员。对下面的文案做合规自检，逐条挑毛病：
1) 成色口径：{kk_rule}
2) 标题/卖点条目里不许出现人民币价格（如「1899元」「售价」字样）；型号、容量、尺寸这类参数数字不算价格
3) 数字必须能在【真实数据】里找到（防编造）
4) 不许出现「最好」「第一」「顶级」「国家级」「极致」等广告法极限词
5) 不许空话套话（如「智能生活新选择」「品质生活从XX开始」）
只挑真实存在的问题，没问题不要硬挑。输出纯 JSON（不要 markdown）：
{{"issues":[{{"where":"标题A","level":"高","note":"问题一句话说明"}}]}}

【真实数据】
{facts}

【待检文案】
{orig}"""

_AD_LIMIT = re.compile(r'最好|最佳|最强|最优|第一|顶级|国家级|世界级|极致|百分百|100%|全网最|销量第一')


def _cache_path(model, kind):
    nm = _safe_dir(norm_model(model) or model)
    return os.path.join(copy_root(), "%s_%s_v4.json" % (nm, _kk(kind)))


def _load_cache(model, kind):
    try:
        with io.open(_cache_path(model, kind), encoding="utf-8") as f:
            d = json.load(f)
        return d if d.get("ok") else None
    except Exception:
        return None


def _save_cache(model, kind, d):
    try:
        with io.open(_cache_path(model, kind), "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def _facts_of(model, kind):
    """润色/自检用的真实数据：从缓存描述反推不够全，直接重抓一次官网（快，秒级）"""
    d = fetch_official(model, lambda s: None)
    return _facts_text(d or {'pname': model, 'groups': [], 'sellpoints': []}, model) or ("型号: " + model)


def polish(model, kind, target, text, log=None, mode='polish'):
    """AI 润色：target='titles'（重写三选一）| 'desc'（润色描述正文）。带防编造校验。"""
    log = log or (lambda s: None)
    kk = _kk(kind)
    facts = _facts_of(model, kk)
    nums_set = set(NUM_RE.findall(norm_model(model)))
    fl = [float(x) for x in NUM_RE.findall(facts)]

    def ok_nums(line):
        for n in NUM_RE.findall(line):
            if n in facts or n in nums_set:
                continue
            try:
                if float(n) in fl:
                    continue
            except ValueError:
                pass
            return False
        return True

    if target == 'titles':
        cache_d = _load_cache(model, kk)
        orig = "\n".join((cache_d.get('titles') if cache_d else []) or []) or str(text or '')
        kk_rule = ('成色词必须用「全新机」，绝不许出现「样机/全新原封」字样' if kk != 's'
                   else '成色词必须用「展示样机/功能完好」，绝不许出现「全新」字样')
        raw = _chat(POLISH_TITLES_PROMPT.format(kk_rule=kk_rule, facts=facts, orig=orig))
        m = re.search(r'\{.*\}', raw, re.S)
        titles = [t.strip() for t in (json.loads(m.group(0)).get('titles') or [])
                  if isinstance(t, str) and t.strip()][:3]
        titles = [re.sub(r'(\d)\.0+(?=[^\d]|$)', r'\1', t) for t in titles]
        good = [t for t in titles if ok_nums(t) and not _AD_LIMIT.search(t)]
        # 2026-12-01 用户令「三个标题一定要有品牌，型号」：润色重写也不许丢品牌/型号
        try:
            _bd = str((_load_setjson_cfg(model) or {}).get('brand') or '').strip()
        except Exception:
            _bd = ''
        good = _fix_titles(good, _bd, model, log=log, tag='[润色]')
        if cache_d and good:
            cache_d['titles'] = good
            _save_cache(model, kk, cache_d)
        return {"ok": True, "titles": good, "dropped": len(titles) - len(good)}
    # desc：正文直出，只做数字防编造校验（不合规段落回退原文）
    kk_rule = ('成色词必须用「全新机」，绝不许出现「样机/全新原封」字样' if kk != 's'
               else '成色词必须用「展示样机/功能完好」，绝不许出现「全新」字样')
    _dprompt = REWRITE_DESC_PROMPT if mode == 'rewrite' else POLISH_DESC_PROMPT
    new = _chat(_dprompt.format(facts=facts, kk_rule=kk_rule, orig=str(text or ''))).strip()
    new = re.sub(r'^```[a-z]*\s*|\s*```$', '', new).strip()
    # 数字防编造：逐行校验。润色版=带未知数字的行回退原文对应行（行对行）；
    # 重写版=结构全换行对不上，带未知数字的行直接剔除。
    if text and mode != 'rewrite':
        old_lines = str(text).split('\n')
        out = []
        for i, ln in enumerate(new.split('\n')):
            if ln.strip() and not ok_nums(ln) and i < len(old_lines) and ok_nums(old_lines[i]):
                out.append(old_lines[i])
            else:
                out.append(ln)
        new = '\n'.join(out)
    elif mode == 'rewrite':
        bad = [ln for ln in new.split('\n') if ln.strip() and not ok_nums(ln)]
        if len(bad) > 3:
            return {"ok": False, "msg": "重写失败：AI 编了 %d 处未知数字，防编造校验整版拒收，再试一次" % len(bad)}
        new = '\n'.join(ln for ln in new.split('\n') if not (ln.strip() and not ok_nums(ln)))
        if not new.strip():
            return {"ok": False, "msg": "重写失败：全被防编造校验剔除，再试一次"}
    return {"ok": True, "desc": new}


def qa_copy(model, kind, text, log=None):
    """AI 自检：对标题+卖点+描述整体挑毛病，另附广告法极限词本地硬扫。"""
    log = log or (lambda s: None)
    kk = _kk(kind)
    facts = _facts_of(model, kk)
    kk_rule = ('这是正品全新机——文案里必须用「全新机」，绝不许出现「展示样机/样机」字样' if kk != 's'
               else '这是展示样机——文案里必须用「展示样机」，绝不许出现「全新机/全新」字样')
    issues = []
    # 本地硬扫：极限词 + 成色词冲突（不花钱不卡顿，必出）
    for i, ln in enumerate(str(text or '').split('\n')):
        if not ln.strip():
            continue
        mm = _AD_LIMIT.search(ln)
        if mm:
            issues.append({"where": "第%d行" % (i + 1), "level": "高",
                           "note": "广告法极限词「%s」，闲鱼被投诉风险" % mm.group(0)})
        if kk != 's' and re.search(r'样机', ln):
            issues.append({"where": "第%d行" % (i + 1), "level": "高",
                           "note": "正品机文案出现「样机」字样，成色口径冲突"})
        if kk == 's' and re.search(r'全新机|全新原封|全新未拆封', ln):
            issues.append({"where": "第%d行" % (i + 1), "level": "高",
                           "note": "样机文案出现「全新」字样，成色口径冲突"})
    # GLM 语义自检
    try:
        raw = _chat(QA_PROMPT.format(kk_rule=kk_rule, facts=facts, orig=str(text or '')))
        m = re.search(r'\{.*\}', raw, re.S)
        for it in (json.loads(m.group(0)).get('issues') or []):
            if isinstance(it, dict) and it.get('note'):
                issues.append({"where": str(it.get('where') or '?'), "level": str(it.get('level') or '中'),
                               "note": str(it['note'])})
    except Exception as e:
        log("AI 自检失败（本地扫描结果仍有效）：%s" % e)
    return {"ok": True, "issues": issues}


def enrich(model, kind, force, style="", log=None):
    """生成+peiwen后处理（2026-10-25 从 api_get /api/copy try 块原样搬入，零逻辑变化）。
    Mac WKWebView fetch ~60s 超时对策：生成走 jobman 后台线程，本函数可被线程调用。"""
    log = log or (lambda s: None)
    res = generate(model, kind, force, log=log)
    if _kk(kind) == 'x':
        # 第三种文案（2026-11-17 文案三列）：不走 peiwen 覆盖——标题/描述必须跟
        # 聚光款错开，让 AI 按家庭贴心风直出；括号剥离 generate 里已兜过。
        return res
    _info = None
    try:
        import pubwork as _pw
        import pei_core as _pc
        _info = _pw.load_info(model)
        # 2026-11-23 用户令「参数只抓说明书网站的」+「文案写的慢」：宝链（l/s/x）只
        # 复用本地 peiwork 缓存，绝不起 pubwork 网络爬取链（新爬虫→必应旧检索→兴达——
        # C8U12G3 实锤旧检索一卡 480+ 秒，就是文案慢的元凶）。本地缓存没有就用
        # generate() 自产结果（官网→说明书口径）；婷宝版（kind=z）老链照旧。
        if kind == 'z' and (not _info or not (_info.get("props") or [])):
            try:
                _info = _pw.work(model, prog=lambda p, m: log(m))
            except Exception as _we:
                log("peiwen 抓取链未命中（%s），用内置算法" % _we)
                _info = None
        if _info and (_info.get("props") or []):
            # 2026-11-17 用户令「质量闸跟蓝底一样」：peiwen 信息里的「暂无数据/无/-」
            # 脏行先清掉再喂标题/描述（HL732EH 实锤标题出「家用暂无数据」），
            # 口径与 copywriter._blue_params 一致——真参数才算数。
            _cp = [p for p in _info["props"]
                   if isinstance(p, (list, tuple)) and len(p) == 2
                   and str(p[0] or '').strip()
                   and str(p[1]).strip() not in ("暂无数据", "暂无", "无", "-", "/", "不支持")]
            if _cp:
                _info["props"] = _cp
            # 品类纠偏（2026-11-17 HRF-H57SSEDU1 实锤「571L风冷无霜电器」）：peiwen
            # info 的 cat 常是「电器」废词且 title 只有裸型号认不回来，蓝底 set.json
            # 的 cfg.cat 是权威口径，直接纠。
            try:
                _bc = (_load_setjson_cfg(model) or {}).get('cat')
                if _bc and str(_bc).strip() not in ('', '电器', '家电') \
                        and str(_info.get('cat') or '').strip() in ('', '电器', '家电'):
                    _info['cat'] = str(_bc).strip()
            except Exception:
                pass
            _pts = [str(x).strip() for x in (res.get("points") or [])
                    if str(x).strip()][:6]
            res["points"] = [str(x).strip() for x in (res.get("points") or [])
                             if str(x).strip()][:6]
            res["titles"] = _pc.titles(_info)
            res["desc_nat"] = _pc.desc_text(_info, "N", _pts or None)
            res["desc_rep"] = _pc.desc_text(_info, "B", _pts or None)
            res["desc_src"] = "peiwen"
            res["brand"] = str(_info.get("brand") or "").strip()
    except Exception:
        pass
    if style == "v2":
        try:
            _kk2 = _kk(kind)
            if _info and (_info.get("props") or []):
                res["titles"] = _pc.titles_v2(_info, _kk2)
                _v2p = [str(x).strip() for x in (res.get("points") or [])
                        if str(x).strip()][:6]
                _dv2 = _pc.desc_v2(_info, _kk2, _v2p or None)
            else:
                from normalize import norm_model as _nm2
                _pn = str(res.get("pname") or "")
                _brand = ""
                for _b in ("卡萨帝", "统帅", "Leader", "海尔"):
                    if _b in _pn:
                        _brand = _b
                        break
                _fi = {"brand": _brand or "海尔",
                       "model": _nm2(res.get("model") or "") or str(res.get("model") or ""),
                       "title": _pn, "props": [], "cat": ""}
                res["titles"] = _pc.titles_v2(_fi, _kk2)
                _v2p = [str(x).strip() for x in (res.get("points") or [])
                        if str(x).strip()][:6]
                _dv2 = _pc.desc_v2(_fi, _kk2, _v2p or None)
            res["desc_nat"] = _dv2
            res["desc_rep"] = _dv2
            res["copy_style"] = "v2"
        except Exception:
            pass
    return res
