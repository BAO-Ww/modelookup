# -*- coding: utf-8 -*-
"""kitset.py — 蓝底套图（2026-10-21 用户定稿，完全独立的第三样东西）
跟「写文案」(api_get /copy) 和婷宝「配图」(tbyp) 零关系、零共用窗口。
能力 = kit_set_demo/_make_set.py 的渲染链原样搬入（用户手搓定稿的版式）：
  四张 1080×1080：①主图(两颗蓝胶囊+底部卖点行) ②核心参数 ③官方卖点2×2 ④产品尺寸
规矩（preview.html 规矩栏）：图上无价格；首句两颗胶囊=品牌+品类+容量 / 特点+型号；
标题三档=全新未拆/样机清仓/特价处理（品牌+卖点+型号）；文案=卖点一话一行+售后一句。
数据：参数/机图复用现有抓取链（pubwork 爬虫 → 官网三站 → 欣盛），AI 不参与首版。
"""
import colorsys
import glob
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.parse
from collections import Counter

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageChops

from copywriter import copy_root, fetch_official, fetch_xinsheng, fetch, _hzy_params, _xs_img_params, _book_fetch, _polite_wait
from normalize import norm_model
from renderlock import serialized
import paths
import wm_paper
import pei_core
from net import urlopen_ssl

if os.name == "nt":
    F_LIGHT = r"C:\Windows\Fonts\msyhl.ttc"
    F_REG = r"C:\Windows\Fonts\msyh.ttc"
    F_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"
else:
    # macOS（2026-10-25 实锤：硬编码 C:\Windows\Fonts 在 Mac 上第一行就炸）
    # 2026-12-04 用户铁律「所有用到的字体都用微软雅黑」：所有出图（蓝底/聚光/参数/
    # 卖点/尺寸/说明书贴图）统一微软雅黑——assets 内置 msyh.ttc（随包分发），
    # 本机字体目录兜底，最后才退 STHeiti（雅黑实在不在场也不至于崩）。
    def _msyh_font(*names):
        _cands = []
        for _n in names:
            try:
                _cands.append(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                           "assets", "fonts", _n))
            except Exception:
                pass
            try:
                _cands.append(paths.rp(os.path.join("fonts", _n)))     # 打包版 _MEIPASS/assets/fonts
            except Exception:
                pass
            _cands.append(os.path.join(os.path.expanduser("~"), "Library", "Fonts", _n))
            _cands.append(os.path.join("/Library", "Fonts", _n))
        for _c in _cands:
            try:
                if _c and os.path.isfile(_c):
                    return _c
            except Exception:
                pass
        return None
    F_REG = _msyh_font("msyh.ttc") or "/System/Library/Fonts/STHeiti Medium.ttc"
    F_BOLD = _msyh_font("msyhbd.ttc") or F_REG
    F_LIGHT = _msyh_font("msyhl.ttc") or F_REG
BLUE = (46, 107, 230)
PURPLE = (124, 58, 237)   # 白字·紫底白字（2026-11-03 配文入口复制蓝底，不动本家蓝底）
INK = (28, 30, 34)
GRAY = (138, 142, 150)
LGRAY = (196, 200, 206)
LINE = (236, 238, 240)
PILL_BG = (233, 241, 253)
PILL_FG = (24, 74, 160)

_SKIP_KEYS = ("箱门结构", "面板材质", "控温方式", "额定电压", "额定频率",
              "搁物架", "果菜盒", "变温抽屉", "瓶座", "冷冻抽屉", "速冷速冻",
              "童锁", "包装尺寸", "上市时间", "型号", "毛重", "净重")


def kit_root():
    # 2026-10-31 存储根统一：跟图片总根走（打包版 = exe 目录\图片库\kitset，
    # settings.json 设了 data_root → data_root/kitset），不再钉死在 work_dir
    import paths
    return os.path.join(paths.data_base(), "kitset")


def model_dir(model):
    nm = norm_model(model) or re.sub(r"\s+", "", model)
    d = os.path.join(kit_root(), nm)
    _migrate_once(d)
    return d


# 2026-10-31 目录重组（用户令）：聚光文件夹去「AI6张_」前缀就叫「聚光」；
# 蓝底四张进独立 蓝底\ 文件夹（不再裸放在型号根目录）；
# 下载的候选图按来源进 官网/欣盛/中关村/其他 子文件夹
SPOT_SUB = "聚光"
BLUE_SUB = "蓝底"
_SRC_TAG_DIRS = ("官网", "说明书", "欣盛", "中关村", "其他")
_MIG_OK = set()


def _migrate_once(mdir):
    """老目录一次性整理（marker 文件幂等）：AI6张_聚光→聚光、img_N.jpg→蓝底\、
    根目录散落的下载候选 src_N/trans_fallback → 其他\。绝不碰 product/sizeimg/info/set。"""
    if not mdir or mdir in _MIG_OK:
        return
    try:
        if not os.path.isdir(mdir):
            _MIG_OK.add(mdir)
            return
        mark = os.path.join(mdir, ".migrated_20261031")
        if os.path.isfile(mark):
            _MIG_OK.add(mdir)
            return
        n = 0
        old_sp = os.path.join(mdir, "AI6张_聚光")
        new_sp = os.path.join(mdir, SPOT_SUB)
        if os.path.isdir(old_sp) and not os.path.isdir(new_sp):
            os.rename(old_sp, new_sp)
            n += 1
        elif os.path.isdir(old_sp) and os.path.isdir(new_sp) and not os.listdir(new_sp):
            os.rmdir(new_sp)
            os.rename(old_sp, new_sp)
            n += 1
        bd = os.path.join(mdir, BLUE_SUB)
        for f in ("img_1.jpg", "img_2.jpg", "img_3.jpg", "img_4.jpg"):
            p = os.path.join(mdir, f)
            if os.path.isfile(p):
                os.makedirs(bd, exist_ok=True)
                os.rename(p, os.path.join(bd, f))
                n += 1
        otd = os.path.join(mdir, "其他")
        for p in glob.glob(os.path.join(mdir, "src_*.jpg")) + \
                 glob.glob(os.path.join(mdir, "src_*.png")) + \
                 [os.path.join(mdir, "trans_fallback.png")]:
            if os.path.isfile(p):
                os.makedirs(otd, exist_ok=True)
                os.rename(p, os.path.join(otd, os.path.basename(p)))
                n += 1
        with io.open(mark, "w", encoding="utf-8") as f:
            f.write("2026-10-31 目录重组\n")
        _MIG_OK.add(mdir)
        if n:
            try:
                import jobman
                jobman.prog("kitset:migrate", "目录整理 %s：%d 项归位" % (os.path.basename(mdir), n))
            except Exception:
                pass
    except Exception:
        _MIG_OK.add(mdir)   # 迁移失败别把整个型号目录拖死，下次再试


def _font(p, s):
    return ImageFont.truetype(p, s)


def _brand_logo(cfg, white=False, h=34, max_w=200, ting=False):
    """白字套图品牌 logo（2026-11-03 用户令「左上角用对应品牌的 logo」）：
    海尔/卡萨帝/统帅各一张透明底 PNG（app/assets/logos/），white=True 取白色变体
    （深蓝横幅上用）。返回 RGBA 或 None（非三品牌/文件缺失时 None，调用方退回文字）。
    宽度不超 max_w（卡萨帝字标很扁，按宽反缩）。
    ting=True（2026-11-27 用户令「婷的logo重新找一个，不能跟宝一样」→ 同日改口
    「海尔logo就用一样的吧」）：卡萨帝=官方蓝徽章版、统帅=黑徽章版
    （assets/logos/ *_ting_*.png）；海尔不分家直接用宝号同款（haier_ting_* 不再取）；
    缺文件回退普通版。"""
    b = str(cfg.get("brand") or "").strip()
    key = {"海尔": "haier", "卡萨帝": "casarte", "统帅": "leader", "Leader": "leader",
           "LEADER": "leader"}.get(b) or ("leader" if "leader" in b.lower() else None)
    if not key:
        return None
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(base, "assets", "logos", "%s_%s.png" % (key, "white" if white else "dark"))
    if ting and key != "haier":
        _tp = os.path.join(base, "assets", "logos", "%s_ting_%s.png"
                           % (key, "white" if white else "dark"))
        if os.path.isfile(_tp):
            p = _tp
    if not os.path.isfile(p):
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "logos",
                         "%s_%s.png" % (key, "white" if white else "dark"))
        if not os.path.isfile(p):
            return None
    try:
        im = Image.open(p).convert("RGBA")
        w = im.width * h / float(im.height)
        if w > max_w:
            h = int(max_w * im.height / im.width)
        else:
            h = int(h)
        return im.resize((max(1, int(w)) if w <= max_w else max_w, max(1, h)), Image.LANCZOS)
    except Exception:
        return None


def _paste_logo(d, C, cfg, xy, white=False, h=34, max_w=200, ting=False):
    """左上角贴品牌 logo，返回贴图宽度（0=没贴，调用方退回原文字排版）。
    ting=True 贴婷号专属 logo（_brand_logo 同参）。"""
    im = _brand_logo(cfg, white=white, h=h, max_w=max_w, ting=ting)
    if im is None:
        return 0
    x, y = xy
    C.paste(im, (int(x), int(y - im.height / 2.0)), im)
    return im.width


def _tw(d, s, f):
    b = d.textbbox((0, 0), s, font=f)
    return b[2] - b[0]


def _wrap(d, s, f, maxw):
    """按像素宽折行（卖点卡文字用）。"""
    line, out = "", []
    for ch_ in s:
        if line and _tw(d, line + ch_, f) > maxw:
            out.append(line)
            line = ch_
        else:
            line += ch_
    if line:
        out.append(line)
    return out


def _spaced(d, xy, s, f, fill, tracking=8):
    x, y = xy
    for ch in s:
        d.text((x, y), ch, font=f, fill=fill)
        x += _tw(d, ch, f) + tracking


def _pill(d, cx_right, y, s, f, pad=14, h=36):
    w = _tw(d, s, f) + pad * 2
    d.rounded_rectangle([cx_right - w, y, cx_right, y + h], radius=h // 2, fill=PILL_BG)
    d.text((cx_right - w + pad, y + h // 2), s, font=f, fill=PILL_FG, anchor="lm")
    return w


def _pill_left(d, x, y, s, f, pad=14, h=36):
    w = _tw(d, s, f) + pad * 2
    d.rounded_rectangle([x, y, x + w, y + h], radius=h // 2, fill=PILL_BG)
    d.text((x + pad, y + h // 2), s, font=f, fill=PILL_FG, anchor="lm")
    return w


def _pill_center(od, cx, y, s, f, pad_x=34, pad_y=20, fill=(46, 107, 230, 242), radius=None, min_w=0):
    w = _tw(od, s, f) + pad_x * 2
    if min_w and min_w > w:
        w = min_w
    asc, desc = f.getmetrics()
    h = asc + desc + pad_y * 2
    # radius=None=圆角胶囊（本家）；radius=0=方块（2026-11-04 用户令：婷首图底色改方块）
    _r = h / 2 if radius is None else radius
    od.rounded_rectangle([cx - w / 2, y, cx + w / 2, y + h], radius=_r, fill=fill)
    od.text((cx, y + h / 2), s, font=f, fill=(255, 255, 255), anchor="mm")
    return h


def _white_to_alpha(im, hard=242, soft=225):
    im = im.convert("RGBA")
    data = []
    for r, g, b, a in im.getdata():
        m = min(r, g, b)
        if m >= hard:
            a = 0
        elif m >= soft:
            a = int(255 * (hard - m) / (hard - soft))
        data.append((r, g, b, a))
    im.putdata(data)
    return im


def _flat_white(im):
    """RGBA 垫白合成后转 RGB。官方尺寸线稿 PNG 的透明区下面藏着紫色隐藏填充层
    （设计导出惯例），直接 convert('RGB') 会把隐藏填充全暴露——线稿变实心紫块、
    文字后面垫出黑框（251WBIU1/400WDCTU1 双实锤）。外部进来的图一律先过这里。"""
    if im.mode == "RGB":
        return im
    rgba = im.convert("RGBA")
    bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    return Image.alpha_composite(bg, rgba).convert("RGB")


def _autocrop_white(im, margin=16):
    from PIL import ImageChops
    im = _flat_white(im)
    bg = Image.new("RGB", im.size, (255, 255, 255))
    diff = ImageChops.difference(im.convert("RGB"), bg)
    box = diff.getbbox()
    if not box:
        return im
    l, t, r, b = box
    l = max(0, l - margin); t = max(0, t - margin)
    r = min(im.size[0], r + margin); b = min(im.size[1], b + margin)
    return im.crop((l, t, r, b))


def _trim_sizeimg_drawing(im, log=None):
    """尺寸图清洗（2026-11-16 用户令「图自带的这些要来干哈」）：中关村拼接图常捎带
    源图自己的「产品参数」标题和 D1/D2/D3 说明文字，跟我们版式上的「产品尺寸」
    标题/宽高深行重复。按行墨量找连续内容段，只留最高那段（= 线稿主体），
    标题/说明这种矮段全部裁掉。官方单块线稿只有一段，等于只裁白边，无损。"""
    try:
        g = _flat_white(im).convert("L")
        W, H = g.size
        raw = g.tobytes()
        rows = []
        for y in range(H):
            base = y * W
            ink = 0
            for x in range(0, W, 2):
                if raw[base + x] < 200:
                    ink += 1
            rows.append(ink)
        # 连续内容段：行墨量≥2 算内容，空隙 ≥90px 才断段（前后视图间大空隙不断开）
        segs = []
        s = None
        gap = 0
        for y, n in enumerate(rows):
            if n >= 2:
                if s is None:
                    s = y
                gap = 0
            elif s is not None:
                gap += 1
                if gap >= 90:
                    segs.append((s, y - gap + 1))
                    s = None
                    gap = 0
        if s is not None:
            segs.append((s, H))
        if not segs:
            return im
        top, bot = max(segs, key=lambda t: t[1] - t[0])
        if bot - top < H * 0.3:
            return im   # 主体占不到三成，八成是误判，不动
        # 段内截断：说明文字（D1/D2/D3）常跟线稿主体同段（虚线间隔 <90px）。
        # 找段内 ≥40px 的空白带，若空白带后面的内容明显比前面矮 → 是尾巴说明，砍掉。
        run = 0
        for y in range(top, bot):
            if rows[y] < 2:
                run += 1
                if run >= 40:
                    gs, ge = y - run + 1, y + 1
                    if (bot - ge) < (gs - top) * 0.6 and (gs - top) > 60:
                        bot = gs
                        break
            else:
                run = 0
        m = 12
        return im.crop((0, max(0, top - m), W, min(H, bot + m)))
    except Exception:
        return im


def _clean_sizeimg(src, dst):
    """尺寸图兜底落盘统一走这里：清洗（去源图自带标题/说明）+ 垫白 + 裁边，
    只留线稿主体。失败退回直接复制。"""
    try:
        im = Image.open(src)
        im = _autocrop_white(_trim_sizeimg_drawing(im), margin=10)
        im.convert("RGB").save(dst, quality=92)
        return True
    except Exception:
        try:
            import shutil as _sh0
            _sh0.copyfile(src, dst)
            return True
        except Exception:
            return False


def _clean_sizeimg_manual(src, dst):
    """手选尺寸图轻清洗（2026-11-28 用户令「我选的尺寸图没有显示全，太大了」）：
    用户亲手选的就是要全的——只裁白边，绝不切段（_trim_sizeimg_drawing 曾把
    CWC8 886×1654 双视图竖图拦腰砍成 866×864）。失败退回直接复制。"""
    try:
        im = Image.open(src)
        im = _autocrop_white(im, margin=10)
        im.convert("RGB").save(dst, quality=92)
        return True
    except Exception:
        try:
            import shutil as _sh1
            _sh1.copyfile(src, dst)
            return True
        except Exception:
            return False


def _crop_prod(img):
    """机图裁边成紧贴内容的 RGBA（透明 bbox / 白底转 alpha 再裁）。
    img1/img2 的定位预算必须用这份裁后尺寸——原图带透明边距时按原图算预算高偏小，
    机器实际贴出来上沿顶进「核心参数」标题（2026-10-28 实锤）。"""
    rgba = img.convert("RGBA")
    alo, _ = rgba.split()[3].getextrema()
    if alo < 250:
        out = rgba.crop(rgba.split()[3].getbbox())
    else:
        out = _white_to_alpha(_autocrop_white(rgba.convert("RGB")))
        bbox = out.split()[3].getbbox()
        if bbox:
            out = out.crop(bbox)
    return out


def _enhance_white_machine(img):
    """2026-11-24 用户选定「对真机图做局部增强」（AI 重绘路线已否——机器会变样，
    货不对板）：不重画，只把过曝白机的高光压下来 + 边缘灰线拉开 + 锐化——
    轮廓从白底里自己出来。分段曲线实测定参（LES60H-AC5 左端 32 万像素纯 255、
    边缘灰线在 230-238）：≥248 压到 246（机身脱离纯白底）、200-248 拉向 170
    （边缘线对比放大 3 倍）、<200 不动（深色端盖不受影响）；再 UnsharpMask(4,140)
    把微弱明暗过渡变锐。保留原 alpha，形状零改动。
    2026-11-24 用户令「找好的机图直接铺上去」：加过曝闸——机身不透明区里
    纯白(≥253)占 bbox 面积 <50% 的算干净官方图，原样返回不加工。闸线实测
    （2026-11-24 LES60H-AC5 全素材普查）：官网白底图（白机糊白底、必须增强）
    纯白占 88-97%，欣盛官方渲染图（干净机图、不该动）0-37%——旧闸 25% 卡错位，
    把欣盛 05（36.6%，机身自带软渐变高光带）也当脏图增强：高光被压平成均匀
    246、周边机身拉灰，软渐变反光变成「一块死白」（用户截图红框实锤）。50% 居中。"""
    im = img.convert("RGBA")
    a = im.split()[3]
    flat = Image.new("RGB", im.size, (255, 255, 255))
    flat.paste(im.convert("RGB"), mask=a)
    try:
        _g = flat.convert("L")
        _h = _g.getextrema() and _g.histogram()
        _box = a.getbbox()
        if _box:
            _g = _g.crop(_box)
            _hh = _g.histogram()
            _tot = sum(_hh)
            _blown = sum(_hh[253:])
            if _tot and _blown / float(_tot) < 0.50:
                return img
    except Exception:
        pass
    lut = []
    for v in range(256):
        if v >= 248:
            lut.append(246)
        elif v >= 200:
            lut.append(int(170 + (v - 200) / 48.0 * 76))
        else:
            lut.append(v)
    r, g, b = flat.split()
    out = Image.merge("RGB", (r.point(lut), g.point(lut), b.point(lut)))
    out = out.filter(ImageFilter.UnsharpMask(4, 140, 2)).convert("RGBA")
    out.putalpha(a)
    return out


# 2026-12-02 用户实锤「东星斑的机图好好的，科科的又糊又脏」：
# 聚光链 pei_ai9.load_cut 会把白底照片本地抠成透明（_white_matte 泛洪抠图+羽化），
# 机器像素零改动；科科链原来只 defringe——白底矩形连机器周围的浅灰过渡一起贴，
# 白场提拉把脸部渐变拉出斑驳（CWC8-B27WEU1 右侧脏灰带实锤）。
# 现在科科与聚光同源：贴图前一律过 load_cut。带 tobytes 指纹缓存——
# 一次生成四张图共用同一张产品图，只抠一遍（纯 Python 泛洪 fill 1536² 约 1-3 秒）。
_CUT_CACHE = {}


def _paste_prep(img):
    """与聚光链同源：load_cut 走同一条代码路径（透明图 bbox 裁 / 白底照片抠透明）。
    load_cut 只收文件路径 → 内存图写临时 PNG 再喂（聚光每次生成也是从盘上读的）。
    指纹缓存：一次生成四张图共用同一张产品图，只抠一遍。"""
    try:
        key = hash(img.tobytes())
        got = _CUT_CACHE.get(key)
        if got is None:
            import pei_ai9 as _a9
            import tempfile as _tf
            _fd, _fp = _tf.mkstemp(suffix=".png")
            try:
                os.close(_fd)
                img.convert("RGBA").save(_fp)
                got = _a9.load_cut(_fp, matting=True)
            finally:
                try:
                    os.unlink(_fp)
                except OSError:
                    pass
            _CUT_CACHE.clear()
            _CUT_CACHE[key] = got
        return got.copy()
    except Exception:
        try:
            return pei_core.defringe_white(_crop_prod(img))
        except Exception:
            return img


def _paste_product(C, img, cx, bottom_y, target_h, max_w=1080):
    # 2026-12-02：与聚光链同源——load_cut（透明图直接 bbox 裁；白底照片本地抠透明），
    # 机器像素零改动，机器周围的白底/浅灰过渡不再跟着贴上来
    img = _paste_prep(img)
    # 与聚光 place_band 同序的 defringe（端面浅灰拉白）；自带透明图保护，抠好的图原样返回
    try:
        import pei_core as _pc
        img = _pc.defringe_white(img)
    except Exception:
        pass
    w, h = img.size
    if h < 10:
        return
    # 高度卡 target_h、宽度卡 max_w（电视等 16:9 横图按高放会糊满整卡，2026-10-22 实锤）
    sc = min(target_h / float(h), max_w / float(w))
    # 原生尺寸优先（同 pei_ai9.place_band 2026-11-13「聚光的机器虚了」实锤）：
    # 放大 ≤15% 的微放大直接放弃按原生贴——微放大正是「比东星斑虚」的来源；
    # 素材太小（>15% 放大）才真放大，走下面 >3% 补锐化
    if sc > 1.0 and sc <= 1.15:
        sc = 1.0
    im2 = img.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.LANCZOS)
    try:
        # 放大贴图补一道锐化（2026-11-13，同 pei_ai9.place_band）；缩小贴图不补
        if im2.width > w * 1.03:
            im2 = im2.filter(ImageFilter.UnsharpMask(radius=2, percent=95, threshold=2))
    except Exception:
        pass
    C.paste(im2, (int(cx - im2.size[0] / 2), int(bottom_y - im2.size[1])), im2)


def _place(th, bottom0, top_min=230, keep_gap=120):
    top = bottom0 - th
    if top - top_min > keep_gap:
        return (top_min + bottom0 + th) // 2, True
    return bottom0, False


def _header(d, cn):
    d.rectangle([60, 92, 132, 94], fill=BLUE)
    _spaced(d, (60, 116), cn, _font(F_REG, 34), INK, tracking=10)


def _render_img1(cfg, prod, out, safe=False, tone=None, ting=False):
    # tone（2026-11-03 配文入口「白字」复制蓝底）：None=本家蓝底原样；
    # 'blue'=蓝底白字·微改版（深蓝胶囊，2026-11-03 用户令「微改不要跟本家同款」）；
    # 'purple'=紫底白字。tone 模式下胶囊允许比机身宽（用户令：字别跟机图一样大）——
    # 短句胶囊按最小宽 520px 放大字号（上限 78 号），窄机身机型胶囊明显宽出机身。
    _tone_purple = (str(tone or "").lower().startswith("p") or "紫" in str(tone or ""))
    _tone_on = bool(str(tone or "").strip())
    if _tone_purple:
        _pill_fill = (124, 58, 237, 242)
        _accent = PURPLE
    elif _tone_on:
        _pill_fill = (29, 78, 216, 242)
        _accent = (29, 78, 216)
    else:
        _pill_fill = (46, 107, 230, 242)
        _accent = BLUE
    # 2026-12-02 用户令「选的图是什么样的你就弄出什么样子的，不要改图」+「科科的
    # 都不需要那个阴影」：撤掉 2026-11-24 的白机三件套（纸感白底/真投影/局部增强）。
    # 底=纯白，机图只做裁边+缩放落位，不加影子、不做增强——长什么样完全由选的
    # 抠图自己决定，轮廓靠抠图自带的明暗边撑。
    C = wm_paper.white_bg_wm(1080, 1080, "blue")   # 烘底水印：水印只进底色，机器/字后铺盖住
    d = ImageDraw.Draw(C)
    # 左上角品牌 logo（2026-11-13 用户令「左上角海尔品牌就加海尔的logo」）：
    # 海尔/卡萨帝/统帅一律贴 logo 图（本家蓝底也贴），其他品牌退回原文字
    _lw = _paste_logo(d, C, cfg, (60, 88), white=False, h=38, ting=ting)
    if _lw <= 0:
        _spaced(d, (60, 88), cfg.get("brand_en", "HAIER"), _font(F_LIGHT, 30), INK, tracking=14)
    # logo 下面加型号（2026-11-13 用户令）；系列字与胶囊重复，主图只放型号。
    # 左侧品牌蓝小竖条提设计感
    # 2026-11-20 用户实锤（BCD-400WLLTDEDS9U1「压到字了」）：型号行 26px 定宽会
    # 被机图左缘压掉尾字（页眉防压闸只认 280 品牌安全区，型号行加长后超了）。
    # 型号字移到机图尺寸定完再画，按「机图左缘-16px」余量自动缩字号（最低 16）。
    d.rectangle([60, 128, 64, 156], fill=_accent)
    d.rectangle([60, 186, 108, 189], fill=_accent)
    th = cfg.get("img1_h", 860)
    # 电视等 16:9 横图实际渲染高远小于 th，按 th 定位会沉底/偏移——用实际高定位（2026-10-22）
    # 大方块（洗碗机等高宽都大的深色机身）再整体缩到 680 高，别顶页眉别压字（CWY15 实锤）
    # 预算用裁完边的内容尺寸（2026-10-28）：原图透明边距会让预算高偏小、机器顶到页眉
    # 2026-12-02 二次实锤「好多了但还是没东星斑干净」：_crop_prod 的 _white_to_alpha
    # 是逐像素阈值抠图（min(r,g,b)≥242 一律打透明），机身内部白面/浅灰渐变也被打成
    # 透明半透明——贴白底后斑驳发虚。聚光链的 _white_matte 是边缘泛洪抠图（只抠从
    # 边上进得来的白底，机身内部零改动+羽化）。预算仍用 _crop_prod 尺寸（算 h_act
    # 定位），贴图改喂**原始图**走 load_cut——与聚光完全同源，阈值抠图不碰机器像素。
    _prod_raw = prod
    prod = _crop_prod(prod)
    try:
        _pw, _ph = prod.size
        sc = min(th / float(_ph), 1008.0 / _pw)
        h_act = _ph * sc
        if h_act > 680 and _pw * sc > 640:
            h_act = 680.0
    except Exception:
        h_act = th
    bottom, centered = _place(h_act, 916)
    # 2026-11-03 XQGL120-L732EH 实锤：高且满幅的正面图会盖住左上品牌字（LEADER 的 R
    # 被机身吃掉；AI 复检的 text_clip 只查画布截断，查不到这种机图覆盖）。规矩：机图
    # 顶边高过页眉（bottom-h_act<210）且左缘越过品牌字安全区（540-w/2<280）时，按
    # 宽度缩到刚好让出安全区——窄机身/矮机型不受影响，布局不变。
    try:
        _ar = _pw / float(_ph)
        if bottom - h_act < 210 and h_act * _ar > 520:
            h_act = 520.0 / _ar
    except Exception:
        pass
    # 型号行（移到机图尺寸定完后画，2026-11-20 防机图压尾字）
    try:
        _mstr = cfg.get("model") or ""
        if _mstr:
            _mw_budget = max(120.0, (540 - (h_act * _pw / float(_ph)) / 2) - 74 - 16)
            _msize = 34               # 2026-12-03 用户令放大（原 26，闲鱼列表里看不清）
            while _msize > 16 and d.textlength(_mstr, font=_font(F_BOLD, _msize)) > _mw_budget:
                _msize -= 2
            d.text((74, 142), _mstr, font=_font(F_BOLD, _msize), fill=INK, anchor="lm")
    except Exception:
        d.text((74, 142), cfg.get("model") or "", font=_font(F_BOLD, 26), fill=INK, anchor="lm")
    # 2026-11-03 旧令「胶囊必超机图」已作废（2026-11-04 用户令：方块贴字、可以小，
    # 机器要露出来）——不再按机图宽反推最小宽和字号。
    # 2026-12-02 用户令「科科的都不需要那个阴影」：白机真投影/非白机浅椭圆全撤——
    # 机器直接落在纯白底上，没有任何影子。
    _paste_product(C, _prod_raw, 540, bottom, h_act, max_w=1008)
    ov = Image.new("RGBA", C.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    # safe=AI 复检保守档（2026-10-29 用户令「蓝底也要接上」）：标题胶囊/底部行字号
    # 各缩一档，胶囊带自动变矮，压字/截断类问题重渲即解
    # 2026-12-03 用户令二调「比机器大都没事，按闲鱼显示最大的大小去弄，不要看
    # 不全」：76/64 还是不够打眼——主胶囊 96 / 副行 80（保守档 80/66），白字模式
    # 上限 78→100；胶囊比机器宽没关系，超画布安全宽自动逐档缩字（最低 34）保底
    # 不切边（右上竞品那种字被裁掉的不行）。
    f1, f2 = _font(F_BOLD, 80 if safe else 96), _font(F_BOLD, 66 if safe else 80)
    if _tone_on:
        # 2026-11-04 用户令：婷首图字和色块别全把机器盖住（同比放大一档）
        f1, f2 = _font(F_BOLD, 56 if safe else 60), _font(F_BOLD, 46 if safe else 50)
    def _ph(f):
        a, dsc = f.getmetrics()
        return a + dsc + 40
    # 用户令（2026-10-24）：型号必须单独一颗胶囊（只要是带型号的句子，一律拆出来），
    # 前面文字已在 _split_name 按语义断好；没走 _split_name 的也在这里剥型号
    lines = [cfg["line1"], cfg["line2"]]
    _m = cfg.get("model") or ""
    if _m and lines[1].endswith(_m) and len(lines[1]) > len(_m):
        _body = lines[1][:-len(_m)]
        lines = [lines[0], _body, _m] if _body else [lines[0], _m]
    elif _tw(od, lines[1], f2) + 68 > 1000:
        # 不含型号却超宽的老兜底：对半拆（走到这里说明型号已不在尾部）
        half = len(lines[1]) // 2
        lines = [lines[0], lines[1][:half], lines[1][half:]]
    # 白字模式：胶囊不许缩成机身宽——短句按最小宽 520 反推字号（2026-11-03 用户令）。
    # 字号先定死再算 total_h，居中定位才不会偏。
    # 白字模式：字撑满机图宽（2026-11-04 14:31 用户令「字跟图一样大小」，方块贴字）——
    # 每行字号按机图实际渲染宽反推放大（字宽≈机图宽-左右内边距，上限 78），
    # 方块只包住字（小内边距），所以方块自然跟机图一样宽。
    _tone_w = 0
    if _tone_on:
        try:
            _tone_w = int(_pw * (h_act / float(_ph)))
        except Exception:
            _tone_w = 620
        _tone_w = max(300, _tone_w)
    _line_fonts = []
    for i, s_ in enumerate(lines):
        _f = f1 if i == 0 else f2
        # 2026-12-03 放大配套保底：胶囊+内边距超画布安全宽就逐档缩字号（最低 34）
        try:
            while _tw(od, s_, _f) + 68 > 1010 and getattr(_f, "size", 0) > 34:
                _f = _font(F_BOLD, getattr(_f, "size", 36) - 4)
        except Exception:
            pass
        if _tone_w:
            _base = getattr(_f, "size", 36)
            try:
                _twv = _tw(od, s_, _f)
                _sz = min(100, max(30, int(_base * (_tone_w - 32) / float(_twv))))
            except Exception:
                _sz = _base
            _f = _font(F_BOLD, _sz)
        _line_fonts.append(_f)
    y0 = 420
    total_h = sum(_ph(_f) for _f in _line_fonts) + 18 * (len(lines) - 1)
    if centered:
        y0 = int(bottom - h_act / 2 - total_h / 2)
    for i, s_ in enumerate(lines):
        if _tone_on:
            # 2026-11-04 用户令：方块贴字（小内边距），字已按机图宽放大，方块自然等宽
            h = _pill_center(od, 540, y0, s_, _line_fonts[i], pad_x=16, pad_y=10,
                             fill=_pill_fill, radius=0)
        else:
            h = _pill_center(od, 540, y0, s_, _line_fonts[i], pad_x=34, fill=_pill_fill)
        y0 += h + 18
    C = Image.alpha_composite(C.convert("RGBA"), ov).convert("RGB")
    # 2026-11-28 用户令「所有的首图都不要这些」：首图底部 features_line 卖点行删除
    wm_paper.stamp_save(C, out, 95)


# ── 参数卡行精选（2026-11-25 用户令「参数卡全是尺寸有点过分」）────────────
# W1/D1/H1 是安装预留口径（铁律：预留不进卖货），一票否决；真参数
# （能效/容量/噪音/功率/水压…）优先，W/D/H 三围殿后补位，电压/频率凑数垫底。
# 所有参数卡（蓝底/白字/拼版/聚光）统一走这里；读侧精选对旧 cfg 快照同样生效。
_PARAM_RESERVED_RE = re.compile(r"[WDH]\d+$")      # 宽度W1/深度D1/高度H1 预留行
_PARAM_DIM_RE = re.compile(r"^(宽度|深度|高度|宽|深|高|长)[WDH]?\d*$")  # 尺寸家族行
_PARAM_SELL_KEYS = ("能效", "容量", "容积", "噪音", "声功率", "功率", "变频",
                    "风冷", "制冷方式", "控温方式", "压缩机", "气候类型", "防触电", "水压")
# 注：不放「定频」——「额定频率」含「定频」子串会被误判成卖点键（实锤）；
# 真定频机的键都带「变频」字样（变频/定频二选一列），走「变频」键照样命中。
_PARAM_TAIL_KEYS = ("电压", "频率", "净重", "毛重", "重量")


# 2026-11-27 晚 ZQD100F 二次实锤：props 原始表混进「发货地/销售平台」电商元数据——
# 不是机器参数，上卡就是垃圾；键名一票否决（值不判，键对了一律不收）。
_PARAM_JUNK_KEY_RE = re.compile(
    r"发货地|发货|销售平台|销售渠道|平台|商品编号|货号|条形码|条码|包装清单|清单")

# 2026-11-27 ES60V-V1 实锤：环保声明 PDF 解析出 RoHS 样板文（「本表格依据SJ/T
# 11364的规定编制」「GB/T 26572的限额要求以下」）——键值任一命中即垃圾行。
_PARAM_DECL_RE = re.compile(
    r"表格|依据|规定|编制|限量|限额|要求|SJ/?T|GB/?T|26572|11364|认证编号|CCC")


def _param_row_ok(k, v):
    """参数卡垃圾行过滤（2026-11-27 ZQD 实锤）：官网参数表解析脏数据上卡——
    「APP：手册」无信息量、「外形尺寸（长」+「×宽×高）」拆行 artifact、
    「发货地：山东青岛」「销售平台：淘宝」是电商元数据不是机器参数。"""
    _JUNK_V = {"手册", "说明书", "详见说明书", "见说明书", "二维码", "是", "否",
               "支持", "有", "无", "-", "——", "暂无", "/"}
    k, v = str(k).strip(), str(v).strip()
    if not k or not v or v in _JUNK_V:
        return False
    if _PARAM_JUNK_KEY_RE.search(k) or k.upper() == "APP":
        return False
    # 2026-11-27 ES60V-V1 实锤：环保声明 PDF 解析出的 RoHS 样板文上卡当卖点——
    # 「本表格依据SJ/T:11364的规定编制」「GB/T:26572的限额要求以下」。
    # 参数名不会是句子：键含 表格/依据/规定/编制/限量/限额/要求 即垃圾。
    if _PARAM_DECL_RE.search(k) or _PARAM_DECL_RE.search(v):
        return False
    if k.endswith("（") or k.endswith("(") or k.endswith("（长"):   # 拆行左半
        return False
    if v.startswith("×") or v.startswith("*"):                     # 拆行右半
        return False
    return True


def _curate_param_rows(rows, n=8):
    """参数卡行精选：预留行剔除 → 卖点键优先 → 其余真参数原序 → W/D/H 三围殿后
    → 凑数行垫底，最多 n 条。rows 兼容 (k,v) 元组列表；空值/「尺寸」行剔除。"""
    pool, seen = [], set()
    for r0 in (rows or []):
        if not (isinstance(r0, (list, tuple)) and len(r0) >= 2):
            continue
        k, v = str(r0[0]).strip(), str(r0[1]).strip()
        # 2026-11-28 用户令「不要上面这个尺寸」：整机外形尺寸/产品尺寸这类尺寸行
        # 跟卡底「尺寸（宽×高×深）」重复，一律不上参数列表（宽×深×高三围只在卡底）。
        if not k or not v or k in seen or re.search(r"尺寸", k):
            continue
        if v in ("暂无数据", "暂无", "无", "-", "/"):
            continue
        if not _param_row_ok(k, v):
            continue
        seen.add(k)
        pool.append((k, v))
    _dim, _nd, _tail = [], [], []
    for k, v in pool:
        if _PARAM_RESERVED_RE.search(k):
            continue
        if _PARAM_DIM_RE.match(k):
            _dim.append((k, v))
        elif (any(x in k for x in _PARAM_TAIL_KEYS)
              and not any(x in k for x in _PARAM_SELL_KEYS)):
            _tail.append((k, v))
        else:
            _nd.append((k, v))
    out, used = [], set()

    def _push(k, v):
        used.add(k)
        out.append((k, v))

    for w in _PARAM_SELL_KEYS:          # 卖点键按价值序逐个挑（能效→容量→噪音…）
        if len(out) >= n:
            break
        for k, v in _nd:
            if k not in used and w in k:
                _push(k, v)
                break
    for k, v in _nd:                    # 其余真参数原序
        if len(out) >= n:
            break
        if k not in used:
            _push(k, v)
    for k, v in _dim:                   # W/D/H 三围殿后补位
        if len(out) >= n:
            break
        if k not in used:
            _push(k, v)
    for k, v in _tail:                  # 电压/频率凑数垫底
        if len(out) >= n:
            break
        if k not in used:
            _push(k, v)
    return out


def _render_img2(cfg, prod, out, safe=False):
    C = wm_paper.white_bg_wm(1080, 1080, "blue")   # 烘底水印：水印只进底色，机器/字后铺盖住
    d = ImageDraw.Draw(C)
    # 左上角 logo + 型号（2026-11-13 用户令），标题整体下移让位（机器 top_min=250，安全）
    if _paste_logo(d, C, cfg, (60, 56), white=False, h=32, max_w=170) > 0:
        d.rectangle([60, 88, 64, 112], fill=BLUE)
        d.text((74, 100), cfg.get("model") or "", font=_font(F_REG, 20), fill=GRAY, anchor="lm")
        d.rectangle([60, 126, 132, 128], fill=BLUE)
        _spaced(d, (60, 152), "核 心 参 数", _font(F_REG, 34), INK, tracking=10)
    else:
        _header(d, "核 心 参 数")
    th2 = cfg.get("img2_h", 640)
    # 定位预算用裁完边的内容尺寸（2026-10-28 实锤）：原图透明边距大时预算高偏小，
    # 机器实际贴出来上沿顶进「核心参数」标题——先裁再算，所见即所得
    # 2026-12-02：贴图喂原始图走 load_cut（同 img1，阈值抠图不碰机器像素）
    _prod_raw2 = prod
    prod = _crop_prod(prod)
    try:
        _pw2, _ph2 = prod.size
        h2_act = _ph2 * min(th2 / float(_ph2), 440.0 / _pw2)
    except Exception:
        h2_act = th2
    bottom2, _ = _place(h2_act, 850, top_min=250)
    d.ellipse([270 - 150, bottom2 - 24, 270 + 150, bottom2 + 6], fill=(243, 244, 246))
    _paste_product(C, _prod_raw2, 270, bottom2, th2, max_w=440)
    x0, y0, cw = 520, 246, 500
    _fk = 23 if safe else 26
    _fv = 20 if safe else 23
    for i, (k, v) in enumerate(_curate_param_rows(cfg.get("params_rows"))):
        y = y0 + i * 74
        d.text((x0, y + 26), k, font=_font(F_LIGHT, _fk), fill=GRAY)
        _pill(d, x0 + cw, y + 9, v, _font(F_REG, _fv))
        d.rectangle([x0, y + 62, x0 + cw, y + 63], fill=LINE)
    d.text((60, 900), cfg["size_label"], font=_font(F_LIGHT, 27), fill=GRAY)
    sp2 = cfg.get("size_pills") or []
    _fp = _font(F_REG, 21 if safe else 23)
    # 2026-12-08 聚水潭链实锤：兜底只出一条胶囊（只有台面/挖孔之一）时 sp2[1] 越界
    # ——几条画几条：两条画对，一条画单，没有画「以实物为准」
    if len(sp2) >= 2:
        w2 = _pill(d, 1020, 894, sp2[1], _fp, h=42)
        _pill(d, 1020 - w2 - 12, 894, sp2[0], _fp, h=42)
    elif len(sp2) == 1:
        _pill(d, 1020, 894, sp2[0], _fp, h=42)
    else:
        _pill(d, 1020, 894, "以实物为准", _fp, h=42)
    d.rectangle([60, 960, 1020, 961], fill=LINE)
    # 2026-11-28 用户纠错「你把我下面的删了」：底部尺寸行保留不删；
    # 重复的是参数列表里的尺寸行，那边才要剔（见 _curate_param_rows）。
    wm_paper.stamp_save(C, out, 95)


def _serif(sz, bold=True):
    """V8 卖点图数字/英文（2026-12-04 用户铁律「所有用到的字体都用微软雅黑」）：
    不再用 Times 衬线，一律微软雅黑（粗体用 msyhbd，缺文件退 F_REG）。"""
    try:
        return ImageFont.truetype(F_BOLD if bold else F_REG, sz)
    except Exception:
        name = "timesbd.ttf" if bold else "times.ttf"
        for d in (os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
                  "/System/Library/Fonts/Supplemental", "/Library/Fonts"):
            p = os.path.join(d, name)
            if os.path.isfile(p):
                return ImageFont.truetype(p, sz)
        return _font(F_REG, sz)


def _v8_points(points, params_rows, n=6):
    """V8 卖点池（2026-10-28 用户拍板）：话术卖点去重（kg/公斤归一）+ 官网参数补足到 6 条。
    参数条以「k：v」入池，渲染时值做主词、标签做灰小字。只影响卖点图，文案区不受影响。"""
    out, seen, texts = [], set(), []
    for t in (points or []):
        t = str(t).strip()
        if not t:
            continue
        head = (t.split("，")[0] or t.split(",")[0]).strip()
        key = head.replace("kg", "公斤").replace("KG", "公斤").replace("Kg", "公斤").lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
        texts.append(t)          # 2026-11-27 晚 ZQD 实锤：整句也进比对池——
                                 # 「大容量收纳，100升装下全家食材」头部没有「100升」，
                                 # 光比头部放跑了参数条「100升」重复上卡
    for k, v in (params_rows or []):
        if len(out) >= n:
            break
        # 2026-11-17 实锤卖点图补出「暂无数据/显示屏」卡：空值参数不进卖点池
        if str(v).strip() in ("暂无数据", "暂无", "无", "-", "/", "不支持", "否"):
            continue
        # 2026-11-27 ZQD 实锤：「发货地/销售平台」垃圾键不进卖点池（参数卡同款闸）
        if not _param_row_ok(str(k), str(v)):
            continue
        # 2026-11-25 铁律：W1/D1/H1 预留口径不进卖点池（「620 宽度W1」卖点条难看）
        if _PARAM_RESERVED_RE.search(str(k)):
            continue
        # 2026-11-22 CWC16-B07BK 实锤：「装载容量 8套/每抽屉」补成卖点行「8套容量」
        # 跟标题/话术的 16套 打架——每抽屉口径的行不进卖点池（参数卡照常展示）
        if "每抽屉" in str(v):
            continue
        t = ("%s：%s" % (k, v)).strip()
        if v and t not in out:
            # 2026-11-17 用户实锤「滚筒式，洗烘一体」「12kg」参数卡跟上面话术卡
            # 重复：参数主词（kg/公斤归一）跟已有卖点主词互为包含就不补。
            # 短值（是/支持/无）不做包含判定，免得「是」把什么都拦了。
            _vk = str(v).replace("kg", "公斤").replace("KG", "公斤").replace("Kg", "公斤")
            _vk = re.sub(r"\s+", "", _vk).lower()
            _pool = list(seen) + texts
            if len(_vk) >= 3 and any(_vk in x or x in _vk for x in _pool):
                continue
            # 2026-11-27 ZQD 实锤：「宽*深*高 595*500*598」vs 卖点句里的「595*500*598」
            # 前缀标签挡住整串比对——剥掉数字前的文字再比一次，命中同样算重复。
            _vk2 = re.sub(r"^[^0-9]+", "", _vk)
            if len(_vk2) >= 6 and any(_vk2 in x for x in _pool):
                continue
            seen.add(_vk)
            texts.append(t)
            out.append(t)
    return out[:n]


def _render_img3(cfg, points, out, safe=False):
    """卖点图 V8 非对称编辑排版（2026-10-28 用户拍板定稿，样张 _kit_demo 卖点_V8）：
    左栏品牌头+金色短竖线+竖排「官方卖点」+金色字距 HIGHLIGHTS+底部型号；
    右栏 6 条等分：上行粗黑主词+下行灰小字说明（参数条值做主词），
    金衬线序号 01-06 + 细分隔线。白底。"""
    C = wm_paper.white_bg_wm(1080, 1080, "blue")   # 烘底水印：水印只进底色，机器/字后铺盖住
    d = ImageDraw.Draw(C)
    # 左上角品牌 logo（2026-11-13 用户令），没有 logo 图的品牌退回原两行文字
    if _paste_logo(d, C, cfg, (66, 108), white=False, h=36, max_w=170) <= 0:
        d.text((66, 92), " ".join(cfg.get("brand_en") or "HAIER"), font=_font(F_BOLD, 26), fill=(150, 158, 168), anchor="lm")
        d.text((66, 132), (cfg.get("brand") or "") + (cfg.get("cat") or ""), font=_font(F_BOLD, 26), fill=(90, 98, 108), anchor="lm")
    # logo 下面加型号（2026-11-13 用户令），蓝色短竖线让位下移
    d.rectangle([66, 146, 70, 170], fill=BLUE)
    d.text((80, 158), cfg.get("model") or "", font=_font(F_REG, 20), fill=GRAY, anchor="lm")
    d.rounded_rectangle([66, 196, 116, 201], 2, fill=BLUE)
    vt = "官方卖点"
    vy0 = 264
    d.rounded_rectangle([100, vy0 + 10, 104, vy0 + 10 + 130], 2, fill=(201, 168, 102))
    for j, chch in enumerate(vt):
        d.text((166, vy0 + j * 122), chch, font=_font(F_BOLD, 84), fill=INK, anchor="mm")
    d.text((166, vy0 + len(vt) * 122 + 34), "H I G H L I G H T S", font=_serif(18, False), fill=(201, 168, 102), anchor="mm")
    d.text((66, 1020), cfg.get("model") or "", font=_font(F_REG, 20), fill=(190, 196, 204), anchor="lm")
    d.line([262, 96, 262, 1006], fill=(232, 236, 242), width=1)
    pts = _v8_points(points, _wv_fix_rows(cfg.get("params_rows")))
    if not pts:
        wm_paper.stamp_save(C, out, 95)
        return
    rx = 316
    y0, y1 = 132, 992
    m = len(pts)
    rh = (y1 - y0) / float(m)
    for i, t in enumerate(pts):
        if "：" in t or ":" in t:
            # 参数条：值为主词（粗黑），标签为说明（灰小）
            k, _, v = t.replace("：", ":").partition(":")
            main, sub = v.strip(), k.strip()
        else:
            seg = t.replace("，", "\x01").replace(",", "\x01").split("\x01")
            main, sub = seg[0].strip(), (seg[1].strip() if len(seg) > 1 else "")
        yy = y0 + rh * (i + 0.5)
        d.text((rx, yy - 14), "%02d" % (i + 1), font=_serif(30), fill=(201, 168, 102), anchor="lm")
        fs = 32 if safe else 36
        while fs > (20 if safe else 22) and _tw(d, main, _font(F_BOLD, fs)) > 1080 - rx - 230:
            fs -= 2
        d.text((rx + 58, yy - 14), main, font=_font(F_BOLD, fs), fill=INK, anchor="lm")
        if sub:
            d.text((rx + 58, yy + 22), sub, font=_font(F_BOLD, 18 if safe else 20), fill=GRAY, anchor="lm")
        if i < m - 1:
            d.line([rx, y0 + rh * (i + 1), 1080 - 72, y0 + rh * (i + 1)], fill=(238, 240, 244), width=1)
    wm_paper.stamp_save(C, out, 95)


def _label_size_drawing(im2, wmm, hmm, dmm):
    """官方尺寸图没印数字时，把宽/高/深按官方样式标到对应视图旁。
    规矩（2026-10-22 用户令）：官方线稿线条/结构/标注位置原样保留，我们只在
    缺数字的地方补数字；官网图裁完白边后四周没地方写字 → 自动向左/向下扩白垫边。
    图上已印数字的（251WBIU1 线稿自带 1770/558/540）逐项检测跳过不重复标。"""
    im = _flat_white(im2)
    w, h = im.size
    px = im.load()
    def purple(c):
        r, g, b = c
        return b > 100 and b - g > 40 and r < b
    cols = [sum(1 for y in range(h) if purple(px[x, y])) for x in range(w)]
    segs, s = [], None
    for x in range(w + 1):
        c = cols[x] if x < w else 0
        if c > 4 and s is None:
            s = x
        if c <= 4 and s is not None:
            segs.append((s, x))
            s = None
    segs = [(a, b) for a, b in segs if b - a >= 12]
    if len(segs) < 2:
        return im
    front = max(segs, key=lambda t: t[1] - t[0])
    side = max([t for t in segs if t != front], key=lambda t: t[1] - t[0])
    def vrange(x0, x1):
        ys = [y for y in range(h) for x in range(x0, x1, 2) if purple(px[x, y])]
        return (min(ys), max(ys)) if ys else None
    fr = vrange(*front)
    sr = vrange(*side) if side else None
    if not fr:
        return im
    fsize = max(22, int(h * 0.05))
    font = ImageFont.truetype(F_BOLD, fsize)
    pc = px[(front[0] + front[1]) // 2, (fr[0] + fr[1]) // 2]
    def band_ink(x0, y0, x1, y1):
        x0, y0, x1, y1 = max(0, int(x0)), max(0, int(y0)), min(w, int(x1)), min(h, int(y1))
        n = 0
        for y in range(y0, y1, 2):
            for x in range(x0, x1, 2):
                if purple(px[x, y]):
                    n += 1
        return n > 12
    def band_rows(x0, y0, x1, y1):
        """带内含紫像素的行占比：印着数字的带是稀疏文字（20%~80% 行有墨），
        光杆尺寸线/实心装饰条是整段贯通（>80%）或全空——后者才需要补数字。"""
        x0, y0, x1, y1 = max(0, int(x0)), max(0, int(y0)), min(w, int(x1)), min(h, int(y1))
        if y1 <= y0:
            return 0.0
        n = 0
        for y in range(y0, y1):
            for x in range(x0, x1):
                if purple(px[x, y]):
                    n += 1
                    break
        return n / float(y1 - y0)
    plan = []
    # 宽度：正视图下方
    if not band_ink(front[0], fr[1] + 4, front[1], fr[1] + int(fsize * 1.6)):
        plan.append(("w", (front[0] + front[1]) // 2, fr[1], wmm))
    # 深度：侧视图下方
    if sr and not band_ink(side[0], sr[1] + 4, side[1], sr[1] + int(fsize * 1.6)):
        plan.append(("d", (side[0] + side[1]) // 2, sr[1], dmm))
    # 高度：正视图左侧。已印数字（稀疏文字行）→ 跳过；光杆线/空白 → 补数字
    rr = band_rows(front[0] - int(fsize * 2.6), fr[0], front[0] - 4, fr[1])
    has_h_num = 0.12 < rr < 0.8
    hi_w = int(fsize * 1.5)
    minx = w
    for x in range(w):
        if any(purple(px[x, y]) for y in range(fr[0], fr[1], 3)):
            minx = x
            break
    lp = 0
    if not has_h_num:
        plan.append(("h", 0, (fr[0] + fr[1]) // 2, hmm))
        if minx - hi_w - 10 < 0:
            lp = hi_w + 12 - minx   # 左侧没空间 → 扩白垫边
    if not plan:
        return im
    strip = int(fsize * 1.9) if any(p[0] in ("w", "d") for p in plan) else 0
    if lp or strip:
        big = Image.new("RGB", (w + lp, h + strip), (255, 255, 255))
        big.paste(im, (lp, 0))
        im = big
    d = ImageDraw.Draw(im)
    for kind, cx, ybot, val in plan:
        if kind in ("w", "d"):
            d.text((lp + cx, ybot + 6), "%dmm" % val, font=font, fill=pc, anchor="ma")
    if not has_h_num:
        hi = Image.new("RGBA", (int(fsize * 5.5), hi_w), (0, 0, 0, 0))
        dh = ImageDraw.Draw(hi)
        dh.text((hi.size[0] // 2, hi.size[1] // 2), "%dmm" % hmm, font=font, fill=pc, anchor="mm")
        hi = hi.rotate(90, expand=True)
        im.paste(hi, (lp + minx - hi.size[0] - 10, (fr[0] + fr[1]) // 2 - hi.size[1] // 2), hi)
    return im


def _sketch_rgba(path, color=(28, 30, 34)):
    """机图 → 线稿 RGBA（2026-10-28 用户令「没有尺寸的就画一个」）：
    透明抠图 = alpha 轮廓实边 + 实心区内部灰阶边缘（弱化 45%）当细节线；
    白底图 = 整图 FIND_EDGES。只描形，绝不编尺寸数字。失败返回 None。
    color=线条颜色：聚光深底传浅色 (238,242,248)，蓝底白底传深色 (28,30,34)。"""
    try:
        # 2026-10-29 实锤：聚光 generate 传进来的 front 是 load_cut 后的内存 Image，
        # 不是路径——Image.open(Image) 必炸、静默 None，尺寸卡中间永远空白。
        # 两种都收：Image 直用，路径才 open。
        im = path.convert("RGBA") if isinstance(path, Image.Image) else Image.open(path).convert("RGBA")
        a = im.getchannel("A")
        lo, _ = a.getextrema()
        if lo < 245:
            bb = a.getbbox()
            if bb:
                im = im.crop(bb)
                a = im.getchannel("A")
            er = a.filter(ImageFilter.MinFilter(5))
            outline = ImageChops.subtract(a, er)
            rgb = Image.alpha_composite(Image.new("RGBA", im.size, (255, 255, 255, 255)), im).convert("L")
            ie = rgb.filter(ImageFilter.FIND_EDGES).point(lambda v: min(255, int(v * 1.6)))
            ie = ImageChops.multiply(ie, er)              # 只留机器内部的细节边
            alpha = ImageChops.lighter(outline, ie.point(lambda v: v * 45 // 100))
        else:
            rgb = im.convert("L")
            bb = Image.eval(rgb, lambda v: 255 - v).getbbox()
            if bb:
                rgb = rgb.crop(bb)
            alpha = rgb.filter(ImageFilter.FIND_EDGES).point(lambda v: min(255, int(v * 1.8)))
        sk = Image.new("RGBA", alpha.size, tuple(color) + (0,))
        sk.putalpha(alpha)
        return sk
    except Exception:
        return None


def _render_img4(cfg, out, prod=None, safe=False):
    C = wm_paper.white_bg_wm(1080, 1080, "blue")   # 烘底水印：水印只进底色，机器/字后铺盖住
    d = ImageDraw.Draw(C)
    # 左上角 logo + 型号（2026-11-13 用户令）；标题仍居中，左上空白区不冲突
    if _paste_logo(d, C, cfg, (60, 62), white=False, h=34, max_w=170) > 0:
        d.rectangle([60, 94, 64, 118], fill=BLUE)
        d.text((74, 106), cfg.get("model") or "", font=_font(F_REG, 20), fill=GRAY, anchor="lm")
    _t4 = 46 if safe else 50
    _b4 = 27 if safe else 30
    _d4 = 23 if safe else 25
    if not cfg.get("sizeimg"):
        # 无官方线稿的两个兜底分支（手绘线框/机图线稿）也按聚光版式：标题居中+金短线
        d.text((540, 96), "产 品 尺 寸", font=_font(F_BOLD, _t4), fill=INK, anchor="mm")
        d.rounded_rectangle([500, 136, 580, 142], 3, fill=(212, 175, 108))
    if cfg.get("sizeimg"):
        # 纯白版式（2026-10-28 用户拍板样张）：顶部「产品尺寸」+金线，官方线稿
        # 840×620 双限居中，底部品牌型号 + 宽高深一行——「同时支持」胶囊带删除
        d.text((540, 96), "产 品 尺 寸", font=_font(F_BOLD, _t4), fill=INK, anchor="mm")
        d.rounded_rectangle([500, 136, 580, 142], 3, fill=(212, 175, 108))
        simg = _rescue_prod(_autocrop_white(_flat_white(Image.open(cfg["sizeimg"])), margin=6), None)
        w, h = simg.size
        # 预算 880×720（2026-11-28 用户令「显示全面」）：a1b1d1 行删除后竖版
        # 手选图（双视图 886×1654）能以 720 高完整放下，横版官方线稿略放大不吃亏
        sc = min(880.0 / w, 720.0 / h)
        im2 = simg.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.LANCZOS)
        im2 = im2.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))
        sp = cfg.get("size_pills") or []
        nums = re.findall(r"\d+", " ".join(sp))
        if len(nums) >= 3:
            # 官方图没印数字时，把真实尺寸标到视图旁（已有数字的自动跳过）
            try:
                im3 = _label_size_drawing(im2, int(nums[0]), int(nums[1]), int(nums[2]))
                if im3.size != im2.size:
                    # 标注函数为写字垫了白边 → 整体缩回预算内
                    sc3 = min(880.0 / im3.size[0], 720.0 / im3.size[1])
                    im2 = im3.resize((max(1, int(im3.size[0] * sc3)), max(1, int(im3.size[1] * sc3))), Image.LANCZOS)
                else:
                    im2 = im3
            except Exception:
                pass
        _py4 = 170 + max(0, int((720 - im2.size[1]) / 2))
        C.paste(im2, (int(540 - im2.size[0] / 2), _py4))
        # 底部两行：品牌+型号 / 宽高深——**铁律（2026-11-25 用户令「这个要在这里是
        # 铁律，每个型号都是」）：宽高深必须印在卡底，跟图注是否带尺寸文字无关**；
        # 中文宽深高只出现在卡底，永不重复。无实测数字就不硬标。
        dims = cfg.get("dims") or ([int(n) for n in nums[:3]] if len(nums) >= 3 else None)
        d.text((540, 918), "%s  %s" % (cfg.get("brand", ""), cfg.get("model", "")),
               font=_font(F_BOLD, _b4), fill=INK, anchor="mm")
        # 2026-12-04 用户铁律：宽高深行永远在场——全有印数字，缺位印「以实物为准」
        _dp = cfg.get("dims_partial")
        if dims and all(dims):
            d.text((540, 972), "宽 %d mm · 高 %d mm · 深 %d mm" % tuple(dims),
                   font=_font(F_REG, _d4), fill=GRAY, anchor="mm")
        elif _dp and any(_dp):
            _parts = []
            for _lbl, _vv in (("宽", _dp[0]), ("高", _dp[1]), ("深", _dp[2])):
                _parts.append("%s %d mm" % (_lbl, _vv) if _vv else "%s 以实物为准" % _lbl)
            d.text((540, 972), " · ".join(_parts),
                   font=_font(F_REG, _d4), fill=GRAY, anchor="mm")
        # 图注字母对号行（a1=…b1=…d1=… 胶囊）已删——2026-11-28 用户令
        # 「尺寸图上没有 a1b1d1 的就不要有这个」：卡底宽高深行足矣。
        # 底部红胶囊提示语（2026-11-14 用户定稿：拍前告知省市、好查库存）
        pei_core.hint_pill(C, pei_core.HINT_TEXT["blue"])
        wm_paper.stamp_save(C, out, 95)
        return
    if cfg.get("dims"):
        W, H, D = cfg["dims"]
        # 2026-11-21 用户「尺寸图是什么鬼」实锤改：空线框换成真机线稿当正视图
        # （产品照片描线，无机图才退空框），宽/高尺寸线照标，
        # 嵌入式机型把「最小开孔」一并印上（装橱柜的人最关心这个）。
        # 2026-12-09 用户令「不能左右排序嘛，为什么是上下」：正视图/俯视图改**左右
        # 并排**——原来俯视图压扁塞正视图底下，冰箱这类高机正视图吃掉整版、
        # 俯视图挤在卡底。改左正右俯：正视图限高 540/限宽 340，俯视图限宽 380/
        # 限高 380，各自半版垂直居中（版心 200~740，卡底品牌/宽高深行不动）。
        sk = None
        try:
            sk = _sketch_rgba(prod, color=(28, 30, 34)) if prod else None
        except Exception:
            sk = None

        def dim_line(x1, y1, x2, y2, label, vertical=False):
            d.line([x1, y1, x2, y2], fill=GRAY, width=2)
            if vertical:
                d.line([x1 - 8, y1, x1 + 8, y1], fill=GRAY, width=2)
                d.line([x2 - 8, y2, x2 + 8, y2], fill=GRAY, width=2)
                d.text((x1 + 16, (y1 + y2) // 2), label, font=_font(F_REG, 26), fill=INK, anchor="lm")
            else:
                d.line([x1, y1 - 8, x1, y1 + 8], fill=GRAY, width=2)
                d.line([x2, y2 - 8, x2, y2 + 8], fill=GRAY, width=2)
                d.text(((x1 + x2) // 2, y1 - 18), label, font=_font(F_REG, 26), fill=INK, anchor="mb")

        _ty0, _ty1 = 200, 740          # 版心（俯视图与正视图垂直居中在这段里）
        # 左半：正视图（宽×高）
        fh = 540
        fw = int(W / float(H) * fh) if H else 300
        if fw > 340:
            fw = 340
            fh = max(40, int(fw * float(H) / W))
        fcx = 280
        fx, fy = fcx - fw // 2, _ty0 + max(0, (540 - fh) // 2)
        if sk is not None:
            sc5 = min(float(fw) / sk.width, float(fh) / sk.height)
            sk5 = sk.resize((max(1, int(sk.width * sc5)), max(1, int(sk.height * sc5))), Image.LANCZOS)
            C.paste(sk5, (fcx - sk5.width // 2, fy + max(0, (fh - sk5.height) // 2)), sk5)
        else:
            d.rounded_rectangle([fx, fy, fx + fw, fy + fh], radius=10, outline=INK, width=2)
            d.line([fx + 14, fy + fh - 44, fx + fw - 14, fy + fh - 44], fill=GRAY, width=1)
        dim_line(fx, fy - 36, fx + fw, fy - 36, str(W))
        dim_line(fx + fw + 32, fy, fx + fw + 32, fy + fh, str(H), vertical=True)
        d.text((fcx, fy + fh + 14), "正视图", font=_font(F_LIGHT, 22), fill=LGRAY, anchor="ma")
        # 右半：俯视图（宽×深）
        pw2 = 380
        ph2 = int(pw2 * float(D) / W) if W else 200
        if ph2 > 380 or ph2 <= 0:
            ph2 = 380 if ph2 > 380 else 60
            pw2 = max(60, int(ph2 * float(W) / D)) if D else 300
        pcx = 770
        px2, py2 = pcx - pw2 // 2, _ty0 + max(0, (540 - ph2) // 2)
        d.rounded_rectangle([px2, py2, px2 + pw2, py2 + ph2], radius=8, outline=INK, width=2)
        dim_line(px2, py2 - 36, px2 + pw2, py2 - 36, str(W))
        dim_line(px2 + pw2 + 30, py2, px2 + pw2 + 30, py2 + ph2, str(D), vertical=True)
        d.text((pcx, py2 + ph2 + 14), "俯视图", font=_font(F_LIGHT, 22), fill=LGRAY, anchor="ma")
        d.text((540, 918), "%s  %s" % (cfg.get("brand", ""), cfg.get("model", "")),
               font=_font(F_BOLD, _b4), fill=INK, anchor="mm")
        _dims_txt = "宽 %d mm · 高 %d mm · 深 %d mm" % (W, H, D)
        _hole = re.sub(r"[（(].*$", "", str(cfg.get("hole_dims") or "")).strip()
        if _hole:
            _hole = _hole.replace("*", " × ").replace("x", " × ").replace("X", " × ").strip()
            _dims_txt += "    最小开孔 %s" % _hole
        d.text((540, 972), _dims_txt, font=_font(F_REG, _d4), fill=GRAY, anchor="mm")
    else:
        # 无官方尺寸图、参数里也没真实尺寸（2026-10-28 用户令「没有尺寸的就画一个」）：
        # 机图描深色线稿占主位（版式同聚光、纯白底），绝不编数字，底部一句话兜底
        sk = _sketch_rgba(prod, color=(28, 30, 34)) if prod else None
        if sk is not None:
            sc4 = min(840.0 / max(1, sk.width), 620.0 / max(1, sk.height))
            tw4 = max(1, int(sk.width * sc4))
            th4 = max(1, int(sk.height * sc4))
            sk = sk.resize((tw4, th4), Image.LANCZOS)
            C.paste(sk, (int(540 - tw4 / 2), 180 + max(0, int((640 - th4) / 2))), sk)
        d.text((540, 918), "%s  %s" % (cfg.get("brand", ""), cfg.get("model", "")),
               font=_font(F_BOLD, _b4), fill=INK, anchor="mm")
        _dp2 = cfg.get("dims_partial")
        if _dp2 and any(_dp2):
            # 2026-12-04 铁律：部分三围也照印，缺位「以实物为准」
            _parts2 = []
            for _lbl, _vv in (("宽", _dp2[0]), ("高", _dp2[1]), ("深", _dp2[2])):
                _parts2.append("%s %d mm" % (_lbl, _vv) if _vv else "%s 以实物为准" % _lbl)
            d.text((540, 972), " · ".join(_parts2),
                   font=_font(F_REG, _d4), fill=GRAY, anchor="mm")
        else:
            d.text((540, 972), "外形尺寸以实物为准 · 可咨询客服获取详细规格",
                   font=_font(F_REG, _d4), fill=GRAY, anchor="mm")
    # 手绘/无尺寸两种兜底分支同样挂红胶囊（版式一致，2026-11-14）
    pei_core.hint_pill(C, pei_core.HINT_TEXT["blue"])
    wm_paper.stamp_save(C, out, 95)


# ---------------- 白字 tone 专用②③④（2026-11-03 用户令：白字功能里的蓝底跟紫底
# 三张全部重新设计，蓝≠紫≠本家蓝底；数据同源 params_rows/points/sizeimg，只换设计。
# 本家蓝底 _render_img2/3/4 一个字不动） ----------------

def _wv_ac(tone):
    """白字 tone 配色：purple=紫系，否则蓝系（深蓝）。"""
    if str(tone or "").lower().startswith("p") or "紫" in str(tone or ""):
        return {"ac": PURPLE, "deep": (91, 33, 182), "tint": (243, 236, 255),
                "tint2": (250, 247, 255), "banner": (124, 58, 237)}
    return {"ac": (29, 78, 216), "deep": (30, 58, 138), "tint": (233, 242, 255),
            "tint2": (242, 247, 255), "banner": (29, 78, 216)}


def _wv_fit(d, s, fam, size, maxw, minsz=20):
    """字号自适应：超宽就缩，保底 minsz。"""
    f = _font(fam, size)
    while size > minsz and _tw(d, s, f) > maxw:
        size -= 2
        f = _font(fam, size)
    return f


def _wv_pill_r(d, xr, y, s, f, A, h=44, pad=16):
    """右对齐圆角胶囊（白字专用配色）。"""
    w = _tw(d, s, f) + pad * 2
    d.rounded_rectangle([xr - w, y, xr, y + h], radius=h // 2, fill=A["tint"])
    d.text((xr - w + pad, y + h // 2), s, font=f, fill=A["deep"], anchor="lm")
    return w


def _wv_fix_rows(rows):
    """白字专用：抓取链的 params_rows 是错位配对（真身是 k1,':v1',v1,k2,':v2'…
    平铺两两成对），本家蓝底行式排版看不出来，白字大值版式一眼假。
    这里按「值以冒号开头」重新配成真 (k,v)，只影响白字渲染。"""
    toks = []
    for k, v in (rows or []):
        toks.append(str(k).strip())
        toks.append(str(v).strip())
    out, seen = [], set()
    for i, t in enumerate(toks):
        if t[:1] in (":", "：") and i > 0:
            k, v = toks[i - 1], t.lstrip("：:").strip()
            if k and v and k not in seen:
                seen.add(k)
                out.append((k, v))
    return out or list(rows or [])


def _wv_img2(cfg, prod, out, tone, ting=False):
    """白字·蓝底 ②参数：顶部深蓝横幅 + 2×3 参数大数字卡片网格（跟本家行式完全两样）。"""
    A = _wv_ac(tone)
    C = wm_paper.white_bg_wm(1080, 1080, "blue")   # 烘底水印：水印只进底色，机器/字后铺盖住
    d = ImageDraw.Draw(C)
    d.rectangle([0, 0, 1080, 148], fill=A["banner"])
    _lw2 = _paste_logo(d, C, cfg, (60, 74), white=True, h=36, max_w=180, ting=ting)
    if _lw2 > 0:
        d.text((60 + _lw2 + 28, 74), "核 心 参 数", font=_font(F_BOLD, 44), fill=(255, 255, 255), anchor="lm")
    else:
        d.text((64, 74), "核 心 参 数", font=_font(F_BOLD, 44), fill=(255, 255, 255), anchor="lm")
        d.text((1016, 74), (cfg.get("brand") or "") + (cfg.get("cat") or ""),
               font=_font(F_LIGHT, 22), fill=(226, 236, 255), anchor="rm")
    rows = _curate_param_rows(_wv_fix_rows(cfg.get("params_rows")), 6)
    x0, cw, ch, gx, gy, y0 = 60, 470, 206, 20, 18, 188
    for i, (k, v) in enumerate(rows):
        r, c = divmod(i, 2)
        x = x0 + c * (cw + gx)
        y = y0 + r * (ch + gy)
        d.rounded_rectangle([x, y, x + cw, y + ch], radius=18, fill=A["tint"])
        d.rounded_rectangle([x, y, x + 8, y + ch], radius=4, fill=A["ac"])
        d.text((x + 34, y + 46), k, font=_font(F_LIGHT, 24), fill=(110, 118, 130), anchor="lm")
        vf = _wv_fit(d, v, F_BOLD, 46, cw - 68)
        d.text((x + 34, y + 132), v, font=vf, fill=A["deep"], anchor="lm")
    yb = y0 + 3 * ch + 2 * gy + 36
    d.text((60, yb + 26), cfg.get("size_label") or "尺寸（宽×高×深）",
           font=_font(F_LIGHT, 26), fill=(110, 118, 130), anchor="lm")
    sp = cfg.get("size_pills") or []
    _fp = _font(F_REG, 23)
    if len(sp) >= 2:
        w2 = _wv_pill_r(d, 1020, yb, sp[1], _fp, A)
        _wv_pill_r(d, 1020 - w2 - 12, yb, sp[0], _fp, A)
    elif len(sp) == 1:
        _wv_pill_r(d, 1020, yb, sp[0], _fp, A)
    else:
        _wv_pill_r(d, 1020, yb, "以实物为准", _fp, A)
    d.rectangle([60, yb + 78, 1020, yb + 79], fill=A["tint"])
    wm_paper.stamp_save(C, out, 95)


def _wv_img3(cfg, points, out, tone, ting=False):
    """白字·蓝底 ③卖点：标题「为什么选它」+ 圆徽章行 + 隔行浅蓝斑马条。"""
    A = _wv_ac(tone)
    C = wm_paper.white_bg_wm(1080, 1080, "blue")   # 烘底水印：水印只进底色，机器/字后铺盖住
    d = ImageDraw.Draw(C)
    _lw3 = _paste_logo(d, C, cfg, (62, 52), white=False, h=30, max_w=150, ting=ting)
    d.text((64, 116), "为什么选它", font=_font(F_BOLD, 46), fill=INK, anchor="lm")
    d.rounded_rectangle([64, 160, 184, 166], 3, fill=A["ac"])
    d.text((1016, 128), "W H Y   U S", font=_serif(20, False), fill=A["ac"], anchor="rm")
    pts = _v8_points(points, _wv_fix_rows(cfg.get("params_rows")))
    y0, y1 = 208, 986
    m = max(1, len(pts))
    rh = (y1 - y0) / float(m)
    for i, t in enumerate(pts or []):
        if "：" in t or ":" in t:
            k, _, v = t.replace("：", ":").partition(":")
            main, sub = v.strip(), k.strip()
        else:
            seg = t.replace("，", "\x01").replace(",", "\x01").split("\x01")
            main, sub = seg[0].strip(), (seg[1].strip() if len(seg) > 1 else "")
        yy = y0 + rh * (i + 0.5)
        if i % 2 == 0:
            d.rounded_rectangle([48, yy - rh / 2 + 6, 1032, yy + rh / 2 - 6], radius=16, fill=A["tint2"])
        d.ellipse([92, yy - 27, 146, yy + 27], fill=A["ac"])
        d.text((119, yy), "%d" % (i + 1), font=_font(F_BOLD, 26), fill=(255, 255, 255), anchor="mm")
        ff = _wv_fit(d, main, F_BOLD, 36, 1080 - 190 - 120)
        d.text((176, yy - 16), main, font=ff, fill=INK, anchor="lm")
        if sub:
            d.text((176, yy + 26), sub, font=_font(F_REG, 20), fill=(130, 138, 150), anchor="lm")
    d.text((64, 1020), cfg.get("model") or "", font=_font(F_REG, 20), fill=(190, 196, 204), anchor="lm")
    wm_paper.stamp_save(C, out, 95)


def _wv_img4(cfg, prod, out, tone, ting=False):
    """白字·蓝底 ④尺寸：顶部深蓝横幅 + 官方线稿 + 底部宽/高/深三颗胶囊。"""
    A = _wv_ac(tone)
    C = wm_paper.white_bg_wm(1080, 1080, "blue")   # 烘底水印：水印只进底色，机器/字后铺盖住
    d = ImageDraw.Draw(C)
    d.rectangle([0, 0, 1080, 118], fill=A["banner"])
    _paste_logo(d, C, cfg, (60, 59), white=True, h=34, max_w=170, ting=ting)
    d.text((540, 59), "产 品 尺 寸", font=_font(F_BOLD, 40), fill=(255, 255, 255), anchor="mm")
    sp = cfg.get("size_pills") or []
    nums = re.findall(r"\d+", " ".join(sp))
    simg = None
    if cfg.get("sizeimg"):
        try:
            simg = _rescue_prod(_autocrop_white(_flat_white(Image.open(cfg["sizeimg"])), margin=6), None)
        except Exception:
            simg = None
    if simg is not None:
        w, h = simg.size
        sc = min(840.0 / w, 560.0 / h)
        im2 = simg.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.LANCZOS)
        im2 = im2.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))
        if len(nums) >= 3:
            try:
                im3 = _label_size_drawing(im2, int(nums[0]), int(nums[1]), int(nums[2]))
                if im3.size != im2.size:
                    sc3 = min(840.0 / im3.size[0], 560.0 / im3.size[1])
                    im2 = im3.resize((max(1, int(im3.size[0] * sc3)), max(1, int(im3.size[1] * sc3))), Image.LANCZOS)
                else:
                    im2 = im3
            except Exception:
                pass
        C.paste(im2, (int(540 - im2.size[0] / 2), 158 + max(0, int((560 - im2.size[1]) / 2))))
    else:
        sk = _sketch_rgba(prod, color=(28, 30, 34)) if prod else None
        if sk is not None:
            sc4 = min(840.0 / max(1, sk.width), 560.0 / max(1, sk.height))
            sk = sk.resize((max(1, int(sk.width * sc4)), max(1, int(sk.height * sc4))), Image.LANCZOS)
            C.paste(sk, (int(540 - sk.size[0] / 2), 158 + max(0, int((560 - sk.size[1]) / 2))), sk)
    dims = cfg.get("dims") or ([int(n) for n in nums[:3]] if len(nums) >= 3 else None)
    if dims and all(dims):   # 铁律：宽高深胶囊每个型号都印（2026-11-25 用户二次令）
        labels = ["宽 %d mm" % dims[0], "高 %d mm" % dims[1], "深 %d mm" % dims[2]]
    else:
        # 2026-12-04 用户铁律：部分三围也照印（CS34B2U1：只有 760×450，高以实物为准）
        _dp4 = cfg.get("dims_partial")
        if _dp4 and any(_dp4):
            labels = ["%s %d mm" % (lb, v) if v else "%s 以实物为准" % lb
                      for lb, v in (("宽", _dp4[0]), ("高", _dp4[1]), ("深", _dp4[2]))]
        else:
            labels = None
    if labels:
        fp = _font(F_BOLD, 30)
        ws = [_tw(d, s, fp) + 80 for s in labels]
        total = sum(ws) + 2 * 24
        x = 540 - total / 2
        for s_, w_ in zip(labels, ws):
            d.rounded_rectangle([x, 790, x + w_, 790 + 64], radius=32, fill=A["tint"])
            d.text((x + w_ / 2, 790 + 32), s_, font=fp, fill=A["deep"], anchor="mm")
            x += w_ + 24
        d.text((540, 918), "%s  %s" % (cfg.get("brand", ""), cfg.get("model", "")),
               font=_font(F_BOLD, 28), fill=INK, anchor="mm")
        d.text((540, 966), "实际尺寸以实物为准", font=_font(F_REG, 22), fill=(170, 177, 188), anchor="mm")
    else:
        d.text((540, 840), "%s  %s" % (cfg.get("brand", ""), cfg.get("model", "")),
               font=_font(F_BOLD, 28), fill=INK, anchor="mm")
        d.text((540, 894), "外形尺寸以实物为准 · 可咨询客服获取详细规格",
               font=_font(F_REG, 23), fill=(130, 138, 150), anchor="mm")
    wm_paper.stamp_save(C, out, 95)


def _wp_img2(cfg, prod, out, tone, ting=False):
    """白字·紫底 ②参数：左机图 + 右侧点线参数（值紫粗右对齐），编辑目录风。"""
    A = _wv_ac(tone)
    C = wm_paper.white_bg_wm(1080, 1080, "blue")   # 烘底水印：水印只进底色，机器/字后铺盖住
    d = ImageDraw.Draw(C)
    _paste_logo(d, C, cfg, (62, 60), white=False, h=30, max_w=150, ting=ting)
    d.text((64, 116), "核 心 参 数", font=_font(F_BOLD, 42), fill=INK, anchor="lm")
    d.rounded_rectangle([64, 158, 154, 164], 3, fill=A["ac"])
    d.text((1016, 118), "S P E C S", font=_serif(18, False), fill=A["ac"], anchor="rm")
    # 2026-12-02：贴图喂原始图走 load_cut（同 img1，阈值抠图不碰机器像素）
    prod2 = _crop_prod(prod)
    _prod_raw3 = prod
    try:
        _pw3, _ph3 = prod2.size
        h3 = _ph3 * min(520.0 / _ph3, 380.0 / _pw3)
    except Exception:
        h3 = 520.0
    bottom3, _ = _place(h3, 880, top_min=240)
    d.ellipse([250 - 160, bottom3 - 24, 250 + 160, bottom3 + 6], fill=A["tint"])
    _paste_product(C, _prod_raw3, 250, bottom3, 520, max_w=380)
    rows = _curate_param_rows(_wv_fix_rows(cfg.get("params_rows")), 6)
    x0, x1, y0, rh = 470, 1020, 208, 84
    for i, (k, v) in enumerate(rows):
        y = y0 + i * rh
        d.text((x0, y), k, font=_font(F_LIGHT, 26), fill=(110, 118, 130), anchor="lm")
        vf = _wv_fit(d, v, F_BOLD, 30, 270)
        d.text((x1, y), v, font=vf, fill=A["deep"], anchor="rm")
        d.line([x0, y + 46, x1, y + 46], fill=A["tint"], width=2)
        d.ellipse([x0 - 4, y + 42, x0 + 4, y + 50], fill=A["ac"])
        d.ellipse([x1 - 4, y + 42, x1 + 4, y + 50], fill=A["ac"])
    d.text((64, 952), cfg.get("size_label") or "尺寸（宽×高×深）",
           font=_font(F_LIGHT, 26), fill=(110, 118, 130), anchor="lm")
    sp = cfg.get("size_pills") or []
    _fp = _font(F_REG, 23)
    if len(sp) >= 2:
        w2 = _wv_pill_r(d, 1020, 936, sp[1], _fp, A)
        _wv_pill_r(d, 1020 - w2 - 12, 936, sp[0], _fp, A)
    elif len(sp) == 1:
        _wv_pill_r(d, 1020, 936, sp[0], _fp, A)
    else:
        _wv_pill_r(d, 1020, 936, "以实物为准", _fp, A)
    wm_paper.stamp_save(C, out, 95)


def _wp_img3(cfg, points, out, tone, ting=False):
    """白字·紫底 ③卖点：标题居中 + 2×3 浅紫 chip 卡（顶紫条+衬线序号）。"""
    A = _wv_ac(tone)
    C = wm_paper.white_bg_wm(1080, 1080, "blue")   # 烘底水印：水印只进底色，机器/字后铺盖住
    d = ImageDraw.Draw(C)
    _paste_logo(d, C, cfg, (62, 108), white=False, h=32, max_w=160, ting=ting)
    d.text((540, 108), "核 心 卖 点", font=_font(F_BOLD, 44), fill=INK, anchor="mm")
    d.rounded_rectangle([480, 152, 600, 158], 3, fill=A["ac"])
    pts = (_v8_points(points, cfg.get("params_rows")) or [])[:6]
    x0, cw, chh, gx, gy, y0 = 60, 470, 232, 20, 18, 200
    for i, t in enumerate(pts):
        r, c = divmod(i, 2)
        x = x0 + c * (cw + gx)
        y = y0 + r * (chh + gy)
        d.rounded_rectangle([x, y, x + cw, y + chh], radius=20, fill=A["tint2"])
        d.rounded_rectangle([x, y, x + cw, y + 8], radius=4, fill=A["ac"])
        d.text((x + 30, y + 56), "%02d" % (i + 1), font=_serif(30), fill=A["ac"], anchor="lm")
        if "：" in t or ":" in t:
            k, _, v = t.replace("：", ":").partition(":")
            main, sub = v.strip(), k.strip()
        else:
            seg = t.replace("，", "\x01").replace(",", "\x01").split("\x01")
            main, sub = seg[0].strip(), (seg[1].strip() if len(seg) > 1 else "")
        mf = _wv_fit(d, main, F_BOLD, 32, cw - 60)
        d.text((x + 30, y + 122), main, font=mf, fill=INK, anchor="lm")
        if sub:
            d.text((x + 30, y + 172), sub, font=_font(F_REG, 19), fill=(130, 138, 150), anchor="lm")
    d.text((540, 1004), cfg.get("model") or "", font=_font(F_REG, 20), fill=(190, 196, 204), anchor="mm")
    wm_paper.stamp_save(C, out, 95)


def _wp_img4(cfg, prod, out, tone, ting=False):
    """白字·紫底 ④尺寸：标题居中 + 线稿 + 底部宽/高/深三张浅紫数字大卡。"""
    A = _wv_ac(tone)
    C = wm_paper.white_bg_wm(1080, 1080, "blue")   # 烘底水印：水印只进底色，机器/字后铺盖住
    d = ImageDraw.Draw(C)
    _paste_logo(d, C, cfg, (62, 100), white=False, h=32, max_w=160, ting=ting)
    d.text((540, 100), "产 品 尺 寸", font=_font(F_BOLD, 44), fill=INK, anchor="mm")
    d.rounded_rectangle([490, 144, 590, 150], 3, fill=A["ac"])
    sp = cfg.get("size_pills") or []
    nums = re.findall(r"\d+", " ".join(sp))
    simg = None
    if cfg.get("sizeimg"):
        try:
            simg = _rescue_prod(_autocrop_white(_flat_white(Image.open(cfg["sizeimg"])), margin=6), None)
        except Exception:
            simg = None
    if simg is not None:
        w, h = simg.size
        sc = min(840.0 / w, 520.0 / h)
        im2 = simg.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.LANCZOS)
        im2 = im2.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))
        if len(nums) >= 3:
            try:
                im3 = _label_size_drawing(im2, int(nums[0]), int(nums[1]), int(nums[2]))
                if im3.size != im2.size:
                    sc3 = min(840.0 / im3.size[0], 520.0 / im3.size[1])
                    im2 = im3.resize((max(1, int(im3.size[0] * sc3)), max(1, int(im3.size[1] * sc3))), Image.LANCZOS)
                else:
                    im2 = im3
            except Exception:
                pass
        C.paste(im2, (int(540 - im2.size[0] / 2), 180 + max(0, int((520 - im2.size[1]) / 2))))
    else:
        sk = _sketch_rgba(prod, color=(28, 30, 34)) if prod else None
        if sk is not None:
            sc4 = min(840.0 / max(1, sk.width), 520.0 / max(1, sk.height))
            sk = sk.resize((max(1, int(sk.width * sc4)), max(1, int(sk.height * sc4))), Image.LANCZOS)
            C.paste(sk, (int(540 - sk.size[0] / 2), 180 + max(0, int((520 - sk.size[1]) / 2))), sk)
    dims = cfg.get("dims") or ([int(n) for n in nums[:3]] if len(nums) >= 3 else None)
    # 2026-12-04 用户铁律「每个型号的尺寸图都要有宽高深」：三格永远渲染，
    # 缺位格印「以实物为准」（CS34B2U1 实锤：官方只有 760×450，高没发布）
    _dp3 = cfg.get("dims_partial")
    if not (dims and all(dims)) and _dp3 and any(_dp3):
        dims = ["%d" % v if v else "以实物为准" for v in _dp3]
    if dims and all(dims):
        cards = [("宽", "%d" % dims[0] if not isinstance(dims[0], str) else dims[0]),
                 ("高", "%d" % dims[1] if not isinstance(dims[1], str) else dims[1]),
                 ("深", "%d" % dims[2] if not isinstance(dims[2], str) else dims[2])]
        x0, cw2, gx = 75, 290, 25
        for i, (lb, vv) in enumerate(cards):
            _is_num = vv != "以实物为准"
            x = x0 + i * (cw2 + gx)
            d.rounded_rectangle([x, 736, x + cw2, 736 + 170], radius=18, fill=A["tint2"])
            d.rounded_rectangle([x, 736, x + cw2, 736 + 8], radius=4, fill=A["ac"])
            d.text((x + cw2 / 2, 736 + 52), lb, font=_font(F_LIGHT, 26), fill=(130, 138, 150), anchor="mm")
            d.text((x + cw2 / 2, 736 + 118), vv,
                   font=_font(F_BOLD, 54) if _is_num else _font(F_REG, 30),
                   fill=A["deep"] if _is_num else (150, 156, 168), anchor="mm")
        d.text((x0 + 3 * cw2 + 2 * gx - 14, 736 + 154), "mm" if any(v != "以实物为准" for _, v in cards) else "",
               font=_font(F_REG, 20), fill=(170, 177, 188), anchor="rm")
        d.text((540, 962), "%s  %s" % (cfg.get("brand", ""), cfg.get("model", "")),
               font=_font(F_BOLD, 28), fill=INK, anchor="mm")
    else:
        d.text((540, 790), "%s  %s" % (cfg.get("brand", ""), cfg.get("model", "")),
               font=_font(F_BOLD, 28), fill=INK, anchor="mm")
        d.text((540, 844), "外形尺寸以实物为准 · 可咨询客服获取详细规格",
               font=_font(F_REG, 23), fill=(130, 138, 150), anchor="mm")
    wm_paper.stamp_save(C, out, 95)


# ---------------- 数据组装（参数/机图走现有抓取链） ----------------

def _http_text(url, referer=None):
    """中关村专用取页：ZOL 是 GB18030 编码，utf-8 直解会乱码。"""
    import gzip as _gz
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120",
               "Accept-Encoding": "gzip"}
    if referer:
        headers["Referer"] = referer
    _polite_wait(url)
    req = urllib.request.Request(url, headers=headers)
    with urlopen_ssl(req, timeout=25) as r:
        data = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            data = _gz.GzipFile(fileobj=io.BytesIO(data)).read()
    for enc in ("utf-8", "gb18030", "gbk"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", "replace")


# 2026-11-16 用户实锤「中关村的图片呢怎么没有」：老正则写的是 (zol-img\.com|zol\.com\.cn)/product/，
# 实际 CDN 是 2c.zol-img.com.cn/product/…（.cn 被漏掉）→ 从上线起一张都没匹配到过。
_ZOL_IMG_RE = re.compile(
    r'(?:https?:)?//[^"\'\s<>]*?zol-img\.com\.cn/product/(\d+)_(\d+)x(\d+)/([^"\'\s<>/]+?\.[A-Za-z]{3,4})')


def _zol_pic_url(it):
    """picList 条目 → CDN 原图地址。路径 = product/{picId前3}_{源宽}x{源高}/{picId后3}/{hash}.{ext}"""
    try:
        pid = str(it.get("picId") or "")
        hs = str(it.get("hash") or "")
        if len(pid) < 6 or not hs:
            return ""
        si = (it.get("sizeInfo") or {}).get("source") or ["0", "0"]
        w0, h0 = int(si[0]), int(si[1])
        if min(w0, h0) < 260:            # 缩略图/图标不要
            return ""
        ext = (it.get("extName") or "jpg").lstrip(".")
        return "https://2d.zol-img.com.cn/product/%s_%dx%d/%s/%s.%s" % (
            pid[:3], w0, h0, pid[-3:], hs, ext)
    except Exception:
        return ""


def _zol_imgs_in(html, sink):
    """详情页正文里的产品图 → sink（同图多尺寸只留最大那张）。"""
    try:
        for m in _ZOL_IMG_RE.finditer(html or ""):
            u, w, h, tail = m.group(0), int(m.group(2)), int(m.group(3)), m.group(4)
            if not u.startswith("http"):
                u = "https:" + u
            if re.search(r"logo|icon|banner|watermark|avatar", u, re.I):
                continue
            key = (m.group(1), tail)
            old = sink.get(key)
            if old is None or w * h > old[0]:
                sink[key] = (w * h, u)
    except Exception:
        pass
    return sink


def _zol_stitch_size(ddir, log=None):
    """把被切在两块交界的尺寸线稿自动拼回一张（2026-11-16 用户令「不是单单一个型号，是所有的型号」）。

    ZOL 详情页是 790×991 等宽长图切块，尺寸/安装线稿经常拦腰切在 zol_NN / zol_NN+1 之间
    （XQGL120-L732EH 实锤）。判定「跨缝线稿」两把尺：
      ① 缝上下各 15 行接近纯白（白底线稿才有）；
      ② 缝两侧的竖线列位置重合（IoU≥0.5 且重合列≥8）——照片/彩色海报不会出现这种对齐。
    命中就取上块「最后一段白带之下」到下块「第一段白带之前」拼成 zol_size.jpg。
    纯 PIL 实现，不引 numpy（打包 spec 里 numpy 在 excludes）。"""
    log = log or (lambda s: None)
    try:
        files = sorted([p for p in glob.glob(os.path.join(ddir, "zol_*.jpg"))
                        if os.path.basename(p) not in ("zol_size.jpg",)],
                       key=lambda p: int(re.sub(r"\D", "", os.path.basename(p)) or 0))
        if len(files) < 2:
            return None
        W = 200                                   # 缩略分析宽度，够判线位置又不慢

        def _small(p):
            im = Image.open(p).convert("L")
            h = max(1, int(im.height * W / im.width))
            return im.resize((W, h)), h

        def _darkrows(sm):
            data = list(sm.getdata())
            w = sm.width
            return [sum(1 for v in data[y * w:(y + 1) * w] if v < 180) for y in range(sm.height)]

        def _inkcols(sm, y0, y1):
            data = list(sm.getdata())
            w = sm.width
            cols = set()
            for y in range(y0, y1):
                base = y * w
                for x in range(w):
                    if data[base + x] < 180:
                        cols.add(x)
            return cols

        def _band(p, top):
            """块的一端（top=True 取上 30%，否则下 30%）是不是「白底线稿」：
            白占比 ≥0.4 且彩色像素 ≤15%（海报/照片/彩色卡片一票否决）。"""
            im = Image.open(p).convert("RGB")
            h = im.height
            band = (im.crop((0, 0, im.width, int(h * 0.3))) if top
                    else im.crop((0, int(h * 0.7), im.width, h)))
            band = band.resize((120, 40))
            px = list(band.getdata())
            n = float(len(px))
            white = sum(1 for r, g, b in px if min(r, g, b) > 235) / n
            color = sum(1 for r, g, b in px if max(r, g, b) - min(r, g, b) > 40) / n
            return white, color

        for i in range(len(files) - 1):
            wa, ca = _band(files[i], False)
            wb, cb = _band(files[i + 1], True)
            if wa < 0.4 or wb < 0.4 or ca > 0.15 or cb > 0.15:
                continue
            a_s, ah = _small(files[i])
            b_s, bh = _small(files[i + 1])
            A = Image.open(files[i]).convert("L")
            B = Image.open(files[i + 1]).convert("L")

            def _rows_ink(im):
                """全分辨率按列采样的每行墨量（200px 缩略图上细线会整条消失，判不准）。"""
                w, h = im.size
                raw = im.tobytes()
                xs = list(range(0, w, max(1, w // 260)))
                return [sum(1 for x in xs if raw[y * w + x] < 170) for y in range(h)]

            def _gaps(rows, lo, hi, need=10):
                res, run, st = [], 0, 0
                for y in range(lo, hi):
                    if rows[y] == 0:
                        if run == 0:
                            st = y
                        run += 1
                    else:
                        if run >= need:
                            res.append((st, y))
                        run = 0
                if run >= need:
                    res.append((st, hi))
                return res

            def _dens(rows, y0, y1):
                if y1 <= y0:
                    return 1.0
                return sum(rows[y0:y1]) / float((y1 - y0) * 260)

            ra, rb = _rows_ink(A), _rows_ink(B)
            # 起点：下 45% 里第一段「白带 + 后面跟着 ≥150px 稀疏内容（线稿）」的白带下沿
            start = 0
            for g0, g1 in _gaps(ra, int(len(ra) * 0.55), len(ra)):
                if len(ra) - g1 >= 150 and _dens(ra, g1, len(ra)) <= 0.15:
                    start = g1
                    break
            if not start:
                start = int(A.height * 0.55)
            # 终点：上 60% 里第一段「前面 ≥100px 稀疏内容」的白带上沿，再捎带紧随的短说明块
            end = 0
            for g0, g1 in _gaps(rb, int(bh * 0.05), int(bh * 0.75)):
                if g0 >= 100 and _dens(rb, 0, g0) <= 0.15:
                    end = g0
                    nxt = [x for x in _gaps(rb, g1, int(bh * 0.9)) if x[0] <= g1 + 4]
                    if nxt and nxt[0][0] - g1 <= 60 and _dens(rb, g1, nxt[0][0]) <= 0.12:
                        end = nxt[0][0]        # 尺寸说明（D1/D2/D3）跟着一起留
                    break
            if not end or end > B.height * 0.8:
                end = int(B.height * 0.45)
            top = A.crop((0, start, A.width, A.height))
            bot = B.crop((0, 0, B.width, end))
            out = Image.new("RGB", (A.width, top.height + bot.height), (255, 255, 255))
            out.paste(top.convert("RGB"), (0, 0))
            out.paste(bot.convert("RGB"), (0, top.height))
            if out.height < 300 or out.height > (A.height + B.height) * 0.95:
                continue
            # 特征复核：尺寸线稿 = 大面积白底 + 极低墨量（实测线稿 light 0.89 / ink 0.11，
            # 检测报告表 light 0.78 / ink 0.22）。_looks_like_sizeimg 那把尺是给产品候选用的，
            # 会否掉带彩色标题的尺寸图（24+25 实锤），这里单用墨量。
            g2 = out.convert("L").resize((160, 160))
            _px = list(g2.getdata())
            _n = float(len(_px))
            _light = sum(1 for v in _px if v >= 220) / _n
            _ink = sum(1 for v in _px if 40 < v < 220) / _n
            if _light < 0.8 or _ink > 0.18:
                if log:
                    log("跨缝候选 %s+%s 墨量不像线稿（light=%.2f ink=%.2f），跳过" % (
                        os.path.basename(files[i]), os.path.basename(files[i + 1]), _light, _ink))
                continue
            p = os.path.join(ddir, "zol_size.jpg")
            out.save(p, quality=92)
            log("中关村尺寸图跨缝拼接：%s + %s → zol_size.jpg（%dx%d）" % (
                os.path.basename(files[i]), os.path.basename(files[i + 1]), out.width, out.height))
            return p
        # 跨缝没有 → 单块兜底（BCD-226WGHC3E9SW zol_19 实锤：完整尺寸图自带灰底产品照，
        # 过不了严格线稿检测）：灰白底 + 低彩色 + 有长直线的块里挑墨量最低的
        best = None
        for p in files:
            try:
                im = Image.open(p).convert("RGB")
                s = im.convert("L").resize((160, 160))
                _px = list(s.getdata())
                _n = float(len(_px))
                light = sum(1 for v in _px if v >= 200) / _n
                g = im.resize((160, 160))
                gc = list(g.getdata())
                color = sum(1 for r, gr, b in gc if max(r, gr, b) - min(r, gr, b) > 40) / _n
                if light < 0.55 or color > 0.10:
                    continue
                # 全量一遍循环算行/列墨量（步进采样会漏 1-2px 细线，19 号块实测 vl=0）
                W2, H2 = im.size
                raw = im.convert("L").tobytes()
                rc = [0] * H2
                cc = [0] * W2
                i2 = 0
                for y in range(H2):
                    rcr = rc
                    ccr = cc
                    for x in range(W2):
                        if raw[i2] < 170:
                            rcr[y] += 1
                            ccr[x] += 1
                        i2 += 1
                hl = sum(1 for c in rc if c > W2 * 0.30)
                vl = sum(1 for c in cc if c > H2 * 0.30)
                if hl + vl < 2:
                    continue
                ink = sum(1 for v in _px if 40 < v < 220) / _n
                if best is None or ink < best[0]:
                    best = (ink, p)
            except Exception:
                continue
        if best and best[0] < 0.32:
            p = os.path.join(ddir, "zol_size.jpg")
            Image.open(best[1]).convert("RGB").save(p, quality=92)
            log("中关村尺寸图单块兜底：%s（ink=%.2f）→ zol_size.jpg" % (
                os.path.basename(best[1]), best[0]))
            return p
        return None
    except Exception as e:
        if log:
            log("中关村尺寸图拼接失败：%r" % (e,))
        return None


def _zol_archive(model, urls, log=None, cap=60):
    """中关村图集全量落盘到 kitset/<型号>/中关村/（2026-11-16 用户令「所有的都抓取放到 R2 里面」）。

    以前中关村图只当「候选」喂 _pick_prod，选完机图+尺寸图就 break → 大部分图根本没落盘，
    用户翻图片库只见 官网/欣盛、没有 中关村。这里独立归档：并发 2 路限速（藏着爬）、md5 去重、
    目录已有 ≥10 张就当已归档直接跳过。返回本地路径列表（可直接当候选，省二次下载）。"""
    import hashlib
    from concurrent.futures import ThreadPoolExecutor
    log = log or (lambda s: None)
    try:
        mdir = model_dir(model)
        ddir = os.path.join(mdir, "中关村")
        have = []
        if os.path.isdir(ddir):
            have = [p for p in (glob.glob(os.path.join(ddir, "*.jpg")) +
                                glob.glob(os.path.join(ddir, "*.png")))]
        if len(have) >= 10:
            if not os.path.isfile(os.path.join(ddir, "zol_size.jpg")):
                _zol_stitch_size(ddir, log)      # 已归档过的型号补拼一次，不用重下
            return have
        os.makedirs(ddir, exist_ok=True)
        seen = set()
        for p in have:
            try:
                seen.add(hashlib.md5(io.open(p, "rb").read()).hexdigest())
            except Exception:
                pass
        todo = list(dict.fromkeys([u for u in (urls or []) if u]))[:cap]

        def _one(u):
            try:
                raw = fetch(u, extra_headers={"Referer": "https://detail.zol.com.cn/"},
                            binary=True, timeout=25)
                if not raw or len(raw) < 3000:
                    return None
                h = hashlib.md5(raw).hexdigest()
                if h in seen:
                    return None
                return (h, raw)
            except Exception:
                return None

        got = 0
        with ThreadPoolExecutor(max_workers=2) as ex:
            for r in ex.map(_one, todo):
                if not r:
                    continue
                h, raw = r
                if h in seen:
                    continue
                seen.add(h)
                got += 1
                with io.open(os.path.join(ddir, "zol_%02d.jpg" % got), "wb") as f:
                    f.write(raw)
        if log and got:
            log("中关村图集归档 %d 张（%s）" % (got, ddir))
        _zol_stitch_size(ddir, log)
        return [p for p in (glob.glob(os.path.join(ddir, "*.jpg")) +
                            glob.glob(os.path.join(ddir, "*.png")))]
    except Exception as e:
        if log:
            log("中关村归档失败：%r" % (e,))
        return []


def _zol_data(model, brand, log):
    """中关村在线兜底（下架/冷门型号官网欣盛都无图无参时用）。返回 (图片URL列表, 参数kv列表)。
    直连搜索会被反爬挡（返回空页），所以走两路：直搜 → 必应中转搜 detail.zol.com.cn 详情页。
    搜索/详情页都有瞬时反爬抖动（2026-10-29 实锤：同一型号上一把 0/0、下一把 13 条参数），
    空手时歇 2 秒再试一次。"""
    import time as _t
    for attempt in (0, 1):
        imgs, props = _zol_data_once(model, brand, log if attempt == 0 else None)
        if imgs or props:
            if imgs:
                # 图集先全量归档（所有图进 中关村/，随 R2 上云），候选直接用本地文件不再二次下载
                _loc = _zol_archive(model, imgs, log)
                if _loc:
                    return _loc, props
            return imgs, props
        if attempt == 0:
            _t.sleep(2)
    return [], []


def _zol_data_once(model, brand, log):
    pages = []
    # 2026-11-23 C8U12G3 实锤：ZOL 详情页型号带空格（「卡萨帝C8 U12G3」），原样关键词
    # 必应一条都不中。型号拆空格变体（首段字母+数字后插空格）两路搜索都带上。
    _sp = re.sub(r'^([A-Za-z]\d+)(?=[A-Za-z])', r'\1 ', model).strip()
    _qvs = list(dict.fromkeys([x for x in (model, _sp) if x]))
    try:
        for _qv in _qvs:
            q = urllib.parse.quote(("%s%s" % (brand or "", _qv)).strip())
            html = _http_text("https://detail.zol.com.cn/index.php?c=SearchList&keyword=" + q)
            if html:
                pages += [u for u, t in re.findall(
                    r'href="(https://detail\.zol\.com\.cn/[^"]+?/[^"]+?\.shtml)"[^>]*>([^<]{4,60})<', html)
                    if (norm_model(model) or "")[:8] in norm_model(t)]
            if pages:
                break
    except Exception:
        pass
    if not pages:
        # 必应 RSS 抽风式限流（2026-10-29 实锤：同一查询一把有结果一把空频道）——
        # www/cn 两个入口 + count=30 变体连试，谁出结果用谁；型号原样+拆空格各来一轮
        try:
            import time as _t2
            for _qv in _qvs:
                base_q = "site:detail.zol.com.cn " + _qv
                for bu in ("https://www.bing.com/search?" + urllib.parse.urlencode({"q": base_q, "format": "rss"}),
                           "https://cn.bing.com/search?" + urllib.parse.urlencode({"q": base_q, "format": "rss"}),
                           "https://www.bing.com/search?" + urllib.parse.urlencode({"q": base_q, "format": "rss", "count": "30"})):
                    xml = _http_text(bu)
                    pages += re.findall(r"<link>(https://detail\.zol\.com\.cn/[^<]+?\.shtml)</link>", xml or "")
                    if pages:
                        break
                    _t2.sleep(1)
                if pages:
                    break
        except Exception:
            pass
    pages = [p for p in dict.fromkeys(pages) if "/param." not in p][:2]
    if log:
        log("中关村候选详情页 %d 个" % len(pages))
    imgs, props = [], []
    _sink = {}                      # (picId前3, 文件名) → (面积, 最大尺寸URL)，跨详情页/图集去重
    for page in pages:
        try:
            html2 = _http_text(page, "https://www.bing.com/")
            # 2026-11-19 详情页型号闸（BCD-335WLDPGU1 实锤串型号）：必应 RSS 候选没过任何
            # 校验，抓回来的详情页可能是别的机器。页 title 必须含请求型号前 8 位。
            _pt = (re.search(r'<title>(.*?)</title>', html2 or '', re.S) or [None, ''])[1]
            if (norm_model(model) or '')[:8] not in norm_model(_pt):
                if log:
                    log("中关村详情页型号对不上（%s），跳过" % _pt[:40])
                continue
            _zol_imgs_in(html2, _sink)
            # 参数子页：ZOL 两种结构都要吃——
            #   旧版 <p title="…"><span>键：</span>值</p>；
            #   现行表格 <th><span id="newPmName_N">键</span></th>
            #              <td><span id="newPmVal_N">值</span><em>纠错</em></td>
            # （2026-10-29 实锤：旧正则跟表格结构完全不匹配，ZOL 参数从来就没解析出来过）
            m = re.search(r'href="(/[^"]*?/param\.shtml)"', html2)
            if m:
                purl = "https://detail.zol.com.cn" + m.group(1)
                phtml = _http_text(purl, page)
                phtml = re.sub(r"<em[^>]*>.*?</em>", " ", phtml, flags=re.S)   # 去「纠错」
                for rx in (r'<p title="[^"]*"><span>\s*([^<：]+?)：?\s*</span>\s*([^<]{1,80}?)\s*</p>',
                           r'<th[^>]*>\s*<span[^>]*>\s*([^<：]{1,30}?)：?\s*</span>\s*</th>\s*'
                           r'<td[^>]*>\s*<span[^>]*>([^<]{1,80}?)\s*</span>'):
                    for km, vm in re.findall(rx, phtml):
                        k, v = km.strip(), vm.strip()
                        if k and v and v != "-" and (k, v) not in props:
                            props.append((k, v))
            # 图集（2026-11-16 用户令「所有的都抓取放到 R2」）：picture_index 页的 var picList
            # 是完整清单（hash/picId/源尺寸都有），比详情页正文捞图全得多，原图直拉
            for gal in list(dict.fromkeys(re.findall(
                    r'href="(/picture_index_\d+/index[^"]+?\.shtml)"', html2 or "")))[:3]:
                try:
                    gh = _http_text("https://detail.zol.com.cn" + gal, page)
                    ml = re.search(r"var\s+picList\s*=\s*(\[.*?\])\s*;", gh or "", re.S)
                    if not ml:
                        continue
                    for it in json.loads(ml.group(1)) or []:
                        u = _zol_pic_url(it)
                        if not u:
                            continue
                        key = (str(it.get("picId") or "")[:3], u.rsplit("/", 1)[-1])
                        old = _sink.get(key)
                        si = (it.get("sizeInfo") or {}).get("source") or [0, 0]
                        area = int(si[0]) * int(si[1])
                        if old is None or area > old[0]:
                            _sink[key] = (area, u)
                except Exception:
                    continue
            if props and len(_sink) >= 12:
                break
        except Exception:
            continue
    imgs = [u for _a, u in sorted(_sink.values(), key=lambda x: -x[0])][:60]
    if log:
        log("中关村：%d 张图 / %d 条参数" % (len(imgs), len(props)))
    return imgs, props


# 全网搜参兜底的参数键白名单：只收真参数，防把营销文案/新闻标题扯进参数表
_WEB_PARAM_KEYS = (
    "热负荷", "热效率", "灶眼", "灶头", "火力", "面板", "气源", "燃气",
    "额定", "尺寸", "外形", "净重", "毛重", "容量", "能效", "功率", "电压",
    "频率", "水压", "噪音", "风量", "风压", "控温", "温度", "材质", "内筒",
    "洗涤", "脱水", "制冷", "制热", "循环风量", "能效等级", "洗净比", "排水",
)


def _pairs_from_text(txt, out):
    """从纯文本行里抠「参数名:值」对（白名单键+防 URL 噪声），去重追加进 out。
    _web_params（网页正文）和 _glm_params（AI 联网搜参回答）共用同一套过滤口径。"""
    for line in (txt or "").splitlines():
        line = re.sub(r"^[\s*`\-•\d.、)]+", "", line.strip())   # 剥 markdown 粗体/列表符/序号
        m = re.match(r"^([\u4e00-\u9fa5A-Za-z0-9（）()／/]{2,14})[：:]\s*(\S{1,40})$", line)
        if not m:
            continue
        k, v = m.group(1).strip(), m.group(2).strip("；;，,。 ")
        if not v or len(v) > 30:
            continue
        if not any(w in k for w in _WEB_PARAM_KEYS):
            continue
        if any(w in v.lower() for w in ("http", "www.", ".com", ".cn")):
            continue
        if (k, v) not in out:
            out.append((k, v))


def _web_params(model, log=None):
    """全网搜参兜底（2026-10-29 渠道机 JZT-GGC021XABG(12T) 实锤：官网没页、
    欣盛库设计上就没参数字段、中关村没收录、参数图识别无米下锅——四路全空成废卡）。
    最后一路：必应搜型号，抓前几条结果页，从正文抠「参数名：值」对。
    键名白名单过滤；页面必须真的提到型号主段（防搜到同名别的产品）。"""
    _web_params._last_ok = False
    frag = ""
    for m in re.finditer(r"[A-Za-z0-9]{6,}", model):
        if len(m.group(0)) > len(frag):
            frag = m.group(0)
    if not frag:
        return []
    pages = []
    for host in ("https://www.bing.com", "https://cn.bing.com"):
        try:
            u = host + "/search?" + urllib.parse.urlencode({"q": model + " 参数", "format": "rss"})
            xml = _http_text(u)
            pages = [p for p in re.findall(r"<link>(https?://[^<]+)</link>", xml)
                     if "zol.com" not in p and "bing.com" not in p][:4]
            # bing.com 过滤是关键：RSS channel 级 <link> 就是必应搜索页自己，不滤的话
            # 「资料页」全是必应壳子（型号在查询串里必过 frag 检、正文却没参数）——
            # Z1 提炼永远空手（2026-11-27 实测翻车点）
        except Exception:
            pages = []
        if pages:
            break
    out = []
    for purl in pages[:4]:
        try:
            h = _http_text(purl)
        except Exception:
            continue
        if not h or frag not in h:
            continue
        txt = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", h)
        txt = re.sub(r"<[^>]+>", "\n", txt)
        txt = txt.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
        _pairs_from_text(txt, out)
        if len(out) >= 18:
            break
    if log and out:
        log("全网搜参（%s）补到 %d 条参数" % (frag, len(out)))
    _web_params._last_ok = bool(out)
    return out[:18]


def _bing_pages(model):
    """必应搜「型号 参数」抓结果页正文（2026-11-27 Z1 搜参资料源）。
    返回 [(url, 正文文本)]（每页截 5000 字防超长；页面必须真含型号主段）。"""
    frag = ""
    for m in re.finditer(r"[A-Za-z0-9]{6,}", model):
        if len(m.group(0)) > len(frag):
            frag = m.group(0)
    if not frag:
        return []
    pages = []
    for host in ("https://www.bing.com", "https://cn.bing.com"):
        try:
            u = host + "/search?" + urllib.parse.urlencode({"q": model + " 参数", "format": "rss"})
            xml = _http_text(u)
            pages = [p for p in re.findall(r"<link>(https?://[^<]+)</link>", xml)
                     if "zol.com" not in p and "bing.com" not in p][:4]
            # bing.com 过滤是关键：RSS channel 级 <link> 就是必应搜索页自己，不滤的话
            # 「资料页」全是必应壳子（型号在查询串里必过 frag 检、正文却没参数）——
            # Z1 提炼永远空手（2026-11-27 实测翻车点）
        except Exception:
            pages = []
        if pages:
            break
    out = []
    for purl in pages[:4]:
        try:
            h = _http_text(purl)
        except Exception:
            continue
        if not h or frag not in h:
            continue
        txt = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", h)
        txt = re.sub(r"<[^>]+>", "\n", txt)
        txt = txt.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
        txt = re.sub(r"[ \t]+", " ", txt)
        txt = re.sub(r"\n{2,}", "\n", txt).strip()
        if txt:
            out.append((purl, txt[:5000]))
    return out


def _z1_collect(model, brand="", cat="", log=None):
    """GLM-Z1-9B-0414 搜参核心（2026-11-27 用户令「机型参数跟卖点硅基流动的
    THUDM/GLM-Z1-9B-0414，把『品牌+品类+型号』这句话发给他找参数卖点」）。
    Z1 不联网（硅基无 web_search 工具），裸发型号必编（实测把 595×500×598 编成
    700×600×1200）——所以先必应搜型号抓资料页正文，资料喂 Z1 提炼 props+selling。
    防编硬闸：每条参数值的数字主体或纯中文值整词必须能在资料原文里找到，
    对不上的整条拒收。返回 (props, selling)。"""
    log = log or (lambda s: None)
    pages = _bing_pages(model)
    if not pages:
        log("必应没搜到 %s 的资料页，Z1 搜参跳过" % model)
        return [], []
    src = "\n\n".join("【资料%d %s】\n%s" % (i + 1, u, t) for i, (u, t) in enumerate(pages))
    try:
        import copywriter as _cw
        prompt = (
            "你是家电参数整理员。下面是网上搜到的关于「%s %s %s」的网页资料"
            "（可能含噪声、可能混着别的型号的段落）。\n"
            "任务：只提取型号 %s 本机的规格参数与产品卖点。\n"
            "props：每条 [\"参数名\",\"参数值\"]，只收硬规格（容量/外形尺寸宽高深/功率/电压/"
            "频率/能效等级/净重/噪音/水压/特色功能等），参数值必须逐字来自资料"
            "（不许换算、不许拼凑、不许推测）；资料里没有的参数一条都不许写；"
            "混进来的其他型号参数一律不要。\n"
            "selling：5-8 条卖点，每条≤30字，只能引用资料里出现过的参数和功能，绝不编造。\n"
            "只输出纯 JSON 不要代码块围栏：{\"props\": [[\"参数名\",\"参数值\"], ...], "
            "\"selling\": [\"...\", ...]}。资料里几乎没有可用信息就输出 "
            "{\"props\": [], \"selling\": []}。\n\n%s"
            % (brand, cat, model, model, src[:12000]))
        r = _cw._z1_chat(prompt)
        m = re.search(r"\{[\s\S]*\}", str(r))
        if not m:
            log("Z1 搜参：响应里没有 JSON")
            return [], []
        d = json.loads(m.group(0))
        props = [(str(k).strip(), str(v).strip())
                 for k, v in (d.get("props") or [])
                 if isinstance(k, str) and isinstance(v, str)
                 and str(k).strip() and str(v).strip()
                 and len(str(k).strip()) <= 24 and len(str(v).strip()) <= 48
                 and any(w in str(k).strip() for w in _WEB_PARAM_KEYS)]
        selling = [str(s).strip() for s in (d.get("selling") or [])
                   if isinstance(s, str) and 0 < len(str(s).strip()) <= 50]
    except Exception as e:
        log("Z1 搜参调用失败（%r）" % (e,))
        return [], []

    # —— 防编硬闸：值必须在资料原文里有据可查（数字主体全命中 / 纯中文值整词命中）——
    all_txt = re.sub(r"\s+", "", src)

    def _grounded(v):
        vv = re.sub(r"\s+", "", str(v))
        if not vv:
            return False
        nums = re.findall(r"\d+(?:\.\d+)?", vv)
        if nums:
            return all(n in all_txt for n in nums)
        return vv in all_txt

    props_ok = [(k, v) for k, v in props if _grounded(v)]
    if props_ok:
        log("Z1 搜参：提炼 %d 条、资料有据 %d 条、卖点 %d 条"
            % (len(props), len(props_ok), len(selling)))
        if log and len(props_ok) < len(props):
            _bad = [k for k, v in props if (k, v) not in props_ok]
            log("Z1 搜参：无据剔除 %d 条（%s）" % (len(props) - len(props_ok), "、".join(_bad[:6])))
    else:
        log("Z1 搜参：没提炼出有据参数（资料里确实没有），卖点一并弃用")
        selling = []
    return props_ok, selling


def _glm_params(model, log=None):
    """glm-4.5-flash 真联网搜参（2026-11-27 用户令「联网搜参换了」）：必应都
    搜不到时的补参层。从「必应抓页喂 Z1 提炼」换成 copywriter._chat_web
    （glm-4.5-flash 挂 web_search 工具真上网搜，免费；4.6V-Flash 挂搜索 429 实锤已拆）。
    值仍走 _pairs_from_text 白名单硬闸——只收真参数键，AI 编造的键进不了参数表。
    没搜到返回空，绝不比现状差。"""
    _glm_params._last_ok = False
    out = []
    try:
        import copywriter as _cw
        txt = _cw._chat_web(
            "搜索家电型号「%s」的产品参数（额定容量/尺寸/功率/能效等），"
            "只输出参数列表，每行格式严格为「参数名:值」，"
            "例如「额定容积:100L」。最多 12 行，搜不到的参数不要编造。" % model)
        _pairs_from_text(txt, out)
    except Exception:
        out = []
    # 2026-12-04 品类整改：搜「CS34B2U1」会把别家产品的参数混进来（34L/额定功率
    # 700W/热水器键 实锤）——按蓝底口径认出的具体品类做互斥过滤，键值带其它
    # 家电类型词的整行丢弃；认不出具体品类时退旧的品类矛盾键闸。
    try:
        _sc = {}
        try:
            _sp = os.path.join(model_dir(model), "set.json")
            if os.path.isfile(_sp):
                _sc = json.load(io.open(_sp, encoding="utf-8")).get("cfg") or {}
        except Exception:
            _sc = {}
        _kt = known_type(model) or detect_type(_sc.get("title"), _sc.get("line1"), _sc.get("line2"),
                          _sc.get("cat"))
        if _kt:
            out = [(k, v) for k, v in out
                   if not any(w in (str(k) + str(v))
                              for w in type_conflict_words(str(k) + str(v), _kt))]
        else:
            out = [(k, v) for k, v in out if not _cat_key_banned(model, str(k), None)]
    except Exception:
        pass
    _glm_params._last_ok = bool(out)
    if log and out:
        log("联网搜参（glm-4.5-flash web_search）：%d 条" % len(out))
    return out[:12]


def _r2_pull(model, log=None):
    """2026-11-11 用户令「不应该是去 R2 拿图嘛，怎么又去爬虫了」：蓝底取图**先问云端 R2
    官网图库**（worker GET /kitidx + /kitimg2），命中就直接落 kitset/<型号>/<相对路径>
    并返回本地绝对路径列表，调用方据此跳过官网/欣盛爬虫。
    本地已有同名图（>1KB）不再重复下载；云端没这型号 / 查询失败 → 返回 [] 照旧爬。"""
    try:
        import cloud as _cl
    except Exception:
        return []
    try:
        nm = norm_model(model) or re.sub(r"\s+", "", str(model or ""))
        md = model_dir(model)
    except Exception:
        return []
    try:
        keys, err = _cl.kit_list_cloud(nm)
    except Exception as e:
        keys, err = None, str(e)
    if keys is None:
        if log:
            log("云端图库查询失败（%s），照常爬取" % err)
        return []
    if not keys:
        if log:
            log("云端图库没有这个型号，照常爬取")
        return []
    out = []
    for rel in keys[:48]:
        rel = str(rel).replace("\\", "/").strip().lstrip("/")
        parts = [p for p in rel.split("/") if p]
        if not parts or any(p in (".", "..") for p in parts):
            continue
        fp = os.path.join(md, *parts)
        try:
            if os.path.isfile(fp) and os.path.getsize(fp) > 1024:
                out.append(fp)
                continue
        except Exception:
            pass
        try:
            raw, _e = _cl.kit_fetch_cloud(nm + "/" + rel)
        except Exception:
            raw = None
        if not raw or len(raw) < 512:
            continue
        try:
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            with io.open(fp, "wb") as f:
                f.write(raw)
            out.append(fp)
        except Exception:
            pass
    if out and log:
        log("云端 R2 图库命中 %d 张，直接取用（不爬官网/欣盛）" % len(out))
    return out


# ---------------- 婷专用老链（2026-11-23 用户令「宝是宝婷是婷」分家） ----------------
# 以下两函数为 v3.0.87 原版行为（pubwork 爬虫→R2→官网→欣盛→中关村→必应→GLM），
# 仅婷套图（white_hero）/婷宝版配文相关链路使用；宝套图/宝三文案走新版（官网→说明书两层）。

def _gather_info_legacy(model, log, force=0):

    """pubwork 爬虫 → 官网三站 → 欣盛，三路凑 props/brand/title/price/url。

    返回 (info, data imgs_urls)；info 至少含 model/brand/title/props。"""

    info = None

    try:

        import pubwork

        # kitset 权威副本优先（2026-10-29 聚光独立体系）：蓝底上次抓的真参数在自己家

        info = load_kinfo(model) or pubwork.load_info(model)

        # 2026-11-19 型号自报闸门：历史缓存可能存着串页脏数据（BCD-335WLDPGU1 缓存成

        # BCD-342WLLFDEDW9U1 实锤），页面标型号对不上 → 弃缓存重抓，绝不拿别家机器出图

        _mm = pubwork._model_mismatch(info, model)

        if _mm:

            if log:

                log("缓存参数型号对不上（页面标 %s ≠ 请求 %s），弃缓存重抓" % (_mm, model))

            info = None

        if not info or not (info.get("props") or []):

            info = pubwork.work(model, prog=lambda p, m: (log(m) if log else None))

    except Exception as e:

        if log:

            log("pubwork 未命中（%s）" % e)

        info = None

    imgs = []

    data = None

    xs = None

    # 2026-11-11 用户令「不应该是去 R2 拿图嘛，怎么又去爬虫了」：先取云端 R2 图库

    _r2 = _r2_pull(model, log)

    if _r2:

        for _p in _r2:

            _par = os.path.basename(os.path.dirname(_p))

            imgs.append((_p, _par if _par in _SRC_TAG_DIRS else "其他"))

    # 2026-11-16 用户令「所有的都抓取放到 R2 里面」：以前是「R2 有图 + 参数够」就整体不爬，

    # 官网/欣盛/中关村三源各只有一部分图，尺寸线稿这种只在详情长图里的永远补不上。

    # 改成按来源目录独立判断——哪个来源目录里一张图都没有就去补那个来源，

    # 每个来源只补一次（抓过即跳过），既不重复爬也不留空档。

    _mdir_src = model_dir(model)



    def _src_has(_sub):

        _p = os.path.join(_mdir_src, _sub)

        try:

            return os.path.isdir(_p) and any(

                f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) for f in os.listdir(_p))

        except Exception:

            return False



    _miss_gw = not _src_has("官网")

    _miss_xs = not _src_has("欣盛")

    _miss_zol = not _src_has("中关村")

    _low_props = len((info or {}).get("props") or []) < 5

    # 2026-11-24 用户令「官网的文件夹就是放官网抓取的」：force=1 官网层强制重抓
    #（官网/ 目录可能是旧链错位图，_src_has 只看「有图」会误判已抓）。
    if _miss_gw or _low_props or force:

        try:

            data = fetch_official(model, log, need_imgs=True)   # need_imgs：参数库命中也要抓官网图

        except Exception:

            data = None

    if _miss_xs or _low_props:

        try:

            xs = fetch_xinsheng(model, log)

        except Exception:

            xs = None

    for src, _tag in ((data, "官网"), (xs, "欣盛")):

        if src and src.get("imgs"):

            # 2026-10-31 用户令：下载的图按来源分文件夹——候选带来源标签，

            # _pick_prod 落盘时进 官网\ / 欣盛\ 子目录

            imgs.extend([(u, _tag) for u in src["imgs"] if u])

    if imgs:

        # 大图变体优先（_1200 > 其他 > _600）：透明底机图锁定不比面积，先到先得，

        # 600px 小图先到会顶掉 1200px 大图导致成图发糊（2026-10-22 XQS100 用户实锤）

        imgs = sorted(imgs, key=lambda it: 0 if "_1200" in it[0] else (2 if "_600" in it[0] else 1))

    if not info:

        info = {}

    if not (info.get("props") or []):

        props = []

        for src in (data, xs):

            for _g, kv in ((src or {}).get("groups") or []):

                for k, v in (kv or []):

                    if str(k) and str(v) and (str(k), str(v)) not in props:

                        props.append((str(k), str(v)))

        if props:

            info["props"] = props

    # 官网参数并集（2026-10-28 用户令）：pubwork/欣盛先到的 props 常缺「尺寸」键

    # （EB100Z35Pro2 官网明摆着 尺寸(宽*高*深)mm=550*1030*570 却没进 props 实锤）——

    # 官网命中的键追加到 props 尾部、不动已有顺序；_parse_dims 按键名找尺寸，补上即出真尺寸

    if (data or {}).get("groups") and info.get("props") is not None:

        _have = {str(k).strip() for k, _ in (info.get("props") or [])}

        for _g, kv in (data.get("groups") or []):

            for k, v in (kv or []):

                ks, vs = str(k).strip(), str(v).strip()

                if ks and vs and ks not in _have:

                    info["props"].append((ks, vs))

                    _have.add(ks)

    # 全网搜参兜底（2026-10-29 用户令）：pubwork/官网/欣盛/中关村全空时（渠道机实锤），

    # 必应搜型号从结果页正文抠参数。已有键不覆盖；凑不满 5 条才算「参数残缺」才触发。

    # 负缓存（2026-10-29 用户令「反复跑完没有就提示没有」）：试过没有的 2 天内不再跑（重出会清掉重试）。

    _mdir = model_dir(model)

    # 中关村全量参数源（2026-10-29 LTD-575WDS9U1 实锤：leader 官网 WAF 拦 IP 403、

    # pubwork/欣盛 0 参数、必应 0 结果，ZOL 却有 23 条全参数）——必应之前先问 ZOL，

    # 图也并进候选。负缓存键 zol_params 与 _ensure_dims 的 zol_dims（尺寸专用）分开。

    # 2026-11-16 用户令「所有的都抓取放到 R2 里面」：中关村从「参数 <5 条才兜底」

    # 改成「缺中关村图也要抓」（_miss_zol 由上面分源判断给出），图并进候选、参数照旧补缺。

    if (_miss_zol or len(info.get("props") or []) < 5) and not _neg_get(_mdir, "zol_params"):

        try:

            _zi, _zp = _zol_data(model, (info.get("brand") or ""), log)

            if _zi:

                imgs.extend([(u, "中关村") for u in _zi if u])

            if _zp:

                _have = {str(k).strip() for k, _v in (info.get("props") or [])}

                for k, v in _zp:

                    if str(k).strip() not in _have:

                        info.setdefault("props", []).append((str(k), str(v)))

                if log:

                    log("中关村补全参数：%d 条（合计 %d 条）" % (len(_zp), len(info.get("props") or [])))

            if not _zp:

                _neg_set(_mdir, "zol_params")

                if log:

                    log("中关村没有参数（已记住，7 天内不再重复找）")

        except Exception as e:

            if log:

                log("中关村补参失败：%r" % (e,))

    # 电子说明书/欣盛图参兜底（2026-11-21 用户令，与 copywriter 同源）：中关村/必应/GLM

    # 对渠道机全落空时，先问海尔电子说明书（纯接口秒级），再欣盛详情长图视觉读参。

    # 只补缺键不覆盖；各自负缓存，试过没有 7 天内不再跑（重出清负缓存即重试）。

    if len(info.get("props") or []) < 5 and not _neg_get(_mdir, "hzy_params"):

        try:

            _hp = _hzy_params(model, log)

            if _hp:

                _have = {str(k).strip() for k, _v in (info.get("props") or [])}

                for k, v in _hp:

                    if str(k).strip() not in _have:

                        info.setdefault("props", []).append((str(k), str(v)))

                if log:

                    log("电子说明书补参：%d 条（合计 %d 条）" % (len(_hp), len(info.get("props") or [])))

            else:

                _neg_set(_mdir, "hzy_params")

                if log:

                    log("电子说明书没有参数（已记住，7 天内不再重复找）")

        except Exception as e:

            if log:

                log("电子说明书补参失败：%r" % (e,))

    if len(info.get("props") or []) < 5 and not _neg_get(_mdir, "xs_img_params"):

        try:

            if xs is None:

                xs = fetch_xinsheng(model, log)

            _xp = _xs_img_params(model, xs, log)

            if _xp:

                _have = {str(k).strip() for k, _v in (info.get("props") or [])}

                for k, v in _xp:

                    if str(k).strip() not in _have:

                        info.setdefault("props", []).append((str(k), str(v)))

                if log:

                    log("欣盛图读参补参：%d 条（合计 %d 条）" % (len(_xp), len(info.get("props") or [])))

            else:

                _neg_set(_mdir, "xs_img_params")

                if log:

                    log("欣盛图读参没有结果（已记住，7 天内不再重复找）")

        except Exception as e:

            if log:

                log("欣盛图读参补参失败：%r" % (e,))

    if len(info.get("props") or []) < 5 and not _neg_get(_mdir, "web_params"):

        try:

            for k, v in _web_params(model, log):

                if str(k).strip() not in {str(x).strip() for x, _ in (info.get("props") or [])}:

                    info.setdefault("props", []).append((str(k), str(v)))

        except Exception:

            pass

        if not _web_params._last_ok:

            _neg_set(_mdir, "web_params")

            if log:

                log("全网搜参没有结果（已记住，7 天内不再重复找）")

        # GLM 联网搜参（2026-10-29 用户令「把 GLM 加上让它去找」）：必应也空才动用，

        # glm-4.5-flash 挂 web_search 真上网搜，免费。同样只补缺键、绝不覆盖已有参数。

        if len(info.get("props") or []) < 5 and not _neg_get(_mdir, "glm_params"):

            try:

                for k, v in _glm_params(model, log):

                    # 品类↔参数键矛盾闸（2026-12-02 CS34B2U1 实锤）：价格表品类
                    # 权威先验，键与品类矛盾（灶不该有容量/内胆/烧烤）直接拒收
                    if _cat_key_banned(model, str(k), info):
                        if log:
                            log("品类矛盾参数拒收：%s" % str(k)[:24])
                        continue

                    if str(k).strip() not in {str(x).strip() for x, _ in (info.get("props") or [])}:

                        info.setdefault("props", []).append((str(k), str(v)))

            except Exception:

                pass

            if not _glm_params._last_ok:

                _neg_set(_mdir, "glm_params")

                if log:

                    log("GLM 联网搜参也没有结果（已记住，7 天内不再重复找）")

    if not (info.get("title") or ""):

        for src in (data, xs):

            if src and src.get("pname"):

                info["title"] = str(src["pname"])

                break

    # 品类防串（2026-11-21 CWC8-B57GHU1 实锤）：标题只剩裸型号、cat 废词「电器」时，

    # 欣盛/官网 pname（「卡萨帝洗碗机8套…」）是唯一靠谱品类来源——认出品类词就升级

    # cat/title，否则卖点模板掉进通用分支，洗碗机会被写成「冷藏冷冻分储」冰箱话术。

    # 活抓拿不到 pname 就退本地欣盛库（xinsheng.sqlite3，name 里带品类词、category 列直接是中文品类）。

    try:

        import pei_core as _pc2

        _cn = (_pc2.cat_name(info) or "").strip()

        if not _cn or _cn in ("电器", "家电"):

            _pn = ""

            for _src in (data, xs):

                if (_src or {}).get("pname"):

                    _pn = str(_src["pname"])

                    break

            if not _pn:

                try:

                    import sqlite3 as _sq3

                    _dbp = os.path.join(os.environ.get("LOCALAPPDATA", ""), "ModelLookup", "xinsheng.sqlite3")

                    _db = _sq3.connect(_dbp)

                    _db.row_factory = _sq3.Row

                    _rows = _db.execute("select name from products where name like ? limit 10",

                                        ("%" + norm_model(model) + "%",)).fetchall()

                    _best = ""

                    for _r in _rows:

                        _nm = str(_r["name"] or "")

                        if next((w for w in _pc2.CAT_WORDS if w in _nm), ""):

                            _best = _nm   # 优先带品类词的（跳过「碗柜可配CWC8」这类配件名）

                            break

                        if not _best and _nm:

                            _best = _nm

                    _pn = _best

                    _db.close()

                except Exception:

                    _pn = ""

            # ③ 自家价格表兜底（2026-11-22 CWC16-B07BK 实锤：全网都搜不到的新机

            # 在自家表里 cat/品名 一定有——cat 列直接是中文品类、n 是完整商品名。

            # 全网五路+本地欣盛库全落空时，这是永不失败的最后一层）

            try:

                import payload as _pl

                _nm2 = norm_model(model) or ""

                for _r in (_pl.get_payload().get("rows") or []):

                    _mo = str(_r.get("mo") or _r.get("c") or "")

                    if _nm2 and norm_model(_mo) == _nm2:

                        _cat2 = str(_r.get("cat") or "").strip()

                        _n2 = str(_r.get("n") or "").strip()

                        if _cat2 and _cat2 not in ("", "电器", "家电"):

                            info["cat"] = _cat2

                        if _n2:

                            _pn = _n2

                            if not any(w in str(info.get("title") or "") for w in _pc2.CAT_WORDS):

                                info["title"] = _n2

                        if log and (_cat2 or _n2):

                            log("品类/品名从自家价格表认出：%s / %s" % (_cat2, _n2[:44]))

                        break

            except Exception:

                pass

            _w = next((w for w in _pc2.CAT_WORDS if w in _pn), "")

            if _w:

                info["cat"] = _w

                _tt = str(info.get("title") or "")

                if not any(w in _tt for w in _pc2.CAT_WORDS):

                    info["title"] = _pn   # 裸型号标题升级成带品类的真名

                if log:

                    log("品类从 pname 认出：%s（标题升级：%s）" % (_w, info["title"]))

    except Exception:

        pass

    if not (info.get("brand") or ""):

        t = (info.get("title") or "") + " " + model

        info["brand"] = "卡萨帝" if "卡萨帝" in t else ("统帅" if "统帅" in t or "Leader" in t else "海尔")

    info.setdefault("model", norm_model(model) or model)

    if info.get("url"):

        try:

            import pei_core as _pc

            _c = _pc.cat_from_url(info["url"])

            if _c:

                info["cat"] = _c  # 缓存里的 cat 可能是旧映射（HKC3000 净水机被标洗衣机实锤），按 URL 现算覆盖

        except Exception:

            pass

    # 抓到参数就落盘（2026-10-29 LTD-575WDS9U1 实锤：凑到 23 条却只活在内存，

    # info.json 永远 0 条，下回生成又从头来）。只写有目录的（本地已有素材的）。

    if (info.get("props") or []) and info.get("dir"):

        try:

            import pubwork as _pw

            _disk = _pw.load_info(model)

            _disk_n = len((_disk or {}).get("props") or [])

            if len(info["props"]) > _disk_n:

                _disk = dict(_disk or info)

                _disk["props"] = info["props"]

                if info.get("title"):

                    _disk.setdefault("title", info["title"])

                _pw._save_info(_disk)

                if log:

                    log("参数落盘：%d 条（原 %d 条）" % (len(info["props"]), _disk_n))

            # kitset 权威副本（2026-10-29 聚光独立体系）：蓝底抓的真参数落自己家，

            # 聚光读这份——写文案目录就算删了也不影响蓝底/聚光

            try:

                _kc = dict(_disk or info)

                _kc["props"] = info["props"]

                _kc["dir"] = model_dir(model)

                os.makedirs(_kc["dir"], exist_ok=True)

                with io.open(os.path.join(_kc["dir"], "info.json"), "w", encoding="utf-8") as f:

                    json.dump(_kc, f, ensure_ascii=False, indent=1)

            except Exception:

                pass

        except Exception:

            pass

    return info, imgs



# 已知尺寸表（2026-10-29 建）：官网/中关村都拿不到尺寸时，先查这张手工表兜底。
# v3.0.95 删视觉链区间时误吞了本定义，2026-11-27 从 v3.0.94 原样找回。
_KNOWN_DIMS = {
    "BCD-360WDCL": (630, 1905, 680),
    # 2026-12-04 用户实锤要全：太平洋产品库官方参数页 760×450×83（与说明书 760×450、
    # 开孔 700×400、净重 14.3kg 全部吻合，多方一致），尺寸铁律三格全出真数
    "CS34B2U1": (760, 83, 450),
}

# ---------------- 具体品类探测 + 跨品类互斥（2026-12-04 文案三列全崩整改） ----------------
# CS34B2U1 实锤：蓝底口径只有「厨电」大类 → AI 自己瞎猜具体类型（科科写燃气灶、
# 文案三写电热水器、东星斑搬来 700W 洗碗机参数），联网搜参又把别家产品的
# 34L/额定功率 700W 混进真数据池。病根=没人认出「电磁灶」。这三件套一起治：
_APPLIANCE_TYPES = ("嵌入式电磁灶", "双头电磁灶", "电磁灶", "电陶炉", "集成灶", "燃气灶",
                    "吸油烟机", "油烟机", "消毒柜", "蒸烤箱", "烤箱", "微波炉", "洗碗机",
                    "电热水器", "燃气热水器", "热水器", "净水器", "冰箱", "冷柜", "酒柜",
                    "洗衣机", "干衣机", "空调", "电视", "破壁机", "电风扇", "取暖器")


def detect_type(*texts):
    """从各路资料里认出具体品类：按来源顺序，先到先得；同一来源里
    命中次数多者优先、次数同则词长长者优先。认不出返回 ''。"""
    for blob_t in texts:
        blob = str(blob_t or "")
        if not blob:
            continue
        _cnt = {}
        for w in _APPLIANCE_TYPES:
            _c = blob.count(w)
            if _c:
                _cnt[w] = (_c, len(w))
        if _cnt:
            # 次数优先，其次词长（「电热水器」压过「热水器」），最后词表序
            return sorted(_cnt.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))[0][0]
    return ""


def type_conflict_words(text, keep):
    """text 里出现的、除 keep 以外的家电类型词——互斥 ban / 脏参数过滤用。"""
    _t = str(text or "")
    return [w for w in _APPLIANCE_TYPES if w != keep and w in _t]


# 型号级品类修正表（2026-12-04）：抓取源（云端图库/官网页面）把型号品类标错时，
# 人工核实事实压过自动抓取——CS34B2U1 云端源头标「燃气灶」实锤（说明书封面 =
# 嵌入式双头电磁灶，总功率 3400W/右灶 2600W/面板 760×450/开孔 700×400 全吻合）。
# 不修这个，软件内点「重新生成」就会回退燃气灶口径，三列文案跟着崩。
_KNOWN_TYPES = {
    "CS34B2U1": "嵌入式双头电磁灶",
}


def known_type(model):
    """型号级人工核实品类：命中返回修正值，没命中返回 ''。"""
    m = str(model or "").strip().upper()
    if not m:
        return ""
    v = _KNOWN_TYPES.get(m)
    if not v:
        try:
            v = _KNOWN_TYPES.get(norm_model(m) or "")
        except Exception:
            v = None
    return str(v or "")

def _ensure_dims_legacy(info, mdir, img_urls=None, log=None):

    """尺寸补漏（2026-10-29 用户令）：参数里没外形尺寸、又没有官方尺寸图时，

    去中关村参数页把「外形尺寸」等缺键并进 props（已有键绝不覆盖）。

    官网有图有参时主兜底不触发，但官网参数表可能就是没尺寸键（XQG100-H28E 实锤：

    ZOL 详情页 index2180682 有外形尺寸，官网没有）。蓝底 generate 与聚光 img_size 共用。

    返回 (info, img_urls)。有官方尺寸图时不补——图上数字才权威（ES60H-Q3 图文矛盾实锤）。"""

    log = log or (lambda s: None)

    model = (info.get("model") or "").strip()

    pd0 = pei_core.prop_dict(info.get("props") or [])

    have_si = bool(mdir and os.path.isfile(os.path.join(mdir, "sizeimg.jpg")))

    # 灶具式两段尺寸也算「有尺寸」（2026-10-29 JZT-QHA7BE9 实锤：官网给了

    # 台面730*420/挖孔650*350，这里却跑去中关村找不存在的「外形尺寸」白烧一轮）

    if have_si or _parse_dims(pd0) or any(k in pd0 for k in ("台面尺寸", "挖孔尺寸", "开孔尺寸")) \
            or _KNOWN_DIMS.get(model) or _KNOWN_DIMS.get(norm_model(model) or ""):

        return info, img_urls

    log("参数里没外形尺寸，去中关村补…")

    if mdir and _neg_get(mdir, "zol_dims"):

        log("中关村补参已试过没有（7 天内不重复找）")

        return info, img_urls

    try:

        zi, zp = _zol_data(model, (info.get("brand") or ""), log)

    except Exception as e:

        log("中关村补参失败：%r" % (e,))

        if mdir:

            _neg_set(mdir, "zol_dims")

        return info, img_urls

    if zi and not img_urls:

        img_urls = [(u, "中关村") for u in zi if u]

    if zp:

        have = {str(k) for k, _v in (info.get("props") or [])}

        for k, v in zp:

            if str(k) not in have:

                info.setdefault("props", []).append((k, v))

        log("中关村补参：%d 条（合计 %d 条）" % (len(zp), len(info.get("props") or [])))

    elif mdir and not _parse_dims(pei_core.prop_dict(info.get("props") or [])):

        _neg_set(mdir, "zol_dims")

        log("中关村也没有尺寸参数（已记住，7 天内不再重复找）")

    return info, img_urls



def _ai_web_params(model, info, log=None):
    """AI 补参（2026-11-27 用户令「机型参数跟卖点硅基流动的THUDM/GLM-Z1-9B-0414，
    把『卡萨帝厨电鉴赏家C7消毒柜ZQD100F-C7MAGU1』这句话发给他找参数卖点，打包
    回来生成图」）：官网三站+说明书全空手时，必应搜型号抓资料页喂 GLM-Z1 提炼
    props+selling（Z1 不联网，资料先行防编造，值必须资料有据）。硬校验：k≤24 字、
    v≤48 字；合格并入 info（props 追加、不覆盖已有键；selling 直接给）返回 True。"""
    log = log or (lambda s: None)
    brand = str((info or {}).get("brand") or "").strip()
    cat = str((info or {}).get("cat") or "").strip()
    try:
        props, selling = _z1_collect(model, brand, cat, log)
        if len(props) < 3:
            log("AI 补参：有据参数 %d 条（<3 弃用，防编造）" % len(props))
            return False
        _have = {str(k).strip() for k, _ in (info.get("props") or [])}
        _add = [(k, v) for k, v in props if k not in _have]
        info["props"] = list(info.get("props") or []) + _add
        if selling and not (info.get("selling") or []):
            info["selling"] = selling
        log("AI 补参（GLM-Z1）：+%d 条参数 + %d 条卖点"
            % (len(_add), len(selling)))
        return True
    except Exception as e:
        log("AI 补参失败（不影响主链）：%r" % (e,))
        return False


def _gather_info(model, log, force=0):
    """宝链（2026-11-23 用户令「图片加一个中关村的，参数只抓说明书网站的」）：
    参数 = 官网三站 → 说明书站（两层，别的来源一概不抓）；
    图 = 官网三站 → 说明书站 → 欣盛商城 → 中关村（四层，中关村只补图）；
    R2 图库/pubwork 爬虫/必应/GLM 联网搜参全下线，自家价格表品类兜底保留。
    返回 (info, data imgs_urls)；info 至少含 model/brand/title/props。"""
    info = None
    try:
        # kitset 权威副本（2026-10-29 聚光独立体系）：蓝底上次抓的真参数在自己家
        info = load_kinfo(model)
        # 2026-11-19 型号自报闸门：历史缓存可能存着串页脏数据（BCD-335WLDPGU1 缓存成
        # BCD-342WLLFDEDW9U1 实锤），页面标型号对不上 → 弃缓存重抓，绝不拿别家机器出图
        if info:
            import pubwork as _pw_chk
            _mm = _pw_chk._model_mismatch(info, model)
            if _mm:
                if log:
                    log("缓存参数型号对不上（页面标 %s ≠ 请求 %s），弃缓存重抓" % (_mm, model))
                info = None
    except Exception:
        info = None
    imgs = []
    data = None
    book = None
    _mdir_src = model_dir(model)

    def _src_has(_sub):
        _p = os.path.join(_mdir_src, _sub)
        try:
            return os.path.isdir(_p) and any(
                f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) for f in os.listdir(_p))
        except Exception:
            return False

    _miss_gw = not _src_has("官网")
    _low_props = len((info or {}).get("props") or []) < 5
    # 2026-12-08 用户令「所有找图/参数/说明书全从聚水潭找，全部不要旧的」：
    # 聚水潭商品档案（jsh.com/pc-goods/my-goods）是唯一优先源——图和参数都从自家
    # 商品档案拿。未绑定/会话失效自动登录（账密内置），冒验证码才要人工（窗口已
    # 拉起，用户输完点登录即可）；聚水潭没抓到时退旧链出图，绝不空手。
    _jsh_hit = False
    try:
        import jsh as _jsh
        if not _jsh.logged_in():
            if not _jsh.ensure_login(log):
                raise _jsh.JshAuthError("聚水潭等待人工绑定（窗口已打开）")
        jinfo, jimgs = _jsh.gather(model, log)
        if jinfo:
            # 商品档案是权威：brand/title/cat/selling 整包用聚水潭；props 并入
            # kitset 权威副本的独有键（说明书读参这些本地已核实的行不丢）
            _old = info or {}
            _have = {str(k).strip() for k, _v in (jinfo.get("props") or [])}
            _old_add = [(k, v) for k, v in (_old.get("props") or [])
                        if str(k).strip() not in _have]
            jinfo["props"] = list(jinfo.get("props") or []) + _old_add
            if _old.get("model") and not jinfo.get("model"):
                jinfo["model"] = _old["model"]
            info = jinfo
            _jsh_hit = True
            if log:
                log("聚水潭商品档案接管：%s（参数合计 %d 条）"
                    % (jinfo.get("title") or model, len(jinfo.get("props") or [])))
        for u, tag in (jimgs or []):
            imgs.append((u, "聚水潭"))
    except Exception as e:
        if log:
            log("聚水潭源没抓到（退旧链出图）：%s" % e)
    if _jsh_hit:
        # 聚水潭已给参数+图：跳过官网层（不再抓官网——用户令「全部不要旧的」），
        # 说明书站只补尺寸线稿（官方尺寸源头仍只在说明书）。
        if log:
            log("按用户令跳过官网/欣盛层（聚水潭为唯一商品源）")
        book = None
        try:
            book = _book_fetch(model, log) if callable(globals().get("_book_fetch")) else None
        except Exception as _be:
            if log:
                log("说明书补抓失败（不影响聚水潭主源）：%r" % (_be,))
            book = None
        if book and book.get("rows"):
            have = {str(k) for k, _v in (info.get("props") or [])}
            for k, v in book["rows"]:
                if str(k) not in have:
                    info.setdefault("props", []).append((k, v))
            if log:
                log("说明书补参：%d 条（合计 %d 条）" % (len(book["rows"]), len(info.get("props") or [])))
        if book and book.get("imgs"):
            imgs.extend([(u, "说明书") for u in book["imgs"] if u])
        return info, imgs
    # force=1（完整重出）时官网层
    # 强制重抓——官网/ 目录里躺着的可能是旧链错位图（说明书示意图，srcmap 来源≠官网），
    # _src_has 只看「目录里有图」会误判官网已抓、官网参数（含能效等级）永远进不来。
    if _miss_gw or _low_props or force:
        try:
            data = fetch_official(model, log, need_imgs=True)   # need_imgs：参数库命中也要抓官网图
        except Exception:
            data = None
    if data and data.get("imgs"):
        # 2026-10-31 用户令：下载的图按来源分文件夹——候选带来源标签，
        # _pick_prod 落盘时进 官网\ 子目录
        imgs.extend([(u, "官网") for u in data["imgs"] if u])
    # 说明书站全量（新链第二层）：2026-11-24 用户令「把官网的数据跟说明书的数据合并
    # 给AI」——官网命中也照打（纯接口秒级+本地缓存+三层防串机）：参数补缺（制冷剂/
    # 防触电/气候类型这些说明书独有键官网参数表没有，BCD-243WGHC2E7SW 实锤 24 vs 16
    # 各有独有）、官网有图只补尺寸线稿（官方源头只在说明书）。
    if True:
        try:
            book = _book_fetch(model, log)
        except Exception as e:
            if log:
                log("说明书站全量抓取失败：%r" % (e,))
            book = None
    if book:
        if not info:
            info = {}
        # 2026-11-23 扫描版 PDF 说明书（C8U12G3 32 页线稿实锤）：页面对主图毫无价值
        # （全是线稿/文字，AI 全否还把 40 席吃光挤掉中关村真机图）——不进主图池，
        # 全部转尺寸图强信号清单（结构线稿正是尺寸图要的东西）。
        if book.get("scanned"):
            _scan_u = [u for _n, u in (book.get("imgs") or [])]
            _old = [u for u in (info.get("_book_size_urls") or []) if u not in set(_scan_u)]
            info["_book_size_urls"] = _scan_u + _old
        elif (book.get("imgs") or []) and not (data or {}).get("imgs"):
            # 官网一张图都没有 → 说明书图全量顶上（机器形态/尺寸节点已排前）
            imgs.extend([(u, "说明书") for _n, u in book["imgs"]])
        elif book.get("size_imgs"):
            # 官网有图 → 只补尺寸线稿（官网详情页没有线稿，用户令「尺寸图也在说明书找」）
            _have = {u for _t, u in imgs}
            imgs.extend([(_u2, "说明书") for _n, _u2 in book["size_imgs"] if _u2 not in _have])
        if book.get("size_imgs"):
            # 尺寸线稿 URL 单独记账（强信号清单，_pick_prod AI 全否后按它兜底）。
            # 顺序以本次 book 为权威（结构线稿排首），历史缓存 url 追加在后——
            # 只去重追加会把新排首的线稿挤到尾部（[:4] 取不到，LES50H-AC5 实锤）
            _book_u = [u for _n, u in book["size_imgs"]]
            _old = [u for u in (info.get("_book_size_urls") or []) if u not in set(_book_u)]
            info["_book_size_urls"] = _book_u + _old
        if book.get("dim_table"):
            # 2026-11-25 EC8005-MV5U1 实锤：扫描版页里「本机线稿字母标注 + 全系参数表」
            # 混排，两道视觉提示词闸都拦不住把邻行数字安给本机（MP3 行 765/440/100/430
            # 被读成 A1/B1/C1/D1 且 vals 键直接写请求型号）。加权威对账：官网/缓存
            # props 已有「外形尺寸(宽*高*深)」带标签行时，数值表前 3 值必须与之有交集
            # （本机专属设计口径表至少共一个真值；全系杂值行一个都碰不上）——
            # 无交集 = 读串了，整条弃用，同页尺寸图一并弃。
            _auth3 = None
            for _k, _v in (info.get("props") or []):
                _ks, _vs2 = str(_k), str(_v)
                if "外形尺寸" in _ks and re.search(r"\d{2,4}[\*x×]\d{2,4}", _vs2):
                    _ns = [int(x) for x in re.findall(r"\d{2,4}", _vs2)]
                    if len(_ns) >= 3:
                        _auth3 = set(_ns[:3])
                    break
            if _auth3:
                _bad_nodes = set()

                def _dt_ok(tb):
                    _vs = list((tb.get("vals") or {}).values())
                    if not _vs:
                        return False
                    _row = [int(x) for x in (_vs[0] or [])[:3]
                            if str(x).strip().lstrip("0") or str(x) == "0"]
                    if not _row or not (_auth3 & set(_row)):
                        _bad_nodes.add(str(tb.get("node") or ""))
                        return False
                    return True

                _n0 = len(book["dim_table"])
                book["dim_table"] = [t for t in book["dim_table"] if _dt_ok(t)]
                if _bad_nodes and book.get("size_imgs"):
                    book["size_imgs"] = [x for x in book["size_imgs"]
                                         if not any(nd in x[0] for nd in _bad_nodes)]
                if log and _n0 != len(book["dim_table"]):
                    log("数值表权威对账：%d 条中 %d 条与本机外形尺寸对不上，弃（防全系表串值）"
                        % (_n0, _n0 - len(book["dim_table"])))
            # 尺寸数值表（线稿只标字母、毫米数在同页表格，LES50H-AC5 实锤）——
            # _pick_prod 合成「官方线稿+表格图注」用；按节点签名去重防缓存叠加
            _have_dt = {(t.get("node"), tuple(t.get("labels") or ())) for t in (info.get("_book_dim_table") or [])}
            info.setdefault("_book_dim_table", []).extend(
                t for t in book["dim_table"]
                if (t.get("node"), tuple(t.get("labels") or ())) not in _have_dt)
    # 欣盛图集（新链第三层）：docstring 写了四层但实现漏了欣盛——2026-11-24
    # BCD-243WGHC2E7SW 实锤：dms 官网抓的全是电子说明书页（开门标注图/安装线稿/
    # 禁忌图标），关门整机实拍一张没有，AI 拼版 8 格全是示意图首图只能选错；欣盛库
    # 明明有这台（album_urls 7 张 2000px，第 5/7 张就是干净关门整机照）。
    # 有欣盛子目录不重复抓（与官网同口径）；force=1 例外（2026-11-24 283 实锤：
    # 欣盛/ 目录旧候选图把 _src_has 短路，重抓时欣盛 2000px 关门照永远进不了
    # 候选——force 透传与官网层同口径）。
    if (not _src_has("欣盛")) or force:
        try:
            xs = fetch_xinsheng(model, log)
            if xs and xs.get("imgs"):
                imgs.extend([(u, "欣盛") for u in xs["imgs"] if u])
                if log:
                    log("欣盛图集 %d 张入候选（第三层）" % len(xs["imgs"]))
        except Exception as e:
            if log:
                log("欣盛图集抓取失败：%r" % (e,))
    if imgs:
        # 大图变体优先（_1200 > 其他 > _600）：透明底机图锁定不比面积，先到先得，
        # 600px 小图先到会顶掉 1200px 大图导致成图发糊（2026-10-22 XQS100 用户实锤）
        imgs = sorted(imgs, key=lambda it: 0 if "_1200" in it[0] else (2 if "_600" in it[0] else 1))
    if not info:
        info = {}
    if not (info.get("props") or []):
        props = []
        for src in (data,):
            for _g, kv in ((src or {}).get("groups") or []):
                for k, v in (kv or []):
                    if str(k) and str(v) and (str(k), str(v)) not in props:
                        props.append((str(k), str(v)))
        if props:
            info["props"] = props
    # 官网参数并集（2026-10-28 用户令）：pubwork 先到的 props 常缺「尺寸」键
    # （EB100Z35Pro2 官网明摆着 尺寸(宽*高*深)mm=550*1030*570 却没进 props 实锤）——
    # 官网命中的键追加到 props 尾部、不动已有顺序；_parse_dims 按键名找尺寸，补上即出真尺寸
    # 2026-11-24 用户令「把官网的数据跟说明书的数据合并给AI」：跨源键名归一（剥括号
    # 段再比）——官网「总容积(L)」vs 说明书「总容积」语义相同不重复收。
    def _normk(k):
        return re.sub(r"[（(].*?[)）]", "", str(k)).replace(" ", "").strip()

    if (data or {}).get("groups") and info.get("props") is not None:
        _have = {_normk(k) for k, _ in (info.get("props") or [])}
        for _g, kv in (data.get("groups") or []):
            for k, v in (kv or []):
                ks, vs = str(k).strip(), str(v).strip()
                if ks and vs and _normk(ks) not in _have:
                    info["props"].append((ks, vs))
                    _have.add(_normk(ks))
    # 说明书参数补缺（新链第二层；_book_fetch 内已有防串机 + 同系列放行闸，
    # LES50H/LES60H 一本双型号的容量行已被剥掉）：
    if book and book.get("rows"):
        _have = {_normk(k) for k, _v in (info.get("props") or [])}
        _add = [(str(k), str(v)) for k, v in book["rows"] if _normk(k) not in _have]
        if _add:
            info.setdefault("props", []).extend(_add)
            if log:
                log("说明书补缺参数 %d 条（合计 %d 条）" % (len(_add), len(info.get("props") or [])))
    # 说明书要点并入卖点池（2026-11-27 用户令「参数卖点全部合并成一份给AI」）：
    # _book_fetch 从说明文字节点抠出的功能要点，跟官网卖点并集喂 AI 写两份文案
    if book and (book.get("manual") or []):
        _sp0 = [str(x).strip() for x in (info.get("selling") or [])]
        _sp_have = {re.sub(r"\s+", "", x) for x in _sp0}
        _sp_add = []
        for _m in book["manual"]:
            _ms = str(_m).strip()
            if len(_ms) >= 4 and re.sub(r"\s+", "", _ms) not in _sp_have:
                _sp_add.append(_ms)
                _sp_have.add(re.sub(r"\s+", "", _ms))
        if _sp_add:
            info["selling"] = _sp0 + _sp_add[:8]
            if log:
                log("说明书要点并入卖点池 %d 条（合计 %d 条）" % (len(_sp_add[:8]), len(info.get("selling") or [])))
    # 品类以说明书为权威（2026-11-23 用户令「品类我说过文案所有都按说明书来」）：
    # 说明书规格页的「产品类型/类别」认出品类词就覆盖旧值——C8U12G3（卡萨帝双子
    # 滚筒洗衣机）被写成「储水式电热水器」实锤，就是没人拿说明书校正。
    try:
        import pei_core as _pcc2
        for _k2, _v2 in (info.get("props") or []):
            _ks2 = str(_k2)
            if not any(w in _ks2 for w in ("产品类型", "产品类别", "类别", "品类", "产品品类")):
                continue
            for _w in _pcc2.CAT_WORDS:
                if _w and _w in str(_v2):
                    if str(info.get("cat") or "").strip() != _w:
                        if log:
                            log("品类按说明书校正：%s → %s（%s=%s）"
                                % (info.get("cat") or "空", _w, _ks2, _v2))
                        info["cat"] = _w
                    break
            if str(info.get("cat") or "").strip() not in ("", "电器", "家电"):
                break
    except Exception:
        pass
    # 图片兜底两层（2026-11-23 用户令「图片加一个中关村的，参数只抓说明书网站的」）：
    # 参数只走 官网→说明书（欣盛读参/中关村补参全不抓——欣盛详情长图视觉读参一张 30 秒
    # 起步，是文案慢的大头，用户明令砍）；欣盛/中关村只补图。
    # 2026-11-23 补：扫描版 PDF 说明书整页渲染的全是线稿/文字页（C8U12G3 封面线稿
    # AI 全否实锤），不算「有真机图」——照样放行欣盛/中关村层补真机照片。
    _no_prod_img = not imgs or bool(book and book.get("scanned"))
    if _no_prod_img:
        try:
            _xs = fetch_xinsheng(model, log)
        except Exception:
            _xs = None
        if _xs and (_xs.get("imgs") or []):
            imgs.extend([(u, "欣盛") for u in _xs["imgs"]])
            if log:
                log("欣盛商城补图 %d 张" % len(_xs["imgs"]))
    if _no_prod_img and not _neg_get(_mdir_src, "zol_imgs"):
        try:
            _zi, _zp = _zol_data(model, (info.get("brand") or ""), log)
        except Exception:
            _zi = []
        if _zi:
            imgs.extend([(u, "中关村") for u in _zi if u])
            if log:
                log("中关村补图 %d 张" % len(_zi))
        else:
            _neg_set(_mdir_src, "zol_imgs")
            if log:
                log("中关村没有图（已记住，7 天内不再重复找）")
    _mdir = model_dir(model)
    # 说明书 pname/brand 视图（root=「型号说明书」→ 剥后缀当品名；brand 取 URL 品牌段）
    _bookview = None
    if book:
        _bn = re.sub(r"说明书\s*$", "", str(book.get("root") or "")).strip()
        if _bn and norm_model(_bn) == (norm_model(model) or ""):
            _bookview = {"pname": _bn, "brand": str(book.get("brand") or "")}
        # 2026-11-23 C8U12G3 实锤：说明书 brand 取 URL 品牌段=「海尔」先塞进 info，
        # 后面「从标题认卡萨帝」的兜底就没机会跑了 → 聚光 logo 画成 Haier 海尔。
        # 品牌词（卡萨帝/统帅/Leader）在标题/品名里认出来就最优先，说明书品牌段只兜底。
        _btw = str(info.get("title") or "") + " " + str(book.get("root") or "")
        _bwin = "卡萨帝" if "卡萨帝" in _btw else (
            "统帅" if ("统帅" in _btw or "Leader" in _btw) else "")
        if _bwin:
            info["brand"] = _bwin
        elif _bookview and not (info.get("brand") or "") and book.get("brand"):
            info["brand"] = book["brand"]
        if book.get("url") and not (info.get("url") or ""):
            info["url"] = book["url"]
    if not (info.get("title") or ""):
        for src in (data, _bookview):
            if src and src.get("pname"):
                info["title"] = str(src["pname"])
                break
    # 品类防串（2026-11-21 CWC8-B57GHU1 实锤）：标题只剩裸型号、cat 废词「电器」时，
    # 官网/说明书 pname（「卡萨帝洗碗机8套…」）是唯一靠谱品类来源——认出品类词就升级
    # cat/title，否则卖点模板掉进通用分支，洗碗机会被写成「冷藏冷冻分储」冰箱话术。
    try:
        import pei_core as _pc2
        _cn = (_pc2.cat_name(info) or "").strip()
        if not _cn or _cn in ("电器", "家电"):
            _pn = ""
            for _src in (data, _bookview):
                if (_src or {}).get("pname"):
                    _pn = str(_src["pname"])
                    break
            # 自家价格表兜底（2026-11-22 CWC16-B07BK 实锤：官网/说明书都搜不到的新机
            # 在自家表里 cat/品名 一定有——cat 列直接是中文品类、n 是完整商品名。
            # 这是永不失败的最后一层；2026-11-23 用户令后仍是自家数据不算第三方抓取）
            try:
                import payload as _pl
                _nm2 = norm_model(model) or ""
                for _r in (_pl.get_payload().get("rows") or []):
                    _mo = str(_r.get("mo") or _r.get("c") or "")
                    if _nm2 and norm_model(_mo) == _nm2:
                        _cat2 = str(_r.get("cat") or "").strip()
                        _n2 = str(_r.get("n") or "").strip()
                        if _cat2 and _cat2 not in ("", "电器", "家电"):
                            info["cat"] = _cat2
                        if _n2:
                            _pn = _n2
                            if not any(w in str(info.get("title") or "") for w in _pc2.CAT_WORDS):
                                info["title"] = _n2
                        if log and (_cat2 or _n2):
                            log("品类/品名从自家价格表认出：%s / %s" % (_cat2, _n2[:44]))
                        break
            except Exception:
                pass
            _w = next((w for w in _pc2.CAT_WORDS if w in _pn), "")
            if _w:
                info["cat"] = _w
                _tt = str(info.get("title") or "")
                if not any(w in _tt for w in _pc2.CAT_WORDS):
                    info["title"] = _pn   # 裸型号标题升级成带品类的真名
                if log:
                    log("品类从 pname 认出：%s（标题升级：%s）" % (_w, info["title"]))
    except Exception:
        pass
    if not (info.get("brand") or ""):
        t = (info.get("title") or "") + " " + model
        info["brand"] = "卡萨帝" if "卡萨帝" in t else ("统帅" if "统帅" in t or "Leader" in t else "海尔")
    info.setdefault("model", norm_model(model) or model)
    if info.get("url"):
        try:
            import pei_core as _pc
            _c = _pc.cat_from_url(info["url"])
            if _c:
                info["cat"] = _c  # 缓存里的 cat 可能是旧映射（HKC3000 净水机被标洗衣机实锤），按 URL 现算覆盖
        except Exception:
            pass
    # 2026-11-25 EC8005-MV5U1 实锤（出口全量对账）：数值表可能从缓存继承（book 短路
    # 不重新解析），合并点单次对账拦不住——落盘前对 _book_dim_table 全量过闸：
    # 官网/缓存 props 已有「外形尺寸(宽*高*深)」带标签行时，每条数值表前 3 值必须
    # 与权威三围有交集（本机专属设计口径表至少共一个真值；全系杂值行一个都碰不上），
    # 无交集 = 视觉把邻行数字安给了本机（MP3 行 765/440/100/430 实锤），整条弃。
    try:
        _auth3 = None
        for _k, _v in (info.get("props") or []):
            _ks, _vs = str(_k), str(_v)
            if "外形尺寸" in _ks and re.search(r"\d{2,4}[\*x×]\d{2,4}", _vs):
                _ns = [int(x) for x in re.findall(r"\d{2,4}", _vs)]
                if len(_ns) >= 3:
                    _auth3 = set(_ns[:3])
                break
        if _auth3 and info.get("_book_dim_table"):
            _n0 = len(info["_book_dim_table"])

            def _dt_keep(t):
                _vs = list((t.get("vals") or {}).values())
                if not _vs:
                    return False
                try:
                    _row = [int(x) for x in (_vs[0] or [])[:3] if str(x).strip()]
                except Exception:
                    return False
                return bool(_row) and bool(_auth3 & set(_row))

            info["_book_dim_table"] = [t for t in info["_book_dim_table"] if _dt_keep(t)]
            if log and _n0 != len(info["_book_dim_table"]):
                log("数值表出口对账：%d 条中 %d 条与本机外形尺寸 %s 无交集，弃（防全系表串值）"
                    % (_n0, _n0 - len(info["_book_dim_table"]),
                       "/".join(str(x) for x in sorted(_auth3))))
    except Exception:
        pass
    # 抓到参数就落盘（2026-10-29 LTD-575WDS9U1 实锤：凑到 23 条却只活在内存，
    # info.json 永远 0 条，下回生成又从头来）。
    # 2026-11-23 新链：pubwork 磁盘缓存已砍，只落 kitset 权威副本（info.json）。
    if not (info.get("props") or []):
        # 2026-11-27 用户令「没有参数和卖点的就把型号给AI让他去找参数跟卖点，
        # 返回来生成文案跟图片」：全链空手时 AI 联网搜该型号参数+卖点，并入后再落盘
        _ai_web_params(model, info, log)
    if (info.get("props") or []):
        try:
            _kc = dict(info)
            _kc["props"] = info["props"]
            _kc["dir"] = model_dir(model)
            os.makedirs(_kc["dir"], exist_ok=True)
            with io.open(os.path.join(_kc["dir"], "info.json"), "w", encoding="utf-8") as f:
                json.dump(_kc, f, ensure_ascii=False, indent=1)
            if log:
                log("参数落盘 kitset 权威副本：%d 条" % len(info["props"]))
        except Exception:
            pass
    return info, imgs


def _flood_bbox(im, thr=46):
    """边框同色判定 + 从边缘泛洪抠底，返回主体 bbox（把关用，2026-11-04）。
    背景不统一（促销横幅/场景图/拼图）返回 None。与 _cut_border_bg 同套判定。"""
    from PIL import ImageDraw
    im = im.convert("RGBA")
    w, h = im.size
    if w < 200 or h < 200:
        return None
    px = im.load()
    border = []
    for x in range(0, w, max(1, w // 60)):
        border.append(px[x, 0][:3]); border.append(px[x, h - 1][:3])
    for y in range(0, h, max(1, h // 60)):
        border.append(px[0, y][:3]); border.append(px[w - 1, y][:3])
    border.sort()
    med = border[len(border) // 2]
    uniform = sum(1 for c in border
                  if abs(c[0] - med[0]) + abs(c[1] - med[1]) + abs(c[2] - med[2]) < 70) / float(len(border))
    if uniform < 0.85:
        return None
    seeds = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    seeds += [(x, 0) for x in range(w // 6, w, max(1, w // 6))]
    seeds += [(x, h - 1) for x in range(w // 6, w, max(1, w // 6))]
    seeds += [(0, y) for y in range(h // 4, h, max(1, h // 4))]
    seeds += [(w - 1, y) for y in range(h // 4, h, max(1, h // 4))]
    for s in seeds:
        try:
            ImageDraw.floodfill(im, s, (0, 0, 0, 0), thresh=thr)
        except Exception:
            pass
    return im.split()[3].getbbox()


def _closeup_frac(im):
    """局部特写检测（2026-11-04 用户令「AI选图彻底乱套了」：XQG110-HBLEU5YE1 把
    洗涤剂抽屉特写当选 front，整机照全落榜）。特写图特征：主体贴满画布——
    左/右边距 <2% 或 顶边距 <2%。整机照居中、四边有背景留白，不会命中。
    返回 True=特写嫌疑。抠不出主体（背景不统一）返回 False 不拦——那种图
    另有把关。底边不算：真产品照机器落地贴底是正常特征。"""
    try:
        bb = _flood_bbox(im)
        if not bb:
            return False
        w, h = im.size
        l, t, r, b = bb
        return (l < w * 0.02 or r > w * 0.98 or t < h * 0.02)
    except Exception:
        return False


def _cut_border_bg(im, thr=46):
    """边框同色判定 + 从边缘泛洪抠底：白底/黑底/灰底纯色背景的产品图 -> 透明底抠图。
    背景不统一（促销横幅/场景图/拼图）返回 None——这类图直接淘汰不用。"""
    im = im.convert("RGBA")
    w, h = im.size
    if w < 200 or h < 200:
        return None
    bbox = _flood_bbox(im, thr)
    if not bbox:
        return None
    l, t, r, b = bbox
    frac = ((r - l) * (b - t)) / float(w * h)
    if frac < 0.08 or frac > 0.92:
        return None
    bw, bh = r - l, b - t
    if not (0.3 <= bh / float(bw) <= 5.0):
        return None
    # 底部落地比例：真产品照机器贴着底边（≥86%），悬浮创意图/泼墨图到不了
    return im.crop(bbox), b / float(h), frac


def _max_dark_run(im):
    """最长连续暗色横程（200×200 缩图，lum<150）：线稿笔画细（语料 ≤14，带实心滚筒圆的
    XQG110=50 封顶）；照片实心块横贯（EB65 控制面板=86 / 京东横幅色块=91）。阈 60。"""
    g = _flat_white(im).convert("L").resize((200, 200))
    px = g.load()
    best = 0
    for y in range(200):
        run = 0
        for x in range(200):
            if px[x, y] < 150:
                run += 1
                if run > best:
                    best = run
            else:
                run = 0
    return best


def _interior_ink(im):
    """墨迹 bbox 内部（四边收缩15%）的非白占比：线稿空心（XQG110 带表格 hatch=0.221 封顶），
    产品照肚子里全是隔板/抽屉/酒水实心内容（536=0.277/216=0.310/EB65=0.534/220JE=0.838）。
    0.25 阈值在 12 台实测语料上完美二分（2026-10-22）。"""
    im2 = im.convert("RGB").resize((200, 200))
    px = im2.load()
    xs, ys = [], []
    for y in range(200):
        for x in range(200):
            r, g, b = px[x, y]
            if r < 215 and g < 215 and b < 215:
                xs.append(x)
                ys.append(y)
    if not xs:
        return 1.0
    x0, x1, y0, y1 = min(xs) + 15, max(xs) - 15, min(ys) + 15, max(ys) - 15
    if x1 <= x0 or y1 <= y0:
        return 1.0
    tot = ink = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b = px[x, y]
            tot += 1
            if r < 225 and g < 225 and b < 225:
                ink += 1
    return ink / float(tot)


def _vision_key():
    """视觉 key（2026-11-27 用户令「AI 选主图 + 成片自检删」后，仅供仍存活的
    pubwork 详情图读参使用）：拿 copywriter 的 GLM key（env → 本机 glm_key.txt →
    内置兜底，三级必有一份），Mac 零配置也能用。"""
    try:
        import copywriter as _cw
        return (_cw._load_glm_key() or "").strip() or None
    except Exception:
        return None


def _ocr_dims3(fp, log=None):
    """本地 OCR 读尺寸图上的 宽/高/深（2026-11-24）：
    先认**带标签**的数字（宽 370 / 高 960 / 深 370），读不出退无标签位置分类
    （_ocr_dims3_pos，海尔系纯数字线稿实锤）。AI 读数不用：图注条是 a/b/c/d 字母，
    没有宽高深语义 AI 也只能瞎猜方位（CWC16 实锤宽 599 读成 616），还一等等三分钟。
    宁可 pill 不印数字——官方图上本来就印着 a=960mm 那行图注。"""
    t = _ocr_img_text(fp)
    if not t:
        # 2026-12-03 CS34B2U1 实锤：官方给的 sizeimg 是 360px 小缩略图，RapidOCR
        # 一个字都读不出——放大 3 倍再喂一次（LANCZOS，文字行「电品尺寸 760mm*450mm」
        # 放大后可读）。OCR 结果按路径缓存，放大图走独立临时路径不污染缓存。
        try:
            import tempfile as _tf
            from PIL import Image as _I
            _im = _I.open(fp)
            _im = _im.convert("RGB").resize(
                (_im.width * 3, _im.height * 3), _I.LANCZOS)
            _tmp = os.path.join(_tf.gettempdir(), "ml_ocr_upscale.jpg")
            _im.save(_tmp, quality=95)
            t = _ocr_img_text(_tmp) or ""
        except Exception:
            t = ""
    if not t:
        return None
    flat = re.sub(r"\s+", "", t)
    v = {}
    for k, pat in (("w", r"[宽W]\s*[：:=]?\s*(\d{2,4})"),
                   ("h", r"[高H]\s*[：:=]?\s*(\d{2,4})"),
                   ("d", r"[深D]\s*[：:=]?\s*(\d{2,4})")):
        m = re.search(pat, flat)
        if m:
            v[k] = int(m.group(1))
    if len(v) >= 2 and any(80 <= x <= 3000 for x in v.values()):
        if log:
            log("尺寸数字本地 OCR（带宽高深标签）：%s" % v)
        return (v.get("w") or 0, v.get("h") or 0, v.get("d") or 0)
    # 2026-12-03 CS34B2U1 实锤：灶具说明书尺寸图底部文字行「电品尺寸, 760mm*450mm」
    # ——没有宽/高/深标签，位置分类也认不了灶具双数字线稿。品尺寸文字行是官方语义
    # 权威：2 个数=宽×深（高缺位留 0），3 个数=宽×高×深。宁可缺位以实物为准，不瞎猜。
    for _m2 in re.finditer(
            r"品尺寸[^0-9]{0,6}(\d{3})\s*mm\s*[*×xX]\s*(\d{3})"
            r"(?:\s*mm\s*[*×xX]\s*(\d{3}))?", flat):
        _a, _b = int(_m2.group(1)), int(_m2.group(2))
        _c = int(_m2.group(3) or 0)
        _t3 = (_a, _b, _c) if _c else (_a, 0, _c)
        if any(80 <= x <= 3000 for x in _t3):
            if log:
                log("尺寸数字本地 OCR（品尺寸文字行）：%s" % (_t3,))
            return _t3
    return _ocr_dims3_pos(fp, log)


def _ocr_dims3_pos(fp, log=None):
    """无标签位置分类读 宽/高/深（2026-11-24 用户令「每个尺寸图都要加上长宽高」）：
    海尔系官方线稿只印 1850mm/905mm/617mm 纯数字，没有宽/高/深字样，
    标签模式读不出 → cfg.dims/size_pills 全空，img_4/聚光尺寸行全空
    （HRF-H57SSEDU1 实锤）。按 RapidOCR box 位置分类，工程图惯例：
    竖排数字（box 高>宽×1.3）=高；横排两个 x 小=宽（正视图）、x 大=深（侧视图）；
    没有竖排时最大值=高。三个全齐才返回，宁缺勿错。
    HRF-H57SSEDU1 实测：1850mm 竖排 cx133 / 905mm 横排 cx223 / 617mm 横排 cx366。"""
    items = _ocr_img_items(fp)
    if not items:
        return None
    nums = []   # (val, cx, cy, bw, bh)
    for box, txt in items:
        m = re.search(r"(\d{3,4})", str(txt))
        if not m:
            continue
        val = int(m.group(1))
        if not (300 <= val <= 3000):
            continue
        try:
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
        except Exception:
            continue
        nums.append((val, sum(xs) / 4.0, sum(ys) / 4.0,
                     max(xs) - min(xs), max(ys) - min(ys)))
    # 同值多框去重（同一数字印两处只算一次，保最靠上的框）
    seen = {}
    for v, cx, cy, bw, bh in nums:
        if v not in seen or cy < seen[v][1]:
            seen[v] = (cx, cy, bw, bh)
    vlist = [(v, c[0], c[1], c[2], c[3]) for v, c in seen.items()]
    if len(vlist) < 3:
        return None
    vert = [x for x in vlist if x[4] > x[3] * 1.3]
    if vert:
        h = max(vert, key=lambda x: x[0])[0]
        horiz = sorted([x for x in vlist if not (x[4] > x[3] * 1.3)],
                       key=lambda x: x[1])
    else:
        h = max(vlist, key=lambda x: x[0])[0]
        horiz = sorted([x for x in vlist if x[0] != h], key=lambda x: x[1])
    if len(horiz) < 2:
        return None
    w, d = horiz[0][0], horiz[-1][0]
    if not (w and h and d):
        return None
    if log:
        log("尺寸数字本地 OCR（无标签位置分类）：%s" % ((w, h, d),))
    return (w, h, d)


def _dims_from_book_table(tables, model):
    """说明书数值表（字母 a/b/c/d 列）→ (宽,高,深)。2026-11-24 用户令「都读出尺寸了
    为什么不加长宽高」：图注是官方字母（跟线稿 a1/b1/d1 一一对应），没有宽/高/深
    字样，_ocr_dims3 读不出 → img_3 尺寸行/img_4 pill 全空「以实物为准」。
    按工程图惯例映射：表首列=主视图横向（宽）、第二列=主视图纵向（高）、
    末列 ≥300 的=端面深（中间 <300 的小值是安装间距 c=100，不进宽高深）。
    LES60H-AC5 实锤 a=960 b=370 c=100 d=380 → 宽960 高370 深380。"""
    for _tb in tables or ():
        _vv = _tb.get("vals") or {}
        row = None
        _nm_p = norm_model(model) or model
        if _nm_p in _vv:
            row = _vv[_nm_p]
        else:
            _skl = re.sub(r"[0-9.\-]", "", _nm_p or "")
            for _mk, _rv in _vv.items():
                if _skl and _skl == re.sub(r"[0-9.\-]", "", norm_model(_mk) or _mk or ""):
                    row = _rv
                    break
        if not row or len(row) < 3:
            continue
        labels = [str(l) for l in (_tb.get("labels") or [])]
        # 2026-11-25 XQB120-BS5VE1 实锤：洗衣机线稿六列 W/W1/D/D1/H/H1 全匹配
        # [A-Za-z]{1,3}\d? → 被当 a/b/c/d 走「首列宽/次列高/末列≥300深」工程图惯例 →
        # 宽580 高620(W1) 深1357(H1) 全错（W1=含凸出宽、H1=开盖高，都不是机身三围）。
        # 字母带语义（W=宽 D=深 H=高）就按语义对号，只认纯字母——W1/D1/H1 预留口径
        # 不进卖货尺寸。washerh5 结构化表正是这个家族。
        _sem = {}
        for _l, _x in zip(labels, row):
            try:
                _iv = int(_x)
            except Exception:
                continue
            if re.fullmatch(r"W", _l, re.I):
                _sem["w"] = _iv
            elif re.fullmatch(r"D", _l, re.I):
                _sem["d"] = _iv
            elif re.fullmatch(r"H", _l, re.I):
                _sem["h"] = _iv
        if len(_sem) >= 2:
            return (_sem.get("w") or 0, _sem.get("h") or 0, _sem.get("d") or 0)
        _alpha = sum(1 for l in labels if re.fullmatch(r"[a-zA-Z]{1,3}\d?", l))
        if labels and _alpha >= max(1, len(labels) - 1):
            _tail = [int(v) for v in row[2:] if 300 <= int(v) <= 3000]
            _d = _tail[-1] if _tail else int(row[-1])
            return (int(row[0]), int(row[1]), _d)
        v = {}
        for l, x in zip(labels, row):
            if "宽" in l:
                v["w"] = int(x)
            elif "高" in l:
                v["h"] = int(x)
            elif "深" in l or "厚" in l:
                v["d"] = int(x)
        if len(v) >= 2:
            return (v.get("w") or 0, v.get("h") or 0, v.get("d") or 0)
    return None


def _looks_like_sizeimg(im):
    """尺寸线框图特征：底色黑白主导、线框像素占比小（<22%）、彩色占比极小（<6%）。
    官网尺寸图（细线+数字标注）都能命中；产品照片/促销横幅不会。"""
    im = _flat_white(im)
    im2 = im.resize((160, 160))
    total = 160 * 160
    ink = 0
    color = 0
    dark = 0
    light = 0
    for r, g, b in im2.getdata():
        mx, mn = max(r, g, b), min(r, g, b)
        lum = (r + g + b) // 3
        if mx - mn > 60:
            color += 1
        if 40 < lum < 220:
            ink += 1
        if lum <= 40:
            dark += 1
        if lum >= 220:
            light += 1
    bg = max(dark, light) / float(total)
    if bg < 0.55:
        return False
    # 大面积深色块 = 产品照（黑色机身/深色门体），尺寸线框图不会有大黑块
    if dark / float(total) > 0.15:
        return False
    if color / float(total) > 0.06:
        # 官网手绘风尺寸图常是大面积「单色」填充线框（BCD-620WICBU1 紫色实锤：彩色占 42%，
        # 32×32 缩图也不消失——不是细线是填充）。判别维度 = 色相集中度：
        # 彩色像素集中在单一 45° 扇区（≥85%）= 单色线框 → 放行；
        # 多彩色块（能效标红绿蓝箭头 / 海报照片）→ 否决。
        hues = []
        for r, g, b in im2.getdata():
            if max(r, g, b) - min(r, g, b) > 60:
                h, _, _ = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
                hues.append(int(h * 360 // 45))
        mono = False
        if hues:
            top, ntop = Counter(hues).most_common(1)[0]
            mono = ntop / float(len(hues)) >= 0.85
        if not mono:
            return False
        # 单色大面积线框放行时跳过 ink 门槛：紫色填充亮度居中会被误计 ink（src_3 ink=44%）
    else:
        if ink / float(total) >= 0.22:
            return False
    # ---- 公共关（单色豁免通道和普通通道都要过，2026-10-22 橙色横幅从豁免通道混入实锤）----
    # ①边缘密度：线框图线条多（>3.5%），平滑的产品照/背板照只有 1% 上下
    g2 = im.convert("L").resize((200, 200))
    gp = list(g2.getdata())
    edge = 0
    for y in range(200):
        base = y * 200
        for x in range(200):
            if x + 1 < 200 and abs(gp[base + x] - gp[base + x + 1]) > 14:
                edge += 1
            if y + 1 < 200 and abs(gp[base + x] - gp[base + x + 200]) > 14:
                edge += 1
    if edge / float(total * 2) < 0.035:
        return False
    # ②灰阶过渡：线稿近二值（纯黑线+纯白底，mid60-180≤0.03），白底产品照满是柔和灰阶（≥0.5）
    #   （CXW-258 油烟机官网线稿实锤：黑色锅体横条不是照片）
    g3 = im.convert("L").resize((200, 200))
    d3 = list(g3.getdata())
    mid = sum(1 for v in d3 if 60 <= v < 180) / float(len(d3))
    if mid > 0.10:
        return False
    # ③最长暗程：照片实心块（近二值线稿豁免——官方线稿的黑色实条不是照片，91 长程合法）
    if mid > 0.05 and _max_dark_run(im) > 60:
        return False
    # ④内部空心：线稿空心、照片实心（536=0.277/216=0.310/EB65=0.534/220JE=0.838）
    return _interior_ink(im) <= 0.25


def _sat_frac(im):
    """高饱和像素占比（能效标识/海报的彩色箭头、边框会拉高；产品图以中性色为主）。"""
    im2 = im.convert("RGB").resize((160, 160))
    n = 0
    tot = 160 * 160
    for r, g, b in im2.getdata():
        if max(r, g, b) - min(r, g, b) > 60:
            n += 1
    return n / float(tot)


def _bottom_strip_sat(im, frac=0.18):
    """底部 18% 高度条的高饱和占比——促销海报的价签横幅（红底白字大价格）固定贴在
    底部。2026-11-03 实测分离度：欣盛海报=0.855；电视 55A30/65A30（屏幕花卉壁纸
    拉高全图但底部是中色边框/支架）≤0.214；干净产品照=0.000。"""
    try:
        w, h = im.convert("RGB").size
        im2 = im.convert("RGB").crop((0, int(h * (1 - frac)), w, h)).resize((160, 40))
        n = 0
        for r, g, b in im2.getdata():
            if max(r, g, b) - min(r, g, b) > 60:
                n += 1
        return n / 6400.0
    except Exception:
        return 0.0


def _library_img(model, min_side=350):
    """软件图库优先（2026-10-21 用户实锤：官网抓链候选太差）：payload imgs = 卡片上显示的
    同款审过图；没有再看欣盛 ximg（缺图补的渲染图，yonyoucloud 直链无防盗链）。
    高饱和图（能效标识/海报）直接跳过——图库里有些型号存的就是标识图，不能要。
    min_side=0 时接受任意尺寸小图（最后兜底用）。"""
    import base64
    nm = norm_model(model) or model
    try:
        import payload as _pl
        p = _pl.get_payload()
        v = (p.get("imgs") or {}).get(nm)
        if isinstance(v, str) and v.startswith("data:image/"):
            im = Image.open(io.BytesIO(base64.b64decode(v.partition(",")[2])))
            im.load()
            if min(im.size) >= min_side and _sat_frac(im) < 0.08:
                return im.convert("RGB")
        for r in (p.get("rows") or []):
            if r.get("c") == nm and r.get("ximg"):
                try:
                    raw = fetch(r["ximg"], binary=True, timeout=20)
                    im = Image.open(io.BytesIO(raw))
                    im.load()
                    if min(im.size) >= min_side and _sat_frac(im) < 0.08:
                        return im.convert("RGB")
                except Exception:
                    pass
                break
    except Exception:
        pass
    return None


def _hunt_sizeimg_page(page_url, sizeimg, log, skip_urls=(), prod_path=None):
    """官网详情页定向找尺寸图（2026-10-21 用户规矩：有官方尺寸图就不用手绘）。
    URL/alt 带 尺寸/安装 字样的图优先，全部要过 _looks_like_sizeimg 线框检测才收。
    skip_urls：已选作产品主图的 URL 不参评（251WBIU1 白色门板照假阳性实锤）。"""
    try:
        html = fetch(page_url, extra_headers={
            "Referer": page_url.split("/")[0] + "//" + page_url.split("/")[2] + "/"}, timeout=20)
    except Exception:
        return False
    hints, generic = [], []
    # 规格参数区的官方规格图（class=js_specification_img 的 data-src）是官网尺寸图的固定位置，
    # 直接置顶——EB100Z35Pro2 实锤：它是 JPG，被下面「PNG 优先」排序压到 19 张之后，
    # generic 12 次预算永远轮不到，导致有官方尺寸图却走了手绘兜底（2026-10-28 用户实锤）。
    for sp in re.finditer(r'<img[^>]*js_specification_img[^>]*>', html, re.I):
        sm = (re.search(r'data-src="([^"]+?\.(?:png|jpe?g))"', sp.group(0), re.I)
              or re.search(r'src="([^"]+?\.(?:png|jpe?g))"', sp.group(0), re.I))
        if sm:
            u = sm.group(1)
            if u.startswith("//"):
                u = "https:" + u
            if u not in hints:
                hints.append(u)
    for m in re.finditer(r'(?:data-src|srcset|src)="([^"]+?\.(?:png|jpe?g))"', html, re.I):
        u = m.group(1)
        if u.startswith("//"):
            u = "https:" + u   # casarte 懒加载页全是协议相对地址（CWY15 实锤）
        # alt 可能挂在同一 media 元素附近（source 标签没有 alt），就近窗口找
        am = re.search(r'alt="([^"]*)"', html[max(0, m.start() - 300):m.end() + 200], re.I)
        text = u + " " + (am.group(1) if am else "")
        host = urllib.parse.urlparse(u).netloc.lower()
        if not (host.endswith("haier.com") or host.endswith("casarte.com") or host.endswith("leader.com.cn")):
            continue
        # 页面骨架 UI 图直接排除（logo/占位符/横幅背景/进度条/图标）
        if re.search(r"logo|placeholder|banner_bg|progress_bar|icon|share|qrcode", u, re.I):
            continue
        if re.search(r"尺寸|安装|wgtj|canshu|chicun", text, re.I):
            hints.append(u)
        else:
            generic.append(u)
    # 线稿尺寸图几乎都是 PNG、产品照都是 JPG → PNG 优先少下无用图
    generic.sort(key=lambda u: 0 if u.lower().endswith(".png") else 1)
    ai_budget = [1]   # 详情页「像素不像线框」的 AI 捞回预算（2026-11-10 4→1）
    tried = 0
    for u in dict.fromkeys(hints):
        if u in skip_urls:
            continue
        if _try_save_sizeimg(u, sizeimg, log, prod_path=prod_path, ai_budget=ai_budget):
            return True
    # 2026-11-10 用户令「尺寸图判定别一张张问完十多张」：generic 预算 12 张 → 5 张。
    # 实测（GLM-4V-Flash 兜底通道）：拼版/分批问它根本分不清——3 张一批时连
    # 「全是产品照」那批也全选，所以批量问的路走不通，只能保留单张问；
    # 省成本只能靠「少问几张」。generic 已按 PNG→JPG 排序，尺寸线稿几乎必然
    # 是 PNG，前 5 张覆盖；AI 兜底捞图预算同时 4 → 1。
    for u in dict.fromkeys(generic):
        if tried >= 5:
            break
        if u in skip_urls:
            continue
        tried += 1
        if _try_save_sizeimg(u, sizeimg, log, prod_path=prod_path, ai_budget=ai_budget):
            return True
    return False


def _haier_1200(u):
    """海尔系 CDN 缩略变体升级 _600 → _1200（2026-11-24 用户令「官网图不可能这么糊」）：
    官网详情页 HTML 详情图只引 _600 缩略（283 页 5 张详情图全是 _600），而 W020 资产的
    _1200 同图 CDN 全系存在（283 详情页 6/6 实测 600→1200 同图）——不升级 = 首图/机图/
    尺寸线稿永远 600px 发糊。只改 URL 不验活：调用方（_fetch_img/主循环）对 403/404
    自有「回落原 URL」兜底——规格图等单尺寸资产 _1200 会 403（283 规格 W020…58539.jpg
    官方只有 540×360 一档），回落即可绝不丢图。"""
    try:
        if "image." not in str(u):
            return u
        return re.sub(r'_600(\.(?:png|jpe?g))$', r'_1200\1', str(u), flags=re.I)
    except Exception:
        return u


def _fetch_img(u, timeout=20):
    """下载官网图并过最小尺寸闸，返回 PIL Image 或 None。
    2026-11-24：海尔系 _600 缩略先试 _1200 大变体（_haier_1200），失败回落原 URL。"""
    for _u in dict.fromkeys((_haier_1200(u), u)):
        try:
            raw = fetch(_u, extra_headers={
                "Referer": _u.split("/")[0] + "//" + _u.split("/")[2] + "/"},
                binary=True, timeout=timeout)
            if len(raw) < 3000:
                continue
            im = Image.open(io.BytesIO(raw))
            if min(im.size) < 250:
                continue
            im.load()
            return im
        except Exception:
            continue
    return None


def _accept_sizeimg(im, sizeimg, prod_path=None, log=None, url=""):
    """收下这张尺寸图：与产品主图同图则丢（那是产品照），否则垫白存盘。
    2026-11-11 用户令「这个都能当尺寸图的」：存盘后还得 AI 读得出毫米数字
    （_nums_gate），读不出就删盘退 False——场景照会骗过 GLM 的「是/否」。
    2026-11-25 XQB120-BS5VE1 实锤：官网「安装空间示意图」（洗衣机线框+「上面预留
    ≥20mm/后面≥70mm」）有线框、OCR 还读得出 20/70/50/15，把真三围线稿挤掉当了
    sizeimg——全文含「预留」= 安装空间示意图，一票否决（真尺寸线稿绝不印「预留」）。"""
    try:
        if prod_path and os.path.isfile(prod_path) and _same_img(im, Image.open(prod_path)):
            return False
        _flat_white(im).save(sizeimg, quality=92)
        try:
            _ft = _ocr_img_text(sizeimg)
        except Exception:
            _ft = ""
        if "预留" in (_ft or ""):
            try:
                os.remove(sizeimg)
            except Exception:
                pass
            if log:
                log("详情页候选 %s 是安装预留示意图（OCR 见「预留」），弃用"
                    % (str(url).split("/")[-1] or "本地图"))
            return False
        if not _nums_gate(sizeimg, log, "详情页候选 %s" % (str(url).split("/")[-1] or "本地图")):
            return False
        if log:
            log("官网详情页命中官方尺寸图：%s" % (url.split("/")[-1] or "本地图"))
        return True
    except Exception:
        return False


def _try_save_sizeimg(u, sizeimg, log, prod_path=None, ai_budget=None):
    im = _fetch_img(u)
    if im is None:
        return False
    # 2026-11-24 用户令「就算是问 AI 也是拼一张图问，别一张一张问」：像素像线框图时
    # 先本地 OCR 读毫米数字（0 次 AI，_accept_sizeimg 内含），读到直接收；读不出才
    # 问一次 AI 兜底（手绘风线稿数字太小的漏网情况）。
    ok = _looks_like_sizeimg(im)
    if ok:
        # 像素已经是线框图 → 直接走「落盘 + 读毫米数字」（_accept_sizeimg 内含
        # OCR 硬门，读不出数字就删盘兜住 HP-35 保修表冒充的教训）。
        # 2026-11-27 用户令「视觉链全部删除」：AI 终审已撤，只信像素启发式 + OCR。
        return _accept_sizeimg(im, sizeimg, prod_path, log, u)
    return False


def _neg_get(mdir, key, ttl_days=7):
    """负缓存（2026-10-29 用户令「跑完没有就提示没有，别反复跑」）：试过没有的
    来源记下来，TTL 天内直接跳过。以后来源可能上新，过期自动重试。"""
    try:
        import time as _t
        p = os.path.join(mdir, "_neg.json")
        d = json.load(open(p, encoding="utf-8"))
        ts = d.get(key)
        if not ts:
            return False
        return (_t.time() - float(ts)) < ttl_days * 86400
    except Exception:
        return False


def _neg_set(mdir, key):
    try:
        import time as _t
        p = os.path.join(mdir, "_neg.json")
        d = {}
        if os.path.isfile(p):
            d = json.load(open(p, encoding="utf-8"))
        d[key] = _t.time()
        json.dump(d, open(p, "w", encoding="utf-8"))
    except Exception:
        pass


def _zol_hunt_sizeimg(model, want_dims, sizeimg, log, prod_path=None):
    """中关村图集找现成尺寸图（2026-10-29 用户令「中关村有图怎么还自己画」）。
    详情页图集第一页的 var picList 里存着全部图片清单（hash/classId3/源尺寸/名称），
    CDN 支持 _宽x高 任意变体（实测），按源尺寸直拉原图。
    防张冠李戴锁（用户截图实锤：H28E 的图集里混着 H20D1 的参数长图）：
    候选过线框/AI 认定后，AI 读图上印的宽/高/深，必须跟本机真实参数全对上（±2mm）
    才收；读不出数字/对不上/本机没有真实尺寸可对 → 一律不要，宁可手绘（数字保真）。
    详情页长截图（高/宽>1.4）裁上半段（产品尺寸区）再验，顺带读数更清晰。"""
    if not want_dims:
        return False
    import time as _t
    try:
        # ① 定位 ZOL 详情页（直搜 → 必应中转，与 _zol_data 同路数）
        pages = []
        try:
            html = _http_text("https://detail.zol.com.cn/index.php?c=SearchList&keyword=" +
                              urllib.parse.quote(model))
            pages = re.findall(r'href="(https://detail\.zol\.com\.cn/[^"]+?/[^"]+?\.shtml)"', html or "")
        except Exception:
            pages = []
        if not pages:
            for bu in ("https://www.bing.com/search?" + urllib.parse.urlencode(
                            {"q": "site:detail.zol.com.cn " + model, "format": "rss"}),
                       "https://cn.bing.com/search?" + urllib.parse.urlencode(
                            {"q": "site:detail.zol.com.cn " + model, "format": "rss"})):
                try:
                    pages = re.findall(r"<link>(https://detail\.zol\.com\.cn/[^<]+?\.shtml)</link>",
                                       _http_text(bu) or "")
                except Exception:
                    pages = []
                if pages:
                    break
                _t.sleep(1)
        pages = [p for p in dict.fromkeys(pages) if "/param." not in p and "picture_index" not in p][:1]
        gal = None
        for page in pages:
            try:
                h2 = _http_text(page, "https://www.bing.com/")
                m = re.search(r'href="(/picture_index_\d+/index[^"]+?\.shtml)"', h2 or "")
                if m:
                    gal = "https://detail.zol.com.cn" + m.group(1)
                    break
            except Exception:
                continue
        if not gal:
            if log:
                log("中关村图集没入口，尺寸图走手绘")
            return False
        # ② 图集第一页 → picList 全清单
        gh = _http_text(gal, page if pages else "https://detail.zol.com.cn/")
        # 结尾锚点别绑死「后面必须跟 sourcesPicSrcUrl」——不同版式中间隔的东西不一样
        ml = re.search(r"var\s+picList\s*=\s*(\[.*?\])\s*;", gh or "", re.S)
        if not ml:
            if log:
                log("中关村图集清单没解析到，尺寸图走手绘")
            return False
        try:
            lst = json.loads(ml.group(1))
        except Exception:
            if log:
                log("中关村图集清单坏 JSON，尺寸图走手绘")
            return False
        # ③ 候选排序：名字带 尺寸/安装 的置顶 → 详情页长截图（源图高/宽>1.4，尺寸区在上半）
        # 按位置从后往前（实锤这类长图都排在图集尾部）
        def _cand_key(it):
            si = (it.get("sizeInfo") or {}).get("source") or ["0", "0"]
            try:
                w0, h0 = int(si[0]), int(si[1])
            except Exception:
                w0, h0 = 0, 0
            tall = 1 if (w0 and h0 / max(1, w0) > 1.4) else 0
            named = 0 if ("尺寸" in str(it.get("name", "")) or "安装" in str(it.get("name", ""))) else 1
            return (named, -tall, -int(it.get("picPos") or 0))
        cands = [it for it in lst
                 if it.get("hash") and (it.get("sizeInfo") or {}).get("source")]
        cands.sort(key=_cand_key)
        ai_budget = [3]
        tried = 0
        for it in cands:
            if tried >= 4:
                break
            si = (it.get("sizeInfo") or {}).get("source") or ["0", "0"]
            try:
                w0, h0 = int(si[0]), int(si[1])
            except Exception:
                continue
            if min(w0, h0) < 300:
                continue
            pid = str(it.get("picId") or "")
            if len(pid) < 6:
                continue
            raw_url = "https://2d.zol-img.com.cn/product/%s_%dx%d/%s/%s.%s" % (
                pid[:3], w0, h0, pid[-3:], it.get("hash"), it.get("extName") or "jpg")
            tried += 1
            try:
                raw = fetch(raw_url, extra_headers={"Referer": "https://detail.zol.com.cn/"},
                            binary=True, timeout=25)
            except Exception:
                continue
            if not raw or len(raw) < 3000:
                continue
            try:
                im = Image.open(io.BytesIO(raw))
                im.load()
            except Exception:
                continue
            if min(im.size) < 250:
                continue
            tall = im.height / max(1, im.width) > 1.4
            if tall:
                # 详情页长截图：产品尺寸区约在 9%~45%（再往下就是产品参数标题），
                # 裁 7%~50%，两头都不蹭邻节的图和标题
                im = im.crop((0, int(im.height * 0.07), im.width, int(im.height * 0.50)))
                if min(im.size) < 250:
                    continue
            if prod_path and os.path.isfile(prod_path):
                try:
                    if _same_img(im, Image.open(prod_path)):
                        continue
                except Exception:
                    pass
            # 2026-11-04 HP-37 同款收紧：像素过也必须 AI 明确点头，None/False 一律不收
            # 2026-11-27 视觉链下马：像素启发式过闸 + 本地 OCR 读数与参数对上才算
            if not _looks_like_sizeimg(im):
                continue
            _flat_white(im).save(sizeimg, quality=92)
            nums = _ocr_dims3(sizeimg, log)
            if nums and all(abs(a - b) <= 2 for a, b in zip(nums, tuple(want_dims))):
                if log:
                    log("中关村图集命中尺寸图（图%s=参数%s）：%s" % (
                        list(nums), list(tuple(want_dims)), it.get("name") or it.get("hash")))
                return True
            try:
                os.remove(sizeimg)
            except OSError:
                pass
            if log:
                log("中关村候选对不上号（图%s vs 参数%s），弃 %s" % (
                    list(nums) if nums else "读不出", list(tuple(want_dims)),
                    it.get("name") or it.get("hash")))
        if log:
            log("中关村图集没有能对上号的尺寸图，走手绘")
        return False
    except Exception as e:
        try:
            if log:
                log("中关村图集找尺寸图失败（%r），走手绘" % e)
        except Exception:
            pass
        return False


def _rescue_prod(im, log):
    """本地超分救图（demo 人工 AI 流程的离线版）：短边不足 1080px 的机图
    LANCZOS 拉到 1080 + 温和锐化（2026-10-26 调参：原 radius=2/percent=80 在
    白底浅色机图上出光晕伪影——ES60H-Q3 桶身灰圈实锤——改 1.2/45 轻手笔）。
    1080 正好贴合蓝底卡画布，贴图不再二次放大。带 alpha 照常处理。"""
    w, h = im.size
    short = min(w, h)
    if short >= 1080:
        return im
    sc = 1080.0 / short
    im2 = im.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.LANCZOS)
    try:
        im2 = im2.filter(ImageFilter.UnsharpMask(radius=1.2, percent=45, threshold=3))
    except Exception:
        pass
    if log:
        log("机图只有 %dpx，已本地超分到 %dpx + 轻锐化" % (short, 1080))
    return im2


def _same_img(a, b, thr=0.6):
    """同图判定：墨迹二值化后 64×64 比对 IoU。
    必须先二值化再缩——细线尺寸图在灰度缩图里会消失，跟白底照片看起来一样（251WBIU1 实锤）。
    2026-11-22 CWC16-B07BK 大坑：透明底 PNG 直接 convert('L') 透明区全变纯黑=整图墨迹，
    跟黑底线稿（墨迹也满图）IoU 直接 1.0——官方尺寸图被「与机图同图」误杀。
    两张图先垫白再比，透明区算白纸不算墨。"""
    try:
        def ink(im):
            im = _flat_white(im)
            g = im.convert("L").resize((64, 64))
            return [1 if v < 215 else 0 for v in g.getdata()]
        ia, ib = ink(a), ink(b)
        union = sum(1 for x, y in zip(ia, ib) if x or y)
        if union < 40:
            return False   # 两张都近乎纯白，谈不上同图
        inter = sum(1 for x, y in zip(ia, ib) if x and y)
        return inter / float(union) >= thr
    except Exception:
        return False


def _norm_dark_lineart(fp, log=None):
    """深底/透明底白线 CAD 线稿归一化成白底黑线（2026-11-24 BCD-283WLHC357SW 实锤）：
    海尔 H5 电子说明书大量线稿是 CAD 导出的**白线图**——RGBA 几乎全透明（alpha 均值
    7、RGB 全白，看图软件垫深底才显形）或 RGB 深底白线+青标注。convert('L') 全白、
    _flat_white 垫白也全白；RapidOCR 靠内部合成读得出数字 → 渲染端却拿不到墨迹，
    1689×1350 高清线稿被漏、退官网 540×360 小图（聚光尺寸图糊根源）。
    三态处理：①RGBA 大面积透明（alpha 均值<30）→ alpha 通道反相当墨迹（白线/青
    标注都是内容，颜色归一成黑，AA 边保留）；②RGB 深底（亮度均值<110）→ 整图
    反相 + ≥200 归纯白（反相背景 220~235，不归一会在保真换色 alpha 里留下 5 成
    红晕罩满卡片）；③浅底图原路径返回。落 <原名>_norm.png；OCR 毫米数闸仍是
    唯一收编关：归一化后读不出毫米数照样拒，黑机身照片反相也进不来。"""
    try:
        im = Image.open(fp)
        out = re.sub(r"\.(jpg|jpeg|png|webp)$", "_norm.png", fp, flags=re.I)
        if out == fp:
            out = fp + "_norm.png"
        has_a = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        if has_a:
            a = im.convert("RGBA").getchannel("A")
            apx = list(a.resize((64, 64)).getdata())
            if sum(apx) / float(len(apx)) < 30:
                # 全透明白线稿：alpha 即墨迹（255 线 / 0 底），反相 → 白底黑线
                Image.eval(a, lambda v: 255 - v).convert("RGB").save(out)
                if log:
                    log("透明底白线稿归一化：%s → %s（alpha 反相当墨迹）"
                        % (os.path.basename(fp), os.path.basename(out)))
                return out
        rgb = im.convert("RGB")
        px = list(rgb.convert("L").resize((64, 64)).getdata())
        if sum(px) / float(len(px)) >= 110:
            return fp
        inv = Image.eval(rgb, lambda v: 255 - v).point(lambda v: 255 if v >= 200 else v)
        inv.save(out)
        if log:
            log("深底线稿反相归一化：%s → %s" % (os.path.basename(fp), os.path.basename(out)))
        return out
    except Exception:
        return fp


# RapidOCR 惰性引擎缓存（items=box 级结果 / txt=拼文本，均按（路径+mtime）缓存；
# tried=探过没装、eng=引擎实例或 None）——_ocr_img_items/_ocr_img_text 共用一份推理。
_OCRA = {"items": {}, "txt": {}, "tried": False, "eng": None}


def _ocr_img_items(fp):
    """RapidOCR 原始 items（[box四点, text]），按（路径 + mtime）缓存。
    _ocr_img_text（拼文本）和 _ocr_dims3_pos（box 位置分类）共用同一份推理，
    同一张图只跑一次 OCR。没装/失败返回 []。"""
    try:
        _k = (fp, os.path.getmtime(fp))
    except Exception:
        return []
    if _k in _OCRA["items"]:
        return _OCRA["items"][_k]
    items = []
    if not _OCRA["tried"]:
        _OCRA["tried"] = True
        try:
            from rapidocr_onnxruntime import RapidOCR
            _OCRA["eng"] = RapidOCR()
        except Exception:
            _OCRA["eng"] = None
    if _OCRA["eng"] is not None:
        try:
            _res, _ = _OCRA["eng"](fp)
            items = [(x[0], str(x[1])) for x in (_res or [])]
        except Exception:
            items = []
    _OCRA["items"][_k] = items
    return items


def _ocr_img_text(fp):
    """本地 OCR 单图取文本（RapidOCR，纯本地、不烧 AI 配额）。没装/失败返回 ""。
    结果按（路径 + mtime）缓存，同一张图重跑不重复推理（推理在 _ocr_img_items）。"""
    try:
        _k = (fp, os.path.getmtime(fp))
    except Exception:
        return ""
    if _k in _OCRA["txt"]:
        return _OCRA["txt"][_k]
    items = _ocr_img_items(fp)
    t = " ".join(x[1] for x in items)
    _OCRA["txt"][_k] = t
    return t


def _ocr_size_nums(fp, log=None):
    """本地 OCR 读尺寸图上的毫米数（2026-11-24 用户令「我不是写了个代码去识别尺寸图嘛」）：
    OCR 认图代码之前只接在扫描版 PDF 挑页那条路上，H5 电子说明书的每张线稿还在逐个问
    视觉 AI，十几张排队 = 半小时（LES60H-AC5 实锤）——本地 3.6s/张就能读出来。

    判定：带「产品尺寸/外形尺寸/整机尺寸/安装尺寸」字样 **或** 出现 ≥2 个两位数以上的
    mm/毫米数字（宽高深/间距都算）。返回读到的数字列表，读不出返回 []。"""
    t = _ocr_img_text(fp)
    if not t:
        return []
    flat = re.sub(r"\s+", "", t)
    mm = [int(x) for x in re.findall(r"(\d{2,4})(?:mm|毫米|MM|Mm)", flat)]
    if not mm:
        # 有些线稿 mm 在数字前面或单独一行：只认有尺寸语义标签的 3~4 位数。
        # 2026-11-24 大坑：裸数字匹配必须用**未去空格**原文 t——flat 粘连后
        # "535 602 1560"→"5356021560"，(?<!\d)(\d{3,4})(?!\d) 全串无匹配
        # （BCD-243WGHC2E7SW 实锤：OCR 明明读到 3 条数字却被判死，尺寸图退化手绘）。
        if any(k in flat for k in ("产品尺寸", "外形尺寸", "整机尺寸", "安装尺寸", "尺寸示意")):
            mm = [int(x) for x in re.findall(r"(?<!\d)(\d{3,4})(?!\d)", t)
                  if 50 <= int(x) <= 2500]
        else:
            # 2026-11-24 BCD-243WGHC2E7SW 实锤：peiwork 缓存的真尺寸线稿（535/602/1560）
            # 数字裸印不带 mm、图上也没有「产品尺寸」标题——旧口径双不沾判死，直采
            # 失败尺寸图退化手绘。补口径：≥3 个 50~2500 的独立数字也认（随机说明书页
            # 凑不齐 3 个都落在合理尺寸区间的数字；页码/条码数字个位数多）。
            mm = [int(x) for x in re.findall(r"(?<!\d)(\d{3,4})(?!\d)", t)
                  if 50 <= int(x) <= 2500]
            if len(mm) < 3:
                mm = []
    if len(mm) >= 2:
        return mm
    return []


def _dims_pair_text(model, info):
    """数值表 → 图注字母对号串「W=580mm  W1=620mm  …」——全部字母组一组不缺
    （2026-11-25 用户令「人家这么尺寸你就写了3个」）。聚光描摹管线用它以卡片
    字体在稿下重印图注（合成图注描摹必糊）；无数值表返回 ''。
    匹配口径同 _dims_from_book_table：先全码、再同系列骨架放行。"""
    _nm_p = norm_model(model) or model

    def _skl(s):
        return re.sub(r"[0-9.\-]", "", norm_model(s) or s or "")

    # 权威三围（2026-11-25 EC8005-MV5U1 实锤）：官网/登记 props 的「外形尺寸(宽*高*深)」
    # 行是唯一可信锚点——数值表行/线稿字母对位全拿它对账，对不上的一律不印。
    _auth3, _seq = None, "WHD"
    for _k, _v in (info or {}).get("props") or []:
        _ks, _vs = str(_k), str(_v)
        if "外形尺寸" in _ks and re.search(r"\d{2,4}[\*x×]\d{2,4}", _vs):
            _ns = [int(x) for x in re.findall(r"\d{2,4}", _vs)]
            if len(_ns) >= 3:
                _auth3 = _ns[:3]
                _mo = re.search(r"[（(]([^）)]*)[）)]", _ks)
                if _mo:
                    _seq = "".join({"宽": "W", "深": "D", "高": "H"}.get(c, "")
                                   for c in _mo.group(1) if c in "宽深高") or "WHD"
            break

    for _tb in (info or {}).get("_book_dim_table") or ():
        _vv = _tb.get("vals") or {}
        _row = _vv.get(_nm_p)
        if not _row:
            for _mk in _vv:
                if _skl(_mk) and _skl(_mk) == _skl(model):
                    _row = _vv[_mk]
                    break
        if not _row and len(_vv) == 1:
            # 单条目表=专门给本机抓的（washerh5 结构化尺寸表一表一机）——手抖型号
            # 骨架对不上（BS5VE1↔B53VE1 的 S 差异）也放行，图注不能因手抖丢失
            _row = next(iter(_vv.values()))
        _labels = _tb.get("labels") or []
        if _row and _labels:
            # 权威对账（出口闸只管落盘，这里管任务内存继承的脏表）：前 3 值与权威
            # 三围无交集 = 视觉把邻行数字安给了本机（MP3 行 765/440/100/430 实锤），
            # 跳过这张表走字母对位兜底
            if _auth3:
                try:
                    _head = [int(x) for x in (_row or [])[:3] if str(x).strip()]
                except Exception:
                    _head = []
                if not _head or not (set(_auth3) & set(_head)):
                    continue
            return "   ".join("%s=%smm" % (str(_l).strip(), str(_v))
                              for _l, _v in zip(_labels, _row))
    # 2026-11-25 用户令「图只有 a1b1d1 的就是显示这几个的多少就好了，这种尺寸你都
    # 找不到吗，在说明书里面」：全系杂值表被权威对账拦掉后，线稿字母（a1/b1/d1）
    # 没了数字来源——用权威外形尺寸按字母语义对位：a*=宽、b*=高、d*=深（家电
    # 说明书工程惯例：正视图 a×b、侧视 d=直径/深；c*=剖视内部参数不印）。
    # 字母集从线稿 OCR 读（读不到退 a1/b1/d1）。
    try:
        if _auth3:
            _sem = dict(zip(_seq, _auth3))          # {'W':835,'H':475,'D':465}
            _mp = {"A": "W", "B": "H", "D": "D"}
            _letters = []                           # [(字母, cx, min_y)]
            _si2 = os.path.join(model_dir((model or "").strip()), "sizeimg.jpg")
            if os.path.isfile(_si2):
                for _b, _t in (_ocr_img_items(_si2) or []):
                    # OCR 对小字母识别糙（11-25 EC8005 实锤：a1→'aαl'、d1→'dl'）——
                    # 首字母∈{a,b,d} 后跟 1/l/α/杂讯都收，显示归一成 a1/b1/d1
                    _m2 = re.match(r"^([abd])[1ilαΑ]*$", str(_t).strip(), re.I)
                    if _m2:
                        _xs = [float(p[0]) for p in _b]
                        _ys = [float(p[1]) for p in _b]
                        _letters.append((_m2.group(1) + "1",
                                         (min(_xs) + max(_xs)) / 2, min(_ys)))
            if _letters:
                # 阅读序：正视图组在左、侧视图组在右——cx 排序后相邻差 >300 切新视图组，
                # 组内按 y（a1 顶→b1 侧）；单视图机型自然同组按 y
                _letters.sort(key=lambda x: x[1])
                _groups, _prev = [], None
                for _u, _cx, _y in _letters:
                    if _prev is not None and _cx - _prev > 300:
                        _groups.append([])
                    elif not _groups:
                        _groups.append([])
                    _groups[-1].append((_u, _y))
                    _prev = _cx
                _ordered = []
                for _g in _groups:
                    _g.sort(key=lambda x: x[1])
                    _ordered.extend(_g)
                _letters = [(u, 0, 0) for u, _y in _ordered]
            else:
                _letters = [("a1", 0, 0), ("b1", 0, 1), ("d1", 0, 2)]
            _out = ["%s=%dmm" % (_u, int(_sem[_mp[_u[0].upper()]]))
                    for _u, _y, _x in _letters if _sem.get(_mp.get(_u[0].upper(), ""))]
            if _out:
                return "   ".join(_out)
    except Exception:
        pass
    return ""


def _nums_gate(sizeimg, log, tag, allow_ai=True):
    """2026-11-11 用户令「这个都能当尺寸图的」：官方尺寸图必须**读得出毫米数字**。
    JSQ31-16FET7FRTPGU1 实锤：产品场景照（浅蓝水纹底）被当线框图贴进 img4。
    2026-11-24 改：本地 OCR 读，读到就通过（3.6s，0 次 AI）。
    2026-11-27 用户令「视觉链全部删除」：AI 复核支已撤——OCR 读不出数字 = 不是
    尺寸图，删掉刚落的盘、返回 False（allow_ai 参数保留兼容旧调用，不再生效）。"""
    _mm = _ocr_size_nums(sizeimg)
    if _mm:
        if log:
            log("%s 复核通过（本地 OCR 读到尺寸数字 %s）"
                % (tag, "/".join(str(x) for x in _mm[:4])))
        return True
    try:
        os.remove(sizeimg)
    except Exception:
        pass
    if log:
        log("%s 本地 OCR 读不出尺寸数字，弃用（视觉链已下马，无 AI 兜底）" % tag)
    return False


_CAND_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def _cand_newer(mdir, picked, slack=5.0):
    """候选图里有没有比 product.png 更新的图（2026-11-14 用户令「首图不能吃陈图」）。

    原逻辑：只要 product.png + sizeimg.jpg 都在就直接返回，官网后来抓到新图也永远
    不重选——ES50H-CK3(1) 首图用了 4 天前的黑底老图实锤（AI 选图/把关根本没跑）。
    现在候选目录里出现比主图新的图（> slack 秒，避开同一次抓取的时间抖动）就重选。
    """
    try:
        pt = os.path.getmtime(picked)
    except Exception:
        return False
    for sub in ("官网", "欣盛", "中关村", "其他"):
        d = os.path.join(mdir, sub)
        if not os.path.isdir(d):
            continue
        try:
            fns = os.listdir(d)
        except Exception:
            continue
        for fn in fns:
            if not fn.lower().endswith(_CAND_EXT):
                continue
            try:
                if os.path.getmtime(os.path.join(d, fn)) > pt + slack:
                    return True
            except Exception:
                continue
    return False


def _manual_overrides(mdir, log):
    """用户手工放进 官网/（或型号根目录）的图，优先级最高（2026-11-17 用户令
    「我都上传了两张图了你怎么就是不用」——AI 选图/启发式把官网营销海报选成
    product.png，用户手工纠正的图反而晾着）：
    · 官网/主图.*  → 直接当机图（product.png），AI 选图、启发式统统不再跑；
    · 官网/尺寸图.* / 官网/zol_数字.* → 当尺寸图（过 _clean_sizeimg 清洗 → sizeimg.jpg）。
    每次套图生成/重新生成都先过这道（幂等，同图重写成本一次 resize，可忽略）；
    用户删掉手工图就回到自动选图，不需要开关。"""
    od = os.path.join(mdir, "官网")
    dirs = [d for d in (mdir, od) if os.path.isdir(d)]
    _exts = (".jpg", ".jpeg", ".png", ".webp")

    def _find(pred):
        for d in dirs:
            for f in sorted(os.listdir(d)):
                stem, ext = os.path.splitext(f)
                if ext.lower() not in _exts or f.startswith("."):
                    continue
                if pred(stem):
                    return os.path.join(d, f)
        return None

    # ① 机图：主图.* 优先
    ok_prod = False
    front = _find(lambda s: s == "主图" or s.startswith("主图_"))
    if front:
        picked = os.path.join(mdir, "product.png")
        try:
            _rescue_prod(Image.open(front), log).save(picked)
            ok_prod = True
            if log:
                log("机图：用户手工放的 %s 优先（→ product.png，跳过 AI 选图）" % os.path.basename(front))
        except Exception:
            pass
    # ② 尺寸图：尺寸图*/尺寸*/zol_数字 优先；尺寸图2（2026-11-27 用户令「像 KF70/200
    #    有两台机器，要选两个尺寸图合并起来放」）与尺寸图同时存在 → 纵向拼接成一张再清洗
    size = _find(lambda s: (s.startswith(("尺寸图", "尺寸")) and
                            not s.startswith(("尺寸图2", "尺寸2"))) or
                           re.fullmatch(r"zol_\d+", s) is not None)
    size2 = _find(lambda s: s.startswith(("尺寸图2", "尺寸2")))
    if size2 and not size:
        size, size2 = size2, None       # 只选了第二张 → 直接当尺寸图用
    if size:
        si = os.path.join(mdir, "sizeimg.jpg")
        _src = size
        if size2:
            try:
                _m1 = Image.open(size).convert("RGB")
                _m2 = Image.open(size2).convert("RGB")
                _w = max(_m1.width, _m2.width)
                _gap = 28
                _cv = Image.new("RGB", (_w, _m1.height + _gap + _m2.height), "white")
                _cv.paste(_m1, ((_w - _m1.width) // 2, 0))
                _cv.paste(_m2, ((_w - _m2.width) // 2, _m1.height + _gap))
                _src = os.path.join(mdir, "_size2_merge.png")
                _cv.save(_src)
                if log:
                    log("尺寸图：两张手选纵向合并（%s + %s）" % (os.path.basename(size), os.path.basename(size2)))
            except Exception:
                size2 = None
        if _clean_sizeimg_manual(_src, si) and log:
            log("尺寸图：用户手工放的 %s%s 优先（轻清洗整图保留 → sizeimg.jpg）" % (
                os.path.basename(size), (" + " + os.path.basename(size2)) if size2 else ""))
        if _src != size:
            try:
                os.remove(_src)
            except Exception:
                pass
    return ok_prod


_CAND_SYS_FILES = {"product.png", "sizeimg.jpg", "set.json", "info.json", "cand.json",
                   "_neg.json", "_cand_ocr.png", "_state_pick.json"}
# 选中产物/手选覆盖文件名不算候选（product*/sizeimg*/主图*/尺寸图*/zol_*——这些是
# 已选结果或覆盖通道，混进清单会被用户当成素材再选一遍，EC8005 官网/product.png 实锤）
_CAND_NOT_SRC = re.compile(r"^(product|sizeimg|主图|尺寸图|尺寸|zol_)", re.I)


def _write_cand_manifest(model, mdir):
    """全量候选清单落盘 cand.json（2026-11-26 用户令「下载完了就全部铺出来我来选」）：
    收录 官网/欣盛/中关村/说明书/其他 五源子目录 + 型号根散图（系统产物排除），
    每源字节降序；每张带 来源/相对路径/px 尺寸/字节 —— 选图面板直接铺这个。"""
    items = []
    for sub in _SRC_TAG_DIRS:
        sd = os.path.join(mdir, sub)
        if not os.path.isdir(sd):
            continue
        _one = []
        for f in sorted(os.listdir(sd)):
            if f.startswith(".") or not f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                continue
            if _CAND_NOT_SRC.match(f):
                continue
            p = os.path.join(sd, f)
            if not os.path.isfile(p):
                continue
            try:
                im = Image.open(p)
                im.load()
            except Exception:
                continue
            if max(im.size) < 250:
                continue
            _one.append({"p": "%s/%s" % (sub, f), "src": sub,
                         "w": im.size[0], "h": im.size[1], "b": os.path.getsize(p)})
        _one.sort(key=lambda x: -x["b"])
        items.extend(_one)
    root_files = []
    try:
        for f in sorted(os.listdir(mdir)):
            if f.startswith(".") or f in _CAND_SYS_FILES or _CAND_NOT_SRC.match(f):
                continue
            p = os.path.join(mdir, f)
            if not os.path.isfile(p) or not f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                continue
            try:
                im = Image.open(p)
                im.load()
            except Exception:
                continue
            if max(im.size) < 250:
                continue
            root_files.append({"p": f, "src": "其他", "w": im.size[0], "h": im.size[1],
                               "b": os.path.getsize(p)})
    except Exception:
        pass
    root_files.sort(key=lambda x: -x["b"])
    items.extend(root_files)
    with io.open(os.path.join(mdir, "cand.json"), "w", encoding="utf-8") as f:
        json.dump({"model": model, "ts": int(time.time()), "items": items},
                  f, ensure_ascii=False)
    return items


def _cand_collect(model, img_urls, mdir, log, page_url=None, kind="", force=0):
    """抓图全落盘 + 全量候选清单，选图交给人工（2026-11-26 用户令「AI选图跟代码
    选图全部删除，下载完了就全部铺出来我来选主图跟尺寸图」）——替代宝套图新链
    （chain="book"）里的 _pick_prod：
    · _manual_overrides 命中（手选/上传过的 官网/主图.*、官网/尺寸图.*）→ 幂等应用，
      手选图永远优先；
    · 本轮 URL 候选全量下载落盘到 官网/欣盛/中关村/其他 子目录（md5 去重、无 40 席
      上限；<250px 小图和 parts_list 配件图不收；海尔 CDN _1200 大图升级照走）；
    · cand.json 全量清单落盘（_write_cand_manifest），= 选图面板数据源；
    · R2 抓取图上云照跑（2026-11-16 用户令「所有的都抓取放到 R2」保留）。
    **不跑任何 AI/代码选图**。返回 (prod|None, sizeimg|None)。"""
    import hashlib
    os.makedirs(mdir, exist_ok=True)
    _manual_overrides(mdir, log)
    # —— 已落盘图 md5 指纹（防同图重复落盘占目录）——
    _exist_md5 = set()
    for _sub in _SRC_TAG_DIRS:
        _sd = os.path.join(mdir, _sub)
        if not os.path.isdir(_sd):
            continue
        for _f in os.listdir(_sd):
            if not _f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                continue
            try:
                _exist_md5.add(hashlib.md5(io.open(os.path.join(_sd, _f), "rb").read()).hexdigest())
            except Exception:
                pass
    # —— 本轮 URL 候选全量下载 ——
    n = 0
    for it in (img_urls or []):
        u, tag = (it if isinstance(it, tuple) else (it, "其他"))
        if not str(u).lower().startswith(("http://", "https://")):
            continue
        if "/parts_list/" in str(u):
            continue    # 配件清单图永不进候选（11-25 用户令）
        n += 1
        raw = None
        for _u in dict.fromkeys((_haier_1200(u), u)):
            try:
                raw = fetch(_u, extra_headers={
                    "Referer": _u.split("/")[0] + "//" + _u.split("/")[2] + "/"},
                    binary=True, timeout=20)
                if raw and len(raw) >= 3000:
                    break
                raw = None
            except Exception:
                raw = None
        if raw is None:
            continue
        try:
            im = Image.open(io.BytesIO(raw))
            im.load()
        except Exception:
            continue
        if min(im.size) < 250:
            continue
        try:
            _fh = hashlib.md5(raw).hexdigest()
        except Exception:
            _fh = None
        if _fh and _fh in _exist_md5:
            continue
        if _fh:
            _exist_md5.add(_fh)
        _sdir = os.path.join(mdir, tag if tag in _SRC_TAG_DIRS else "其他")
        os.makedirs(_sdir, exist_ok=True)
        fp = os.path.join(_sdir, "src_%d.jpg" % n)
        with io.open(fp, "wb") as f:
            f.write(raw)
    # —— 全量清单（选图面板数据源）——
    try:
        _write_cand_manifest(model, mdir)
    except Exception as _e:
        if log:
            log("候选清单落盘失败（不影响选图，面板会现扫）：%r" % _e)
    # —— R2 抓取图上云（11-16 用户令保留，异步不阻塞）——
    try:
        import threading as _th
        import cloud as _cl
        if getattr(_cl, "_cloud_token", lambda: "")():
            _th.Thread(target=_cl.kit_push_model, args=(model, log), daemon=True).start()
    except Exception:
        pass
    # —— 成品三件套自动上云（2026-12-01 用户令「不要每次都确认，直接传」）——
    # info.json（参数）+ product.png（选好的首图）+ sizeimg.jpg（尺寸图）出完即
    # 静默后台上云（有登录态才传；子账号无 /kitup 权限 result_push_cloud 会自己
    # 失败不炸）。2026-11-24 的确认条链路保留但不再触发。
    try:
        import cloud as _cl
        _cl.result_upload_async(model)
    except Exception:
        pass
    prod = os.path.join(mdir, "product.png")
    sizeimg = os.path.join(mdir, "sizeimg.jpg")
    return (prod if os.path.isfile(prod) else None,
            sizeimg if os.path.isfile(sizeimg) else None)


def _rescue_sizeimg_official(mdir, dims=None, log=None):
    """官网编号图里对账补捞尺寸图（2026-11-17 LF4-519WDS9U1 实锤：官网\07.jpg 就是
    正经尺寸线稿 833×1850×594，cfg.dims/size_pills 都有但 sizeimg 空着 —— 全量抓取
    链当时 AI 预算烧完漏选，第 4 格永远退化手绘线稿）。本地线稿初筛（不花钱）→
    AI 终审 → dims 已知时数字必须对得上；捞到即清洗落 sizeimg.jpg，一次落盘永久
    生效。全没捞到记负缓存，两天内不重复烧 AI。返回落盘路径或 None。"""
    si = os.path.join(mdir, "sizeimg.jpg")
    if os.path.isfile(si):
        return si
    od = os.path.join(mdir, "官网")
    if not os.path.isdir(od):
        return None
    if _neg_get(mdir, "sizeimg_rescue", ttl_days=2):
        return None
    cands = []
    for fn in sorted(os.listdir(od)):
        stem, ext = os.path.splitext(fn)
        if ext.lower() not in (".jpg", ".jpeg", ".png", ".webp") or fn.startswith("."):
            continue
        p = os.path.join(od, fn)
        try:
            im = Image.open(p)
            im.load()
        except Exception:
            continue
        if max(im.size) < 300:
            continue
        try:
            if _looks_like_sizeimg(im):
                cands.append((fn, im))
        except Exception:
            pass
        if len(cands) >= 4:
            break
    for fn, im in cands:
        tmp = si + ".rescue.jpg"    # 2026-11-17 坑：PIL 按扩展名定格式，.tmp 直接 ValueError
        try:
            _flat_white(im).save(tmp, "JPEG", quality=92)
        except Exception:
            continue
        ok = False
        if dims and all(dims or []):
            try:
                # 2026-11-27 视觉链下马：AI 读数换本地 OCR 读数对参数
                got = _ocr_dims3(tmp, log)
                ok = bool(got and all(got) and len(got) == 3) and all(
                    abs(float(a) - float(b)) / max(float(b), 1.0) < 0.06
                    for a, b in zip(got, dims))
            except Exception:
                ok = False
        else:
            try:
                ok = bool(_nums_gate(tmp, log, "rescue"))
            except Exception:
                ok = False
        if not ok:
            try:
                os.remove(tmp)
            except Exception:
                pass
            continue
        try:
            os.replace(tmp, si)
        except Exception:
            continue
        if log:
            log("尺寸图：官网 %s 补捞成功（线稿初筛+OCR 对数%s）" % (
                fn, "，数字与参数对得上" if dims else ""))
        return si
    _neg_set(mdir, "sizeimg_rescue")
    if log:
        log("尺寸图：官网编号图里没捞到线稿（已记负缓存，两天内不再试）")
    return None


def _parse_dims(pd):
    """从 props 解析外形尺寸 -> (宽, 高, 深)。
    ① 键里标了顺序（尺寸(宽*高*深)mm / 外形尺寸(深*宽*高)mm）→ 按标签对号入座；
    ② 没标签的「尺寸/外形尺寸」才按大小猜（最大=高、次大=宽、最小=深）。
    EB100Z35Pro2 实锤（2026-10-28）：官网同时给「尺寸」和「尺寸(宽*高*深)mm」同值键，
    先撞无标签键会把宽深对调（深 570 > 宽 550）——必须让带标签的键优先。"""
    items = list((pd or {}).items())
    # 2026-11-04 HP-35 实锤：88mm 这种两位数 Dimensions 被旧正则 \d{3,4} 漏掉，
    # 三个数凑不齐整条放弃 → 尺寸图连真实数字都不印。放宽到 2-4 位。
    def _nums(vs):
        ns = re.findall(r"\d{2,4}(?:\.\d+)?", str(vs))
        return [int(float(x)) for x in ns[-3:]] if len(ns) >= 3 else None
    for k, v in items:                  # ① 带顺序标签：对号入座
        ks = str(k)
        if ("尺寸" not in ks and "外形" not in ks):
            continue
        # 厚=深（HP-35 实锤：官网键是「外形尺寸(宽*高*厚)mm」）
        if not (("深" in ks or "厚" in ks) and "宽" in ks and "高" in ks):
            continue
        nums = _nums(v)
        if not nums:
            continue
        order = []
        for ch, idx in (("深", 0), ("厚", 0), ("宽", 1), ("高", 2)):
            _p = ks.find(ch)
            if _p >= 0:
                order.append((_p, idx))
        order.sort()
        vals = [None, None, None]       # [宽, 高, 深]
        for pos, (_fpos, idx) in enumerate(order):
            nm = nums[pos]
            if idx == 0:
                vals[2] = nm            # 深
            elif idx == 1:
                vals[0] = nm            # 宽
            else:
                vals[1] = nm            # 高
        if all(vals):
            return tuple(vals)
    for k, v in items:                  # ② 无标签：按大小猜
        ks = str(k)
        if "尺寸" not in ks and "外形" not in ks:
            continue
        nums = _nums(v)
        if not nums:
            continue
        ns = sorted(nums, reverse=True)
        return ns[1], ns[0], ns[2]      # 兜底：宽=次大, 高=最大, 深=最小
    # ③ 分列键兜底（2026-11-22 CWC16-B07BK 实锤：官网只给 宽度/高度/深度 三行，
    # 没有任何合并尺寸键——①②都落空，dims=None 尺寸图退化手绘空框）
    _sep = {}
    for k, v in items:
        ks = str(k).strip()
        _m = re.match(r"^(宽度|宽度mm|宽|高度|高|深度|深)$", ks)
        if _m:
            _ns = re.findall(r"\d{2,4}(?:\.\d+)?", str(v))
            if _ns:
                _sep[ks.rstrip("度mm")] = int(float(_ns[0]))
    if {"宽", "高", "深"} <= set(_sep.keys()):
        return _sep["宽"], _sep["高"], _sep["深"]
    return None


def _ensure_dims(info, mdir, img_urls=None, log=None):
    """尺寸补漏（2026-10-29 用户令）：参数里没外形尺寸、又没有官方尺寸图时，
    去说明书站把「外形尺寸/开孔尺寸」等缺键并进 props（已有键绝不覆盖）。
    2026-11-23 用户令（新链）：中关村下线，尺寸补漏只问说明书站（技术数据页常带
    外形尺寸/最小开孔尺寸，_book_fetch 已做防串机+同系列放行）。
    返回 (info, img_urls)。有官方尺寸图时不补——图上数字才权威（ES60H-Q3 图文矛盾实锤）。"""
    log = log or (lambda s: None)
    model = (info.get("model") or "").strip()
    pd0 = pei_core.prop_dict(info.get("props") or [])
    have_si = bool(mdir and os.path.isfile(os.path.join(mdir, "sizeimg.jpg")))
    # 灶具式两段尺寸也算「有尺寸」（2026-10-29 JZT-QHA7BE9 实锤：官网给了
    # 台面730*420/挖孔650*350，这里却跑去乱找不存在的「外形尺寸」白烧一轮）
    if have_si or _parse_dims(pd0) or any(k in pd0 for k in ("台面尺寸", "挖孔尺寸", "开孔尺寸")) \
            or _KNOWN_DIMS.get(model) or _KNOWN_DIMS.get(norm_model(model) or ""):
        return info, img_urls
    log("参数里没外形尺寸，去说明书站补…")
    try:
        book = _book_fetch(model, log)
    except Exception as e:
        log("说明书补尺寸失败：%r" % (e,))
        return info, img_urls
    if book and book.get("rows"):
        have = {str(k) for k, _v in (info.get("props") or [])}
        for k, v in book["rows"]:
            if str(k) not in have:
                info.setdefault("props", []).append((k, v))
        log("说明书补参：%d 条（合计 %d 条）" % (len(book["rows"]), len(info.get("props") or [])))
    return info, img_urls


_AI_KK_PROMPT = """你是闲鱼家电卖家「科科」的文案写手。产品：{pname}（型号 {model}）。

【背景】同店另一个账号「东星斑」已经用参数干货体写过一套卖点。
你这套是科科的，**同样以参数为主**（2026-12-03 用户令「科科的能不能也是以参数为主」），
但挑选角度、排序、句式必须与东星斑完全错开：它先写主参数你就先写差异化参数，
它怎么排你就换一种排法。每个数字仍然必须来自【真实数据】，一个都不许编。

【铁律】
1) 只能使用【真实数据】里出现的参数、功能和数字，绝对禁止编造。参数表里没有的维度一个字都不许写。
2) titles：只写 1 条闲鱼标题。分段式、段与段之间一个空格；不带价格、不带emoji、不带#话题；≤30字；
   必须含：品类词（烘干机/冰箱/洗衣机…照【真实数据】写）+ 型号全码 + 成色词（{fresh}）+ 服务词（全国联保/原厂正品联保）。
3) points：正好6条卖点（印在套图卖点格和文案区）。每条≤36字，格式「短名，一句话」
   （逗号前≤12字是格子标题，逗号后是卖点句）。每条锚定至少一个真实参数（数字或参数值进句子）；
   以参数为主，不要生活场景、买家利益、心理感受这类渲染。不给任何示例句——
   照抄往期套路（任何品类都写「一家五口」「装得下」这类万能句）= 品类跑偏，整条毙。
   绝不许出现【真实数据】里没有的功能（禁止编「智能投放」「WIFI互联」这类）；
   品类主张必须与【真实数据】的品类一致——参数表里没有的部件/功能一个字不许写
   （燃气灶没有内胆/烧烤/容量，烟机没有冷藏，热水器没有烘干）。
   不许写：极限词、价格承诺、参数名括号标注。
4) 两份不能一样：禁止换皮复读东星斑已发出的句子（意思相同或连续7字以上相同都算），
   挑选角度、排序、措辞三样至少错开两样；也不许「参数名：参数值」式干瘪复读，
   参数要进句子里说话。
5) rows：从【真实数据】参数表里挑 6-8 条最适合印在参数图上的主要参数（买家最关心的优先：
   容量/变频/能效等级/噪音/功率/除菌/材质/程序功能…；宽高深外形尺寸不挑，那是尺寸图的事）。
   【铁律】每条的 k（参数名）和 v（参数值）都必须照抄参数表原文——一个字都不许改、不许缩写、
   不许换算单位、不许改数字，抄错一个字都不行；你只负责挑选和排序（最重要的排前面）。
   rows 用字符串数组输出（不要对象数组——小模型引号瑕疵多，2026-11-27 实锤），
   每条格式「参数名|参数值」（半角 | 分隔）：
7) 只输出 JSON，不要解释不要代码块围栏：{{"titles": ["…"], "points": ["…","…","…","…","…","…"], "rows_text": ["参数名原文|参数值原文", …]}}

【真实数据】
品牌：{brand}　品类：{cat}　容量：{cap}
官网标题：{title}
外形尺寸（宽×高×深 mm）：{dims}
参数表（全部）：{params}
官网卖点原文：{sellpoints}
"""


# 品类主张→参数证据表（2026-11-27 KF70「烘干机标题写热水器卖点」实锤）：卖点/标题
# 出现左列品类词而参数池找不到右列任一证据词 = 品类跑偏，整条剔除。
_CAT_CLAIMS = [
    (re.compile(r"烘|干衣|衣物|晾晒"), ("烘干", "干衣", "除湿", "洗涤", "洗净比")),
    (re.compile(r"洗碗|碗筷|碗篮"), ("洗碗机", "洗净比")),
    (re.compile(r"洗衣|脱水|洗涤"), ("洗衣", "洗净比", "洗涤", "脱水")),
    (re.compile(r"冷藏|冷冻|保鲜"), ("冷藏", "冷冻", "保鲜")),
    # 2026-12-02 CS34B2U1 实锤（燃气灶文案写「纳米银内胆/烧烤模式」）：烤箱/微波炉
    # 部件词必须有池内证据，配合联网搜参品类矛盾闸（_CAT_KEY_BANS）双保险。
    (re.compile(r"内胆|烧烤|微波|烘焙|蒸烤|蒸汽"),
     ("内胆", "烧烤", "微波", "烘焙", "蒸烤", "蒸汽", "蒸箱", "烤箱")),
]


def _ai_kk_copy(model, brand, cat, cap, dims, pd, info, sp, log=None):
    """科科份 AI 文案（2026-11-26 用户令「所有的型号，每次抓取下的所有数据全部给AI，
    让他写两份卖点不能一样的」）：蓝底链抓完数据把全量参数喂 GLM，写科科版
    titles+points（买家利益种草体），跟东星斑份（copywriter kind=l 参数干货体，另一套
    PROMPT/另一个人设）措辞角度天然错开——两份不能一样。失败/超时/解析不出返回 None
    （调用方回退 _kit_titles+hard 模板链，绝不挡出货）。"""
    log = log or (lambda s: None)
    try:
        import copywriter as _cw
    except Exception as e:
        log("AI 科科份跳过（copywriter 加载失败）：%r" % (e,))
        return None
    # —— 全量数据打包（用户令「所有的数据全部给AI」）：参数表全量 + 官网 props 全量 + 卖点原文 ——
    # 垃圾行预过滤（2026-11-27 ZQD 实锤）：官网参数表解析脏数据（APP：手册、
    # 「外形尺寸（长」+「×宽×高）」拆行）喂给 AI 会被照搬上参数卡——进池前滤掉
    _JUNK_V = {"手册", "说明书", "详见说明书", "见说明书", "二维码", "是", "否",
               "支持", "有", "无", "-", "——", "暂无"}
    def _param_ok(_ks, _vs):
        if not _ks or not _vs or _vs in _JUNK_V:
            return False
        if _ks.endswith("（") or _ks.endswith("("):    # 拆行 artifact（外形尺寸（长）
            return False
        if _vs.startswith("×") or _vs.startswith("*"):  # 拆行右半（×宽×高）
            return False
        return True
    _params = []
    # 2026-12-03：品类矛盾键（老脏池存量）不进 prompt——喂了 AI 就照写
    _lban_kk = _cat_line_ban_re(model, info)
    for k, v in (pd or {}).items():
        ks, vs = str(k).strip(), str(v).strip()
        if _param_ok(ks, vs) and not (_lban_kk and _lban_kk.search(ks)):
            _params.append("%s：%s" % (ks, vs))
    for k, v in (info.get("props") or []):
        ks, vs = str(k).strip(), str(v).strip()
        if _param_ok(ks, vs) and not (_lban_kk and _lban_kk.search(ks)) \
                and not any(ks == p.split("：")[0] for p in _params):
            _params.append("%s：%s" % (ks, vs))
        if len(_params) >= 80:
            break
    if not _params:
        return None
    _fresh = "全新机"   # 成色口径 2026-11-11 用户令：一律全新机
    prompt = _AI_KK_PROMPT.format(
        pname=str(info.get("pname") or ("%s %s" % (brand, cat))).strip() or model,
        model=model, brand=brand or "（未知）", cat=cat or "（未知）", cap=cap or "（未知）",
        fresh=_fresh,
        title=str(info.get("title") or "")[:120],
        dims="、".join("%d mm" % d for d in (dims or ())) or "（没抓到）",
        params="\n".join(_params[:80])[:3500],
        sellpoints="；".join(str(x) for x in (sp or [])[:10])[:1200] or "（没有）",
    )
    # 2026-11-27 KF70/200-FE7CU1 实锤（用户标题写「热泵烘干机」，参数表全是热水器
    # 证据：制热水能力/水箱/COP）——品类以参数表为权威，标题错词不许带偏卖点
    prompt += ("\n【品类纪律】品类以参数表为权威：所有卖点必须与参数表品类一致。"
               "若标题或品类词与参数表冲突（例：标题写烘干机，参数表是 制热水能力/水箱/"
               "热泵制热 → 热泵热水器），一律按参数表品类写卖点，标题里的错误品类词"
               "绝不带进卖点。\n")
    # 2026-12-02 用户令「两列写的是一样的」实锤（8套/920W/水效2级 换皮复读）：
    # 东星斑/文案三已落库的「数字+单位」参数事实，科科重跑时绝不许再围绕它写。
    try:
        _ua_kk = set()
        for _k2 in ('l', 'x', 's'):
            _cd = _cw._load_kind_cache(model, _k2) or {}
            for _key2 in ('titles', 'points'):
                for _t in (_cd.get(_key2) or []):
                    _ua_kk |= _cw._line_anchors(_t, model)
        prompt += _cw._anchors_block(_ua_kk, '东星斑/文案三')
    except Exception:
        _ua_kk = set()
    try:
        # 2026-11-27 用户令：科科文案切硅基 GLM-Z1-9B-0414（与东星斑份同模型不同人设）
        raw = _cw._z1_chat(prompt)
    except Exception as e:
        log("AI 科科份失败（回退模板链）：%s" % str(e)[:120])
        return None
    try:
        _t = str(raw).strip()
        _t = re.sub(r"^```(?:json)?\s*|\s*```$", "", _t, flags=re.S).strip()
        _m = re.search(r"\{.*\}", _t, flags=re.S)
        if _m:
            _t = _m.group(0)
        j = None
        try:
            j = json.loads(_t)
        except Exception:
            j = None    # Z1-9B JSON 不稳（2026-11-27 实锤：键值引号随机缺失），容错兜底提取
        def _jarr(_key):
            _mm = re.search(r'"%s"\s*:\s*\[([\s\S]*?)\]' % _key, _t)
            if not _mm:
                return []
            return [s.strip() for s in re.findall(r'"([^"]*)"', _mm.group(1)) if s.strip()]
        if j:
            titles = [str(x).strip() for x in (j.get("titles") or []) if str(x).strip()]
            points = [str(x).strip() for x in (j.get("points") or []) if str(x).strip()]
        else:
            titles = _jarr("titles")
            points = _jarr("points")
            log("AI 科科份 JSON 有瑕疵，容错提取：titles %d / points %d"
                % (len(titles), len(points)))
        # —— 锚点级撞车预剔（2026-12-02 用户令「两列写的是一样的」）：AI 无视禁写
        # 清单还把东星斑已用的参数事实（8套/920W/2级）换皮复读 → 整条先剔，
        # 剔完不足 4 条走下面的「<4 回退模板链」。标题不剔（标题必须含容量/型号，
        # 锚点重叠天然难免，比对的是卖点列）。
        if _ua_kk:
            _pts_pre = []
            for _p in points:
                if _cw._line_anchors(_p, model) & _ua_kk:
                    log("科科卖点换皮撞车剔除（参数已被东星斑用掉）：%s" % _p)
                    continue
                _pts_pre.append(_p)
            points = _pts_pre
        # rows 双格式收口：rows_text（["k|v",…] 新格式，字符串数组 Z1 最稳）优先，
        # 旧 rows（[{"k","v"}]）兼容
        _rows_in = _jarr("rows_text") if not j else list(j.get("rows_text") or [])
        _ai_rows_raw = []
        for _s in _rows_in:
            if isinstance(_s, str) and "|" in _s:
                _a, _b = _s.split("|", 1)
                if _a.strip() and _b.strip():
                    _ai_rows_raw.append({"k": _a.strip(), "v": _b.strip()})
        if j and not _ai_rows_raw:
            for _r in (j.get("rows") or []):
                if isinstance(_r, dict) and str(_r.get("k") or "").strip() \
                        and str(_r.get("v") or "").strip():
                    _ai_rows_raw.append(_r)
    except Exception as e:
        log("AI 科科份解析失败（回退模板链）：%r" % (e,))
        return None
    if len(points) < 4:
        log("AI 科科份卖点不足 4 条（回退模板链）")
        return None
    # —— points 数字防编（2026-11-27 Z1 实锤「99.9%高效除菌」——参数池里根本没有
    # 99.9）：卖点句里出现的每个数字（≥2 位起查，单位/年份类 1 位数放过）都必须
    # 在真实数据（参数表+尺寸+容量+型号）里找得到；对不上的句子整条剔除，
    # 剔完 <4 条整个回退模板链。跟 glm_copy 防编校验同口径。——
    _fact_txt = re.sub(r"\s+", "", "\n".join(_params) + " " + model
                       + " " + "".join("%d" % d for d in (dims or ()))
                       + " " + str(cap or "") + " " + str(info.get("title") or "")
                       + " " + "".join(str(x) for x in (sp or ()))    # 官网卖点原文也算证据
                       + " " + str(info.get("pname") or ""))
    _pts_ok = []
    for _p in points:
        _nums = [n for n in re.findall(r"\d+(?:\.\d+)?", str(_p)) if len(n) >= 2]
        if not all(n in _fact_txt for n in _nums):
            log("科科卖点防编剔除（数字无据）：%s" % _p)
            continue
        # 中文承诺词防编（2026-11-27 Z1 实锤「一级能效/十年质保」——中文数字绕过
        # 数字校验）：承诺词必须在真实数据里有证据才放行
        _pledge = (("十年", ("10年", "十年")), ("终身", ("终身",)),
                   ("一级能效", ("一级", "1级", "能效")), ("二级能效", ("二级", "2级", "能效")),
                   ("三重", ("三重",)), ("双重", ("双重",)), ("国家级", ("国家级",)))
        _bad = False
        for _w, _ev in _pledge:
            if _w in _p and not any(e in _fact_txt for e in _ev):
                log("科科卖点防编剔除（承诺词无据）：%s" % _p)
                _bad = True
                break
        if not _bad:
            # 名词性主张防编（2026-11-27 ZQD 实锤「冷藏冷冻分储」——消毒柜参数池
            # 里 0 次出现，纯编）：卖点短名（「，」前的功能词，剥掉数字）的 2 字
            # 组词至少一个要在真实数据里找得到；全都找不到=整条凭空捏造，剔除。
            _nm = re.split(r"[，,]", str(_p), 1)[0]
            _nm = re.sub(r"[\d%.*×xX]+", "", _nm)
            if len(_nm) >= 2:
                _grams = [_nm[i:i + 2] for i in range(len(_nm) - 1)]
                if _grams and not any(g in _fact_txt for g in _grams):
                    log("科科卖点防编剔除（名词无据）：%s" % _p)
                    _bad = True
        if not _bad:
            # 品类证据闸（2026-11-27 KF70 实锤「一家五口的衣物轻松装下」——热水器参数池
            # 零烘干证据，AI 跟着用户标题「烘干机」跑偏）：整句品类主张词必须有参数池
            # 证据才放行，没证据=品类跑偏，整条剔。
            for _cre, _ev in _CAT_CLAIMS:
                if _cre.search(_p) and not any(e in _fact_txt for e in _ev):
                    log("科科卖点品类闸剔除（%s 无参数证据）：%s" % (_ev[0], _p))
                    _bad = True
                    break
        if not _bad and _cat_text_banned(model, _p, info):
            # 句子级品类矛盾闸（2026-12-03 CS34B2U1 实锤）：灶具写容量/内胆/烧烤/
            # 一家五口——不管证据有没有，品类先验说矛盾就是矛盾，整条毙。
            log("科科卖点品类矛盾剔除：%s" % _p)
            _bad = True
        if not _bad:
            _pts_ok.append(_p)
    points = _pts_ok
    if len(points) < 4:
        log("AI 科科份防编后剩 %d 条（<4 回退模板链）" % len(points))
        return None
    # —— rows 硬校验（用户令「参数一定要是对的哦」）：AI 只许挑选排序不许改写——
    # 每条 v 必须能对上原参数池某个真值（规范化子串包含），k 原样或原 k 的前缀；
    # 对不上的行直接丢弃，剩余不足 5 条就整个放弃 rows（回退规则精选链）。
    _ai_rows = []
    try:
        _pool_kv = {}
        for _pk, _pv in ((pd or {}).items()):
            _pool_kv.setdefault(re.sub(r"\s+", "", str(_pk)), str(_pv))
        _pool_vals = [re.sub(r"\s+", "", str(v)) for v in _pool_kv.values()]
        for _r in _ai_rows_raw:
            if not isinstance(_r, dict):
                continue
            _rk = re.sub(r"\s+", "", str(_r.get("k") or ""))
            _rv = re.sub(r"\s+", "", str(_r.get("v") or ""))
            if not _rk or not _rv:
                continue
            _v_ok = any(_rv and (_rv == pv or _rv in pv) for pv in _pool_vals)
            _k_ok = _rk in _pool_kv or any(pk.startswith(_rk) for pk in _pool_kv)
            if _v_ok and _k_ok and _param_row_ok(str(_r.get("k")), str(_r.get("v"))):
                _ai_rows.append((str(_r.get("k")).strip(), str(_r.get("v")).strip()))
    except Exception:
        _ai_rows = []
    # 同值去重（2026-11-26 CGS10YTFBHAU1 实锤「额定容量 10kg / 烘干容量(kg) 10」同卡
    # 重复观感差）：数字指纹相同即重复——「10kg」和「10」抽数字都是 10，留 AI 排序靠前的
    _seen_v = set()
    _rows_dedup = []
    for _rk, _rv in _ai_rows:
        _vv = re.sub(r"\s+", "", _rv).lower()
        _fp = re.sub(r"^[^\d]+|[^\d]+$", "", _vv) or _vv   # 抽首尾数字主体（单位剥掉）
        if _fp in _seen_v:
            continue
        _seen_v.add(_fp)
        _rows_dedup.append((_rk, _rv))
    _ai_rows = _rows_dedup
    if len(_ai_rows) < 5:
        _ai_rows = []
        log("AI 挑选参数校验不过 %d 条（回退规则精选链）" % len(_ai_rows))
    else:
        log("AI 挑选参数 %d 条全部通过原值校验（参数图用）" % len(_ai_rows))
    # 与东星斑份（kind=l 缓存已存在时）逐句剥重——两份不能一样的硬保险
    try:
        import copywriter as _cw2
        _nm = _cw2._safe_dir(_cw2.norm_model(model) or model)
        _lf = os.path.join(_cw2.copy_root(), "%s_l_v7.json" % _nm)
        if os.path.isfile(_lf):
            with io.open(_lf, encoding="utf-8") as f:
                _ld = json.load(f) or {}
            _ban = set()
            for x in (_ld.get("points") or []):
                _ban.add(re.sub(r"[\s，,。！!？?·]", "", str(x)))
            _pts = []
            for x in points:
                if re.sub(r"[\s，,。！!？?·]", "", x) not in _ban:
                    _pts.append(x)
            if len(_pts) >= 4:
                points = _pts
    except Exception:
        pass
    # AI 标题同过品类闸（用户标题错词 AI 别照抄成自己的标题；全剔=回退模板链）
    _tts_ok = []
    for _t in titles:
        if any(_cre.search(_t) and not any(e in _fact_txt for e in _ev)
               for _cre, _ev in _CAT_CLAIMS):
            log("科科标题品类闸剔除：%s" % _t)
            continue
        if _cat_text_banned(model, _t, info):
            log("科科标题品类矛盾剔除：%s" % _t)
            continue
        _tts_ok.append(_t)
    titles = _tts_ok
    log("AI 科科份：%d 条标题 + %d 条卖点（参数为主·角度错开）%s"
        % (len(titles), len(points), "+ 参数 %d 条" % len(_ai_rows) if _ai_rows else ""))
    return {"titles": titles, "points": points, "rows": _ai_rows}


def _kit_titles(brand, model, pd, info, sp):
    """蓝底套图标题三档（2026-10-22 三审定稿：品牌+卖点+新机+型号四要素）。
    卖点只从真实参数派生硬卖点（容量/门体/风冷/静音/变频/壁挂/大屏…），
    卖点句名里的服务话术（安装省心/日常好打理/官方正品）一概不要——2026-10-22
    用户两连实锤「一点卖点都没看出来」。"""
    feats = []
    caps = []
    noise_vals = []   # 多个噪音键取最小值只出一条（CGT90 64/69 两条重复实锤）
    def _add(x):
        if x and x not in feats and len(x) <= 7 and len(feats) < 5:
            feats.append(x)
    # 技术词：官网页标题里的招牌技术（XQS100-BZ6VE2「10公斤双动力波轮洗衣机」实锤）
    tt = str(info.get("title") or "")
    # 2026-11-22 CWC16-B07BK 实锤：品名/标题的 N套 = 整机总量口径（双子抽屉 8×2=16），
    # 先进 caps 且 总位=True，压过参数「装载容量 8套/每抽屉」——标题容量跟整机一致
    if "洗碗" in tt:
        _tcm2 = re.search(r"(\d{1,2})套", tt)
        if _tcm2:
            caps.append((True, int(_tcm2.group(1)), "套"))
    for w in ("双动力", "空气洗", "精华洗", "活水洗", "除螨", "防缠绕", "直驱"):
        if w in tt:
            _add(w)
    m_vol = re.search(r"(?<!\d)(\d{2,3})升", tt) if "热水器" in tt else None
    if m_vol:
        _add(m_vol.group(1) + "升大水量")
    m_hood = re.search(r"(顶吸|侧吸)", tt)
    if m_hood:
        _add(m_hood.group(1))
    for k, v in ((pd or {}).items()):
        ks, vs = str(k), str(v)
        if "直驱" in vs and ("电机" in ks or "变频" in ks or "电机" in vs):
            _add("直驱变频")
        if "制冷" in ks and "风冷" in vs:
            _add("风冷无霜")
        if "变频" in vs and ("压缩机" in ks or "电机" in ks or "变频" in ks):
            # 直驱变频与变频节能语义撞车，互斥只收一个（XQS100「直驱变频变频节能」实锤）
            if "直驱" in vs:
                _add("直驱变频")
            else:
                _add("变频节能")
        if "能效" in ks and "级" in vs:
            n = re.sub(r"[^1-3]", "", vs)
            # 只有一级能效算卖点，二三级不够格（2026-10-22 用户实锤"二级能效也能是卖点？"）
            if n == "1":
                _add("一级能效")
        if "屏幕尺寸" in ks or ("尺寸" in ks and "寸" in vs):
            n = re.sub(r"[^0-9]", "", vs)
            if n:
                _add(n + "寸大屏")
        if "噪音" in ks or "噪声" in ks:
            n = re.sub(r"[^0-9]", "", vs)
            if n:
                noise_vals.append(int(n))
        if "爆炒风量" in ks or "排风量" in ks:
            m = re.search(r"\d+", vs)
            # ≥18m³ 才算大风量卖点（工作风量 11 不够格）；search 首段数字
            # （[^0-9] 会把 21m³/min 剥成 213，³ 被拼错位实锤）
            if m and 18 <= int(m.group(0)) <= 40:
                _add(m.group(0) + "m³大风量")
        if "热水产率" in ks:
            m = re.search(r"\d+", vs)
            if m:
                _add(m.group(0) + "升大水量")
        if ("造型款式" in ks or ks == "款式"):
            for w in ("顶吸", "侧吸"):
                if w in vs:
                    _add(w)
                    break
        if "容积" in ks or ("容量" in ks and "kg" not in vs.lower()):
            # 2026-11-22 CWC16-B07BK 实锤：「装载容量 8套/每抽屉」抽屉口径不进标题
            # 容量（跟整机 16套 打架），标题口径已在上面的品名 N套 收过
            if "每抽屉" in vs:
                continue
            n = re.sub(r"[^0-9]", "", vs)
            if n:
                # 洗碗机容量单位 件/套（CWY15 总容积=15件 实锤），冰箱冷柜才是 L
                caps.append(("总" in ks, int(n), "套" if ("套" in vs or "件" in vs) else "L"))
        if "洗涤容量" in ks and ("套" in vs or "件" in vs):
            n = re.sub(r"[^0-9]", "", vs)
            if n:
                caps.append((True, int(n), "套"))
        if "洗涤容量" in ks and "kg" in vs.lower():
            # 洗衣机公斤容量也是大容量卖点（XQS100「10公斤大容量」漏收实锤）
            # 2026-11-23 双筒口径：上筒4kg+下筒8kg 要相加=12，剥数字会拼成 48（C8U12G3 实锤）
            _n = _kg_cap(vs)
            if _n:
                caps.append((True, int(_n), "公斤"))
        if "干燥方式" in ks and vs and vs not in ("无", "否", "不支持"):
            _add(str(vs)[:7])  # 智能开门速干
        if "消毒方式" in ks and vs and vs not in ("无", "否", "不支持"):
            _add(str(vs)[:2] + "消毒")  # 高温消毒
        if "洗烘" in ks + vs:
            _add("洗烘一体")
        if ("温区" in ks or "温控" in ks) and ("三" in vs or "变温" in vs):
            _add("多温区")
        if "壁挂" in ks and vs in ("是", "支持", "有", "具备"):
            _add("支持壁挂")
        if ("工作原理" in ks or "滤芯" in ks or "渗透" in ks or "过滤" in ks) and (
                "RO" in vs.upper() or "反渗透" in vs):
            _add("RO反渗透")  # 净水机（HKC3000 实锤：参数有 RO 膜但标题空）
        if "通量" in ks and vs:
            n = re.sub(r"[^0-9G]", "", vs.upper())
            if n:
                _add(n + "大通量")
        if ("箱门" in ks or "门体" in ks or "开门" in ks or "结构" in ks):
            for w, t in (("十字", "十字门"), ("对开", "对开门"), ("多门", "多门"),
                         ("三门", "三门"), ("双门", "双门")):
                if w in vs:
                    _add(t)
                    break
    if caps:
        best = max(caps, key=lambda t: (t[0], t[1]))  # 优先总容积，否则最大数
        _add("%d%s大容量" % (best[1], best[2]))
    if noise_vals:
        _add("%d分贝静音" % min(noise_vals))
    # 卖点短语化：按分量排序后贪心拼接（每条最多 2 个卖点），同组合去重，单卖点补位
    def _rank(x):
        if "大容量" in x or "大屏" in x or "大水量" in x or "大风量" in x:
            return 0
        if "门" in x and x.endswith("门"):
            return 1
        if "风冷" in x or "洗烘" in x:
            return 2
        if "静音" in x:
            return 3
        if x.startswith("变频"):
            return 4
        if "温区" in x or "壁挂" in x:
            return 5
        return 6
    # dict.fromkeys 保序去重——set 无序（中文 hash 每次进程都变），
    # 主卖点顺序会随机漂移（title 招牌词「双动力」可能被挤到后面，实锤）
    order = sorted(dict.fromkeys(feats), key=_rank)
    budget = max(4, 30 - len(brand) - 2 - len(model) - 3)  # 3 个分隔空格也占字数
    # 三条标题三路走（2026-10-23 用户拍板样板）：技术 / 容量+能效 / 能效+技术，
    # 条条主卖点不同，不再互相排列组合（XQS100 三条全是变频+能效的子集实锤）
    def _bucket(x):
        if "大容量" in x or "大屏" in x or "大水量" in x or "大风量" in x or x.endswith("门"):
            return "cap"
        if "能效" in x or "静音" in x or x.startswith("变频"):
            return "eff"
        return "tech"
    buckets = {"tech": [], "cap": [], "eff": []}
    for f in order:
        buckets[_bucket(f)].append(f)
    phrases = []
    seen_sets = []

    def _try_add(cur):
        if cur and frozenset(g for g in order if g in cur) not in seen_sets:
            seen_sets.append(frozenset(g for g in order if g in cur))
            phrases.append(cur)
            return True
        return False

    used_mains = set()
    for main, sub in (("tech", "cap"), ("cap", "eff"), ("tech", "eff"),
                      ("eff", "tech"), ("cap", "tech"), ("eff", "cap")):
        if len(phrases) >= 3:
            break
        mains = buckets[main] or buckets[sub] or order
        subs = buckets[sub] or buckets[main] or order
        # 主卖点用没用过的（三条路各一个主心骨），主桶空了才复用
        main_f = next((f for f in mains if f not in used_mains), mains[0] if mains else "")
        cur = main_f if main_f and len(main_f) <= budget else ""
        for f in (subs + order):
            if f in cur:
                continue
            if len(cur) + len(f) <= budget:
                cur += f
            if sum(1 for g in order if g in cur) >= 2:
                break  # 每条最多 2 个卖点，多了变复读（55A30 实锤）
        if _try_add(cur) and main_f:
            used_mains.add(main_f)
    # 三路没凑满三条：按 rank 顺序单卖点补位
    for f in order:
        if len(phrases) >= 3:
            break
        if frozenset([f]) not in seen_sets:
            seen_sets.append(frozenset([f]))
            phrases.append(f)
    if not phrases:
        # 参数完全派生不出卖点（冷门品类）：退回卖点句名，三条全同比空白强
        for s_ in (sp or [])[:8]:
            nm = re.split(r"[，,]", str(s_))[0].strip()
            nm = re.sub(r"(动力|功能|设计|升级)$", "", nm)
            if 3 <= len(nm) <= 7 and not re.search(r"全新|清仓|特价|钣金|低价|用料扎实|安装|打理|正品|验货|开箱", nm):
                if nm not in phrases:
                    phrases.append(nm)
            if len(phrases) >= 3:
                break
    if len(phrases) < 3:
        # 卖点凑不满三条：品类词/裸标题补位，绝不三条全同（2026-10-22 CWY15-29BKU1 实锤）
        _cat = ""
        try:
            import pei_core as _pc
            _cat = _pc.cat_from_url(info.get("url") or "") or (_pc.cat_name(info) or "").strip()
        except Exception:
            _cat = ""
        for fill in ((_cat or "") + "新机", "新机"):
            ft = fill.replace("新机", "").strip()
            key = ft if ft else "BARE"
            if key not in seen_sets and brand + " " + fill + " " + model != brand + " " + (phrases[0] if phrases else "") + " 新机 " + model:
                seen_sets.append(key)
                phrases.append(ft)
            if len(phrases) >= 3:
                break
    # 四要素：品牌+卖点+新机+型号，空格分隔（2026-10-22 用户令：标题要有间隔）；空段不留双空格
    out = []
    for p in (phrases[:3] if phrases else [""] * 3):
        out.append(" ".join(x for x in (brand, p.strip(), "新机", model) if x.strip()))
    return out


# 双筒容量解析（上筒4kg+下筒8kg → 12），实现在 pei_core.kg_cap（C8U12G3 实锤）
_kg_cap = pei_core.kg_cap


def _hard_points(info, pd, sp):
    """卖点一话一行（2026-10-23 用户拍板样板口径）：每行具体硬货
    （双动力双电机反向旋洗/床单被罩一次洗完/电费不到一度），
    不要安装省心、日常好打理这类虚话。品类话术模板优先，官网卖点硬行兜底。"""
    cat = str(info.get("cat") or "")
    tt = str(info.get("title") or "")
    # 品类废词兜底（2026-11-21 CWC8 实锤）：cat 是「电器/家电」空词时从标题认品类，
    # 认不出就把洗碗机/冰箱模板全判空，掉进通用分支出「冷藏冷冻分储」串品类话术
    if cat in ("", "电器", "家电"):
        try:
            import pei_core as _pchp
            _w = next((w for w in _pchp.CAT_WORDS if w in tt), "")
            if _w:
                cat = _w
        except Exception:
            pass
    alltext = tt + " " + " ".join(str(k) + str(v) for k, v in (info.get("props") or []))
    out = []

    def num(v):
        m = re.search(r"\d+(\.\d+)?", str(v))
        return m.group(0) if m else None

    cap_kg = cap_l = cap_set = None
    eff1 = bool(re.search(r"1级|一级", str(pd.get("能效等级", ""))))
    inv = "变频" in alltext
    wide = None
    for k, v in pd.items():
        ks, vs = str(k), str(v)
        if cap_kg is None and "洗涤容量" in ks and "kg" in vs.lower():
            # 2026-11-23 双筒口径：上筒4kg+下筒8kg 相加=12（C8U12G3「4公斤」实锤）
            _kc = _kg_cap(vs)
            cap_kg = str(_kc) if _kc else num(vs)
        if cap_set is None and ("洗涤容量" in ks or "套数" in ks or "装载容量" in ks) and ("套" in vs or "件" in vs):
            cap_set = num(vs)
        if cap_l is None and ("总容积" in ks or ("容积" in ks and "L" in vs.upper())):
            cap_l = num(vs)
        if wide is None and "尺寸" in ks:
            m = re.search(r"(\d{3})", vs)
            if m:
                wide = int(m.group(1))

    def add(s):
        if not s or len(out) >= 6:
            return
        # 按卖点名（逗号前段）去重：模板行和官网兜底行常同名不同尾，
        # 整句比对拦不住，图上就会出现两张「80升大水量」（10-26 实锤）
        # 2026-11-11 用户令「卖点增加到5个左右」配套：公斤/kg、全半角归一再比，
        # 「10公斤大容量」和「10kg大容量」这种双胞胎别占两行
        def _nk(x):
            t = re.split(r"[，,]", str(x))[0].strip()
            t = t.replace("公斤", "kg").replace("KG", "kg").replace("ＫＧ", "kg")
            # 2026-11-20 实锤「400L总容积」vs「400升总容积」「一级能效」vs「1级能效」
            # 换皮双占两行：升→L、一级→1级 也归一
            t = t.replace("升", "L").replace("一级", "1级")
            # 2026-11-17 用户实锤「12公斤大容量 / 12kg 容量」双占两行：大容量归一成容量
            t = t.replace("大容量", "容量").replace("大水量", "水量")
            # 2026-11-17 实锤「运行噪音 52dB / 52分贝低噪」双占两行：分贝归一 +
            # 剥掉「运行噪音/噪音/噪声」前缀，让 52db 是 52db低噪 的前缀 → 判重命中
            t = t.replace("分贝", "db").replace("dB", "db").replace("DB", "db")
            t = re.sub(r"^(运行)?噪[音声]", "", t)
            return re.sub(r"\s+", "", t).lower()
        _ks = _nk(s)
        # 2026-11-17 用户实锤「一级能效，洗一次电费不到一度 / 一级能效省电，开着也不
        # 心疼电费」双占两行：首段同头（一个键是另一个的前缀）也算换皮重复
        if any(_nk(x) == _ks or _nk(x).startswith(_ks) or _ks.startswith(_nk(x))
               for x in out):
            return
        out.append(s)

    def _eff_line(pre=""):
        if eff1:
            add((pre + "一级能效变频电机，省电低噪") if inv else (pre + "一级能效，节能省电"))
        elif inv:
            add(pre + "变频电机，省电安静噪音低")

    if "洗衣机" in cat or "波轮" in tt or "滚筒" in tt:
        if "双动力" in alltext:
            add("双动力双电机，内外桶反向旋洗")
        if "直驱" in alltext:
            add("直驱变频电机，动力强噪音小")
        if "洗烘" in alltext:
            add("洗烘一体，洗完直接穿")
        if cap_kg:
            add("%s公斤洗涤容量" % cap_kg)
        _eff_line()
        if wide and wide <= 600:
            add("%dmm超薄机身" % wide)
    elif "冰箱" in cat or "冷柜" in tt or "冰柜" in tt:
        if "风冷" in alltext:
            add("风冷无霜，不用手动除霜")
        if cap_l:
            _lc = num(str(pd.get("冷藏室容积(L)", "") or pd.get("冷藏室容积", "")))
            _fz = num(str(pd.get("冷冻室容积(L)", "") or pd.get("冷冻室容积", "")))
            if _lc and _fz:
                add("%sL总容积，冷藏%sL+冷冻%sL" % (cap_l, _lc, _fz))
            else:
                add("%sL总容积" % cap_l)
        if "十字" in alltext:
            add("十字对开门，分区储存")
        elif "多门" in alltext:
            add("多门分储，分区存放")
        elif "对开" in alltext:
            add("对开门设计，分区分储")
        if "净味" in alltext or "除菌" in alltext or "杀菌" in alltext:
            add("净味除菌")
        if eff1:
            add("一级能效变频压缩机" if inv else "一级能效，节能省电")
        elif inv:
            add("变频压缩机，控温稳定")
    elif "洗碗机" in cat or "洗碗" in tt:
        # 容量口径（2026-11-22 CWC16-B07BK 实锤）：品名/标题的 N套 = 整机总量
        # （自家价格表口径），优先于参数「餐具装载容量 8套/每抽屉」——双子抽屉
        # 8×2=16，参数值抢先会出「8套大容量」跟标题 16套 打架
        _mt = re.search(r"(\d{1,2})套", tt or "")
        if _mt:
            cap_set = _mt.group(1)
        elif not cap_set:
            _ms = re.search(r"(\d{1,2})套", alltext)
            if _ms:
                cap_set = _ms.group(1)
        if cap_set:
            add("%s套大容量，锅碗瓢盆一次洗完" % cap_set)
        if "开门速干" in alltext or "干燥方式" in str(pd):
            add("智能开门速干")
        if "消毒" in alltext or "除菌" in alltext or "杀菌" in alltext:
            add("高温除菌消毒")
        # 2026-11-21 CWC8 实锤补货：单抽屉/水效等级都是真卖点，模板原来只出 2-3 条
        # 2026-11-22 CWC16 实锤：双子抽屉（分层摆放）和抽屉式（抽拉取放）是两个角度，
        # 品名带双子时两条都出——措辞必异不算双胞胎
        if "双子抽屉" in alltext:
            add("双子抽屉分层放，大小餐具分开摆")
        if "抽屉" in alltext:
            add("抽屉式设计，抽拉取放不弯腰")
        if "嵌" in alltext:
            add("嵌入式安装，嵌进橱柜不占地")
        _wsx = num(str(pd.get("水效等级", "") or ""))
        if _wsx:
            add("水效%s级，节水节能" % _wsx)
    elif "电视" in cat or "电视" in tt:
        n = num(str(pd.get("屏幕尺寸", "")) or (re.search(r"(\d{2,3})寸", tt).group(1) if re.search(r"(\d{2,3})寸", tt) else None))
        if n:
            add("%s寸大屏" % n)
        if "4K" in alltext.upper():
            add("4K超高清")
        _eff_line()
        if "语音" in alltext:
            add("语音遥控")
    elif "空调" in cat or "空调" in tt:
        n = num(str(pd.get("匹数", "")))
        if n:
            add("%s匹%s" % (n, "变频空调" if inv else "空调"))
        if "自清洁" in alltext:
            add("自清洁内机")
        _eff_line()
    elif "净水" in cat or "净水" in tt:
        if "RO" in alltext.upper() or "反渗透" in alltext:
            add("RO反渗透过滤")
        n = num(str(pd.get("通量", "")))
        if n:
            add("%sG大通量" % n)
        # 2026-11-04 用户令「卖点才一个」：前置过滤器/超滤这类没 RO 没通量的，
        # 从官网 props 里抠硬货（HP-35 实锤整条链只剩一行尺寸）
        if "前置" in alltext or "管道" in alltext:
            add("前置过滤，全屋用水先过滤")
        if "不锈钢" in alltext and ("滤" in alltext):
            add("不锈钢滤网滤芯")
        if "反冲洗" in alltext or "冲洗" in alltext:
            add("滤芯可反复冲洗")
        _pv = str(pd.get("进水压力", "") or pd.get("进水压力(Mpa)", ""))
        if re.search(r"\d", _pv):
            add("%sMPa宽水压适配" % _pv.replace("MPa", "").replace("Mpa", "").strip())
        _dm = re.search(r"(\d{2,3}[*×x]\d{2,3}[*×x]\d{2,3})", str(pd.get("外形尺寸", "")) or alltext)
        if _dm:
            add("%smm小巧机身" % _dm.group(1))
    elif "油烟机" in tt or "烟机" in tt or "爆炒风量" in str(pd) or "排风量" in str(pd):
        n = None
        for k, v in pd.items():
            ks = str(k)
            if "爆炒风量" in ks or "排风量" in ks:
                m = re.search(r"(\d+)", str(v))
                if m and int(m.group(1)) >= 18:
                    n = m.group(1)
                    break
        if n:
            add("%sm³大风量" % n)
        n2 = num(str(pd.get("半消声室噪声(dB(A))", "")) or str(pd.get("半消声室噪音", "")))
        if n2:
            add("%s分贝低噪" % n2)
        if eff1:
            add("一级能效，节能省电")
        nums_dim = re.findall(r"(\d{3,4})", str(pd.get("外形尺寸(深*宽*高)mm", "")) or str(pd.get("外形尺寸", "")))
        if nums_dim and int(nums_dim[0]) <= 400:
            add("%smm超薄机身" % nums_dim[0])
        elif len(nums_dim) >= 2 and int(nums_dim[1]) >= 800:
            add("%smm宽拢烟腔" % nums_dim[1])
    elif "燃气" in tt or "热水产率" in str(pd) or "气源" in str(pd):
        n = num(str(pd.get("热水产率(L/min)", "")))
        if not n:
            m = re.search(r"(\d{2})升", tt)
            n = m.group(1) if m else None
        if n:
            add("%sL/min热水产率" % n)
        if "CO" in alltext.upper() and "防护" in alltext:
            add("CO安全防护")
        elif "熄火" in alltext or "防干烧" in alltext or "双气" in alltext:
            add("多重安全防护，熄火断气自动保护")
        if "宽频" in alltext and "水温" in alltext:
            add("宽频调温，水温稳定")
        if "抑菌" in tt:
            add("高温抑菌")
    elif "热水器" in cat or "热水器" in tt:
        n = num(str(pd.get("容积", "")))
        if not n:
            m = re.search(r"(\d{2})升", tt)
            n = m.group(1) if m else None
        if n:
            add("%s升容量" % n)
        if "三层胆" in alltext or "金刚" in alltext:
            add("金刚三层胆内胆")
        if "速热" in alltext:
            add("储热速热二合一")
        if "保温" in alltext:
            add("360°全方位保温")
        elif "抑菌" in tt:
            add("高温抑菌内胆")
        if "防干烧" in alltext or "超温" in alltext:
            add("多重安全防护，防干烧防超温")
    # 模板没凑满：官网卖点里挑硬行补（含数字或带解释的），虚话一概不要
    # 2026-11-11 用户令「卖点增加到5个左右」：目标保底 5 条——
    # ① 官网硬行放宽收（≥8 字的具体短语也收，虚话黑名单照样拦）；
    # ② 还不够就从前三档真实参数补通用硬货（噪音/除菌/变频/智能互联/预约），
    #    全部走 add() 的同名去重，绝不出现双胞胎行。
    if len(out) < 6:
        for s_ in (sp or []):
            s_ = str(s_).strip()
            if not s_ or re.search(r"安装省心|师傅上门|日常好打理|省时省力|用料扎实|细节经得起|官方正品|验货|开箱|[23]级能效|心疼|一周|一次洗完|一次装下|一次买齐|一次买|不冻手|不吵|不愁|不串味|不占地|不拥挤|不心疼|够用|接力洗|带得动|罩得住|不过脸|扰眠|一目了然|各归各位|还是烫的|不等热水|更干净|更保鲜|更安心|也不用等|不用等|够沉浸|更省空间|更省心|随用随热不用等", s_):
                continue
            if re.search(r"\d", s_) or "，" in s_ or len(s_) >= 8:
                add(s_)
            if len(out) >= 6:
                break
    if len(out) < 5:
        _effv = str(pd.get("能效等级") or pd.get("能效效率等级") or "").strip()
        if _effv and re.search(r"1级|一级", _effv):
            add("一级能效，节能省电")
        _nz = None
        for k, v in pd.items():
            if "噪" in str(k):
                _n = re.sub(r"[^0-9.]", "", str(v))
                if _n and float(_n) < 70:
                    _nz = _n
                    break
        if _nz:
            add("%s分贝低噪" % _nz)
        if "除菌" in alltext or "杀菌" in alltext or "消毒" in alltext:
            add("除菌洗护")
        if "预约" in alltext:
            add("支持预约功能")
        if "智能" in alltext or "wifi" in alltext.lower() or "物联" in alltext:
            add("智能互联，手机远程操控")
    # 2026-11-25 用户令「这两个文案写的很好，但是科科的写的不够啊」：模板+官网+通用
    # 兜底走完仍不满 6 条时，参数行直给补点（东星斑同款参数事实口径）——只挑带数字
    # 的真参数行，重量/电压/尺寸/包装这类废键一概不进；值已在已有卖点里的跳过
    # （2200W/1级能效这种不许占两行）。add() 自带同名去重，绝不双胞胎。
    if len(out) < 6:
        _have = " ".join(out)
        for k, v in (info.get("props") or []):
            if len(out) >= 6:
                break
            ks, vs = str(k).strip(), str(v).strip()
            if not vs or vs in ("支持", "是", "有", "具备", "yes", "Yes", "否", "无"):
                continue
            if any(x in ks for x in ("净重", "毛重", "重量", "包装", "电压", "电源",
                                     "型号", "品牌", "产地", "颜色", "尺寸",
                                     "条码", "编码", "货号")):
                continue
            # 2026-11-25 XQB120-BS5VE1 实锤：washerh5 线稿标注键直拼出「宽度W580 /
            # 宽度W1620 / 高度H11357」——W1+620 粘连读成「宽1620」、H1+1357 粘连
            # 读成「高11357」，卖货文案全废。①键尾字母带数字（W1/D1/H1）=线稿第二组
            # （含管路凸出/开盖预留口径），卖货不报；②键尾单个大写字母是线稿标注
            # 残留（宽度W），剥掉成「宽度580」（剥字母在下面 _kg 定义后做）。
            if re.search(r"[A-Za-z]\d$", ks):
                continue
            if not re.search(r"\d", vs):
                continue
            # 键名剥括号；括号里是纯单位（W/MPa/℃/L）且值里没带就补回值尾
            _mp = re.search(r"[（(]([^（）()]*)[）)]", ks)
            _u = _mp.group(1).strip() if _mp else ""
            _kg = re.sub(r"[（(][^（）()]*[）)]", "", ks).strip()
            _kg = re.sub(r"(?<=[\u4e00-\u9fa5])[A-Z]$", "", _kg)
            if _u and _u.upper() not in vs.upper() and re.match(r"^[A-Za-z%℃]{1,5}$", _u):
                _line = _kg + vs + _u
            else:
                _line = (_kg + vs) if _kg else vs
            if _line in _have or vs in _have:
                continue
            add(_line)
    return out


def _short_feats(pd, info):
    """img1 底部卖点行：3-4 个真实参数短词。"""
    out = []
    _kg = {}   # 公斤容量（2026-11-04 XQG110 实锤：洗涤容量(kg)=11 被拼成「11L大容量」）
    def add(s):
        if s and s not in out and len(out) < 4:
            out.append(s)
    for k, v in pd.items():
        ks, vs = str(k), str(v)
        if "制冷方式" in ks and "风冷" in vs:
            add("风冷无霜")
        if "制冷方式" in ks and "风直冷" in vs:
            add("风直冷")
        if ("温区" in ks or "温控" in ks) and ("三" in vs or "多" in vs or "变温" in vs):
            add("三温区")
        if ("物联" in ks or "智能" in ks or "WiFi" in ks.upper()) and (
                vs in ("支持", "是", "有", "具备") or "WiFi" in vs.upper() or "远程" in vs):
            add("智能WiFi")
        if ("箱门" in ks or "门体" in ks or "门材质" in ks) and "玻璃" in vs:
            add("玻璃门")
        if ("能效" in ks) and vs and re.sub(r"[^1-3]", "", vs) == "1":  # 只有一级能效算卖点
            add(vs.replace("1", "一").replace("2", "二").replace("3", "三") + ("级能效" if "级" not in vs else ""))
        if "噪音" in ks or "噪声" in ks:
            n = re.sub(r"[^0-9.]", "", vs)
            # 2026-11-17 用户实锤「70分贝静音」自相矛盾：分贝大了就不叫静音，
            # >56dB 的噪音值（脱水噪音这类）不进卖点行
            try:
                if n and float(n) <= 56:
                    add(n + "分贝静音")
            except ValueError:
                pass
        if "电机" in ks and "变频" in vs:
            add("变频")
        if "变频" in ks and vs in ("变频", "是", "支持"):
            add("变频")
        if "面板" in ks and vs and vs not in ("无", "否") and vs not in (
                "钣金", "金属", "塑料", "玻璃", "PCM", "彩涂板", "不锈钢"):  # 材质词不是卖点（2026-10-22 钣金实锤）
            add(vs)
        if "烘干" in ks and vs not in ("不支持", "无", "否"):
            add("洗烘一体")
        # 洗衣机/洗烘机 kg 容量（key 带 (kg) 或值带 kg，洗涤/烘干/脱水容量一律按公斤算）：
        # 只出一次「N公斤大容量」（洗涤容量优先，其次最大值），绝不当 L（XQG110 实锤）
        if ("容量" in ks and ("kg" in ks.lower() or "kg" in vs.lower())) \
                or re.search(r"(洗涤|烘干|脱水|洗衣)容量", ks):
            # 2026-11-23 双筒口径：上筒4kg+下筒8kg 相加=12，剥数字会拼成 48（C8U12G3 实锤）
            # 值不带 kg 单位（key=洗涤容量(kg)，值=11）时退回首数
            _kn = _kg_cap(vs)
            if _kn is None and "kg" not in vs.lower():
                _m2 = re.search(r"\d+(?:\.\d+)?", vs)
                _kn = float(_m2.group(0)) if _m2 else None
            if _kn:
                _kg["wash" if "洗涤" in ks or "洗衣" in ks else "max"] = \
                    max(_kg.get("wash" if "洗涤" in ks or "洗衣" in ks else "max", 0),
                        int(_kn))
            continue   # kg 容量不再走下面的容积/L 判定（洗烘一体/烘干方式已在上面 add 过）
        # 洗碗机/容量类（CWY15 实锤：底部只剩「大容量」一个词）；容量单位 件/套
        if ("套" in vs or "件" in vs) and ("容量" in ks or "套数" in ks or "容积" in ks):
            # 2026-11-22 CWC16-B07BK 实锤：「装载容量 8套/每抽屉」每抽屉口径
            # 不进胶囊（双子抽屉 8×2=16，跟标题 16套 打架）——改用品名整机 N套
            if "每抽屉" in vs:
                _tm2 = re.search(r"(\d{1,2})套", str(info.get("title") or ""))
                if _tm2:
                    add(_tm2.group(1) + "套大容量")
            else:
                n = re.sub(r"[^0-9]", "", vs)
                if n:
                    add(n + "套大容量")
        elif "容积" in ks or ("容量" in ks and ("L" in vs or "升" in vs)):
            n = re.sub(r"[^0-9]", "", vs)
            if n:
                add(n + "L大容量")
        if ("除菌" in ks or "消毒" in ks or "杀菌" in ks) and vs not in ("无", "否", "不支持"):
            add("除菌消毒")
        if "干燥方式" in ks and vs and vs not in ("无", "否", "不支持"):
            add(str(vs).replace("式", "")[:6])  # 智能开门速干
        if ("安装" in ks or "产品类型" in ks) and "嵌" in vs:
            add("嵌入式")
        if ("洗涤方式" in ks or "烘干方式" in ks or "干燥方式" in ks) and vs and vs not in ("无", "否", "不支持"):
            add(str(vs).replace("式", "")[:6])
    if _kg:
        _n = _kg.get("wash") or _kg.get("max")
        if _n:
            _s = "%d公斤大容量" % _n
            if _s not in out:
                out[:] = ([_s] + out)[:4]   # 公斤容量排最前（首要卖点），上限 4 不丢
    return " · ".join(out) if out else (pei_core.core_feature(info) or "")


def _payload_row(model):
    """payload rows 里找本型号的行（用户自己的价格表数据）：b=品牌 n=货源名称 mo/c=型号。"""
    try:
        import payload as _pl
        nm = norm_model(model) or model
        for r in (_pl.get_payload().get("rows") or []):
            if norm_model(str(r.get("mo") or r.get("c") or "")) == nm:
                return r
    except Exception:
        pass
    return None


def _split_name(name, model):
    """货源名称 → (line1, line2)：按语义断点切，型号永远在 line2 尾部。
    2026-10-24 用户令：胶囊拆分必须读得顺，禁止 len//2 腰斩（「一级直|冷三门」实锤）——
    优先在品类词后切（海尔冰箱 | 一级直冷…），没有品类词在门体/制冷方式词前切，
    最后才是数字规格前。渲染层再把型号拆成单独一颗（_render_img1）。"""
    name = re.sub(r"\s+", "", name or "")
    if not name or not model or not name.endswith(model) or len(name) <= len(model):
        return None
    body = name[:-len(model)]
    cut = None
    for kw in ("冰箱", "冷柜", "冰柜", "洗衣机", "干衣机", "空调", "热水器", "净水器",
               "油烟机", "灶具", "洗碗机", "微波炉", "烤箱", "电视", "酒柜", "消毒柜",
               "投影仪", "电风扇", "饮水机", "取暖器", "电暖器"):
        i = body.find(kw)
        if i >= 0:
            # 品类词后面还有字 → 在品类词后切；品类词正好收尾 → 在品类词前切
            # （统帅智能投影仪LTR1 → 统帅智能 | 投影仪LTR1，原例口径）
            cut = i + len(kw) if i + len(kw) < len(body) else i
            break
    if cut is None:
        m = re.search(r"(单门|双门|两门|三门|四门|多门|十字门|对开门|直冷|风冷|变频|定频)", body)
        if m and m.start() > 0:
            cut = m.start()
    if cut is None:
        m = re.search(r"\d", body)
        if m and m.start() >= 2:
            cut = m.start()
    if cut is None or cut < 2:
        return None
    line1, line2 = body[:cut], body[cut:]
    # 欣盛名把自家系列码直接拼在型号前（15套亚式29B+CWY15-29BKU1，实锤），
    # 尾部一段 ≤4 位纯字母数字码且前面是中文的，看着像型号一部分，剥掉
    m2 = re.search(r"([A-Za-z0-9]{1,4})$", line2)
    if m2 and line2[:m2.start()] and re.search(r"[\u4e00-\u9fff]$", line2[:m2.start()]):
        line2 = line2[:m2.start()]
    return line1, line2 + model


def _build_cfg(info, prod_size_ok=True, mdir=None, ai_dims=None, log=None):
    model = (info.get("model") or "").strip()
    # 用户令（2026-10-21）：首图胶囊必须取自软件「货源名称」字段，不许自由发挥
    row = _payload_row(model)
    if row and row.get("b"):
        info["brand"] = str(row["b"]).strip()
    brand = (info.get("brand") or "海尔").strip()
    cat = pei_core.cat_name(info) or ""
    # 2026-12-04 品类整改第一步：从标题/品名/参数/说明书要点里认具体品类
    # （电磁灶/燃气灶/洗碗机…）——认出来就把「厨电」大类升级成具体类型，
    # line1/品类词/文案链全跟着换真类型，AI 不再自己瞎猜。
    _man_txt = "；".join(str(x) for x in (info.get("manual") or []) if str(x).strip())
    # 型号级人工核实品类优先（2026-12-04）：抓取源标错品类时不再靠 detect 猜——
    # CS34B2U1 云端源头标「燃气灶」实锤，known_type 命中直接压过一切自动探测
    _type = known_type(model) or detect_type(info.get("title"), info.get("pname"), _man_txt,
                        "；".join("%s:%s" % (k, v) for k, v in (info.get("props") or [])))
    if _type and cat in ("", "厨电", "电器", "家电"):
        cat = _type
    elif _type and _type != cat and (len(_type) > len(cat)):
        cat = _type
    cap = pei_core.capacity_str(info) or ""
    # 2026-12-04 品类整改第二步：容量词只在带容量口径的品类上挂——电磁灶/灶具
    # 压根没有 34L 这种容量（CS34B2U1 被欣盛图读参灌了别家 34L 实锤），一律不进标题
    _CAP_TYPES = ("冰箱", "冷柜", "酒柜", "洗衣机", "干衣机", "洗碗机", "电热水器",
                  "燃气热水器", "热水器", "微波炉", "烤箱", "净水器")
    if cap and _type and not any(t in _type for t in _CAP_TYPES) and not any(
            t in cat for t in _CAP_TYPES):
        cap = ""
    # 2026-11-22 CWC16-B07BK 实锤：品名/标题的 N套 = 整机总量口径（自家价格表），
    # 优先于参数「装载容量 8套/每抽屉」（双子抽屉 8×2=16）——标题容量跟整机口径一致
    _tcm = re.search(r"(\d{1,2})套", str(info.get("title") or ""))
    if _tcm and ("洗碗机" in cat or "洗碗" in str(info.get("cat") or "")):
        cap = _tcm.group(1) + "套"
    elif not cap and _tcm and "洗碗" in str(info.get("title") or ""):
        cap = _tcm.group(1) + "套"
    # 2026-11-22 CWC16-B07BK 实锤：洗碗机参数表没容量键时，自家品名「…16套双子抽屉…」
    # 就带容量——标题四要素（品牌+品类+容量+型号+全新）不能缺容量
    if not cap and ("洗碗机" in cat or "洗碗" in str(info.get("cat") or "")):
        _cm = re.search(r"(\d{1,2})套", str(info.get("title") or ""))
        if _cm:
            cap = _cm.group(1) + "套"
    feat = (pei_core.core_feature(info) or "") if (info.get("props") or []) else ""
    tw = pei_core.type_word(info) or ""
    brand_en = {"海尔": "HAIER", "卡萨帝": "CASARTE", "统帅": "LEADER", "Leader": "LEADER"}.get(brand, brand.upper())
    line1 = (brand + cat + cap) or (brand + cat)
    line2 = ((feat + tw) if feat else tw) + model
    if not line2.strip(model):
        line2 = model
    pd = pei_core.prop_dict(info.get("props") or [])
    # 胶囊 = 货源名称原话拆两段（用户令：不许自由发挥）
    if row:
        split = _split_name(str(row.get("n") or ""), model)
        if split:
            line1, line2 = split
    # 2026-11-22 CWC16-B07BK 实锤：爬虫按大小猜的 宽度/高度/深度 行（宽821实为高）
    # 跟官方「整机外形尺寸(宽x深x高)」行同卡打架——带标签行在场时猜序行不进参数卡
    _labeled_in = any("外形尺寸" in str(k) and "宽" in str(k) and "高" in str(k)
                      for k, _ in (info.get("props") or []))
    # 2026-11-24 用户令「文案里要有能效等级」：核心卖点键先挑出来排最前（能效/变频/
    # 风冷/压缩机/气候…），其余按原序补——收进 _curate_param_rows 统一精选。
    # 2026-11-25 用户令「参数卡全是尺寸有点过分」：W1/D1/H1 预留口径一票否决，
    # 真参数（容量/噪音/功率/水压…）优先，W/D/H 三围殿后，电压/频率凑数垫底。
    _pool = []
    for k, v in (info.get("props") or []):
        ks, vs = str(k), str(v)
        if not vs or any(x in ks for x in _SKIP_KEYS):
            continue
        if _labeled_in and ks in ("宽度", "高度", "深度", "宽", "高", "深"):
            continue
        _pool.append((ks, vs))
    # 2026-12-04 品类整改第三步：跨品类脏参数一票过滤（CS34B2U1 参数池被灌进
    # 别家 34L/额定功率700W 实锤）——键值里带其它家电类型词的行整行不进池
    if _type:
        _pool = [(k, v) for k, v in _pool
                 if not any(w in (k + v) for w in type_conflict_words(k + v, _type))]
    rows = _curate_param_rows(_pool, 8)
    # 尺寸：参数没有时查多方核实过的已知库（360WDCL=宽630×高1905×深680，ZOL/太平洋/天马三源一致）；
    # 都没有就不标数字——瞎标 (500,800,500) 是造假（2026-10-22 自查砍掉）
    dims = _parse_dims(pd) or _KNOWN_DIMS.get(model) or _KNOWN_DIMS.get(norm_model(model) or "")
    # 官方尺寸图在场时的口径（2026-10-26）：AI 从图上读出的数字最权威；
    # AI 没读出就 dims=None 不印数字（参数表数字跟官方图打架 = 图文矛盾，ES60H-Q3 实锤）
    # 2026-11-22 CWC16-B07BK 例外收口：props 里有「尺寸(宽x深x高)」带顺序标签的
    # 官方表格行（SUMEBookMap 技术参数页）时表格数字最权威——AI 读图有方位歧义
    # （正视图/侧视图数字张冠李戴，宽599 读成宽616 实锤），标签对号入座零歧义。
    _si_chk = os.path.join(mdir, "sizeimg.jpg") if mdir else None
    _have_si = bool(_si_chk and os.path.isfile(_si_chk))
    _labeled_dims = bool(dims) and any(
        ("尺寸" in str(k) or "外形" in str(k)) and "宽" in str(k) and "高" in str(k)
        and ("深" in str(k) or "厚" in str(k))
        for k in pd)
    if _labeled_dims:
        pass
    elif ai_dims:
        dims = list(ai_dims)
    elif _have_si and list(dims or ()) != list(
            _KNOWN_DIMS.get(model) or _KNOWN_DIMS.get(norm_model(model) or "") or ()):
        # 官方尺寸图在场时 AI 读数才权威（ES60H-Q3 图文矛盾实锤）——但 KNOWN_DIMS
        # 是人工多方核实的库值（CS34B2U1=太平洋 760×450×83 实锤），图上没标高时
        # 不许把它清成 None（2026-12-04 尺寸铁律：宽高深三格必须有真数）
        # 2026-12-08 聚水潭链实锤：jsh 档案无标签「尺寸mm:760*450*83」被按大小猜成
        # (宽450,高760,深83)，≠库值 → 这里原样清 None → 三格全空、pill 只剩挖孔单条。
        # 库里有核实值就用库值顶上（它本来就是多方核实的权威），没库才维持清 None。
        _kdq = _KNOWN_DIMS.get(model) or _KNOWN_DIMS.get(norm_model(model) or "")
        dims = list(_kdq) if _kdq else None
    # 2026-12-04 半截尺寸补全（CS34B2U1 铁律实锤：AI 从官方尺寸图只读出宽 760/
    # 深 450 两数，图上没标高——KNOWN_DIMS 多方核实的完整三数（太平洋产品库
    # 760×450×83）在逐位不冲突时补齐缺位；宽深对不上绝不覆盖来源真数。
    # 缺位口径：元素不足 3 个，或任一位是 0/None——_ocr_dims3 品尺寸行两数返回
    # (宽, 0, 深)，个数满 3 但高位是 0，必须按值判缺位）
    if dims:
        try:
            _dl = list(dims)[:3]
            _has_gap = len(_dl) < 3 or any(
                (x is None) or (not str(x).strip()) or (not float(x))
                for x in _dl)
            if _has_gap:
                _kd = _KNOWN_DIMS.get(model) or _KNOWN_DIMS.get(norm_model(model) or "")
                if _kd:
                    _dp3 = []
                    for _x in _dl:
                        _dp3.append(int(round(float(_x))) if _x is not None and str(_x).strip() and float(_x) else 0)
                    while len(_dp3) < 3:
                        _dp3.append(0)
                    _kd3 = [int(round(float(x))) for x in list(_kd)[:3]]
                    if ((_dp3[0] in (0, _kd3[0])) and (_dp3[1] in (0, _kd3[1]))
                            and (_dp3[2] in (0, _kd3[2]))):
                        dims = tuple(_kd3)
        except Exception:
            pass
    if cap and cap[0].isdigit():
        capn = re.sub(r"[^0-9.]", "", cap.split("kg")[0] if "kg" in cap else cap)
    else:
        capn = ""
    # 2026-12-03 CS34B2U1 实锤：灶具只有「品尺寸 760mm*450mm」两数（宽×深，高缺）
    # ——pills 只印有数的位（缺位印「以实物为准」），绝不印 0；cfg.dims 不完整就
    # 留 None（文案真三围/东星斑三格都不吃半截值，各自走以实物为准）。
    _dims_full = False
    _d3n = []
    if dims:
        try:
            _d3n = [int(round(float(x))) if str(x).strip() and float(x) else 0
                    for x in list(dims)[:3]]
        except Exception:
            _d3n = []
        while len(_d3n) < 3:
            _d3n.append(0)
        if _d3n[0] and _d3n[1] and _d3n[2]:
            size_pills = ["%s × %s mm" % (_d3n[0], _d3n[1]), "深 %s mm" % _d3n[2]]
            _dims_full = True
        elif _d3n[0] or _d3n[1] or _d3n[2]:
            _ps = []
            if _d3n[0]:
                _ps.append("宽 %d mm" % _d3n[0])
            if _d3n[1]:
                _ps.append("高 %d mm" % _d3n[1])
            if _d3n[2]:
                _ps.append("深 %d mm" % _d3n[2])
            _ps.append("以实物为准")
            size_pills = _ps[:2]
            _dims_full = True
        else:
            size_pills = []
    else:
        size_pills = []
    # 2026-12-04 用户铁律「每个型号的尺寸图都要有宽高深」：三格胶囊永远渲染。
    # 官方只发布部分三围时（CS34B2U1 实锤：只有 760×450，高全网无官方数）——
    # dims_partial 缺位记 None，渲染层数字格照印、缺位格印「以实物为准」；
    # 绝不编数（瞎标是造假，2026-10-22 自查砍掉过），也绝不出空白卡。
    _dims_p = None
    if _d3n and (_d3n[0] or _d3n[1] or _d3n[2]):
        _dims_p = [(x if x else None) for x in _d3n[:3]]
        while len(_dims_p) < 3:
            _dims_p.append(None)
    # 最小开孔尺寸（嵌入式机型装机最关心的数字，2026-11-21 CWC8 实锤）：img4 底部一并印上
    # 键名常带后缀（「最小开孔尺寸(宽*深*高mm)」实锤）→ 子串匹配
    hole_dims = ""
    for _hk in ("最小开孔", "开孔尺寸", "挖孔尺寸", "开口尺寸"):
        for _pk, _pv in pd.items():
            if _hk in str(_pk) and str(_pv).strip():
                hole_dims = str(_pv).strip()
                break
        if hole_dims:
            break
    if not size_pills:
        # 灶具式两段尺寸（2026-10-29 用户实锤 JZT-QHA7BE9 官网有 台面730*420/挖孔650*350
        # 却被报「缺尺寸」）：没有三段式外形尺寸时，拿台面/挖孔真数据当尺寸药丸，绝不空卡
        for _sk, _lab in (("台面尺寸", "台面"), ("挖孔尺寸", "挖孔"), ("开孔尺寸", "挖孔")):
            _sv = str(pd.get(_sk) or "").strip()
            if _sv:
                size_pills.append("%s %s" % (_lab, re.sub(r"[^0-9*×.]", "", _sv).replace("*", " × ") + (" mm" if re.search(r"\d", _sv) else "")))
    sp = [str(x).strip() for x in pei_core.sellpoints(info) if str(x).strip()]
    # 2026-11-27 用户令「参数卖点全部合并成一份给AI」：info["selling"]（说明书要点/
    # 联网搜参 selling）与参数提炼卖点并集去重，全喂 _ai_kk_copy
    _sp_extra = [str(x).strip() for x in (info.get("selling") or []) if str(x).strip()]
    for _sx in _sp_extra:
        if _sx not in sp:
            sp.append(_sx)
    # 卖点硬货化（2026-10-23 用户拍板样板口径）：img3 格子与文案区共用同一来源
    hard = _hard_points(info, pd, sp)
    # 2026-11-26 用户令「所有的型号，每次抓取下的所有数据全部给AI，让他写两份卖点
    # 不能一样的」：科科份=这里的 _ai_kk_copy（买家利益种草体，抓完数据每次真跑）；
    # 东星斑份=copywriter kind=l 参数干货体（已有 AI 链）。AI 份优先、失败回退
    # hard 模板链（绝不挡出货）；hard 保留作补位池。
    _ai = _ai_kk_copy(model, brand, cat, cap, dims, pd, info, sp, log)
    _ai_pts = [str(x).strip().replace("dB(A)", "分贝").replace("dB", "分贝")
               for x in ((_ai or {}).get("points") or []) if str(x).strip()]
    _ai_tts = [str(x).strip() for x in ((_ai or {}).get("titles") or []) if str(x).strip()]
    # 2026-11-26 用户令「参数图也让AI挑主要的参数优化了再去生成图，但参数一定要是对的」：
    # AI 挑选+原值校验通过的 rows 直接当参数卡行（已在 _ai_kk_copy 里逐条对原池硬校验），
    # 校验不过/不足 5 条回退上面 _curate_param_rows 规则精选——参数真实性永远有兜底。
    if (_ai or {}).get("rows"):
        rows = [(str(a), str(b)) for a, b in _ai["rows"]]
    def _cut12(s):
        # 显示宽度截断（ASCII=半格）：nm[:12] 按字符数切会把「595*500*598mm」
        # 腰斩成「…598m」（2026-11-27 ZQD 实锤）——数字串按宽度切完整保留
        _w, _out = 0, []
        for _ch in s:
            _cw = 0.5 if ord(_ch) < 128 else 1.0
            if _w + _cw > 12:
                break
            _out.append(_ch)
            _w += _cw
        return "".join(_out)
    cells = []
    for i, s in enumerate((_ai_pts or hard)[:6]):
        s = str(s).strip()
        if "，" in s:
            nm, dsc = s.split("，", 1)
        elif "," in s:
            nm, dsc = s.split(",", 1)
        else:
            nm, dsc = s, s
        cells.append(("%02d" % (i + 1), _cut12(nm), dsc))
    fpills = []
    for k, v in (info.get("props") or []):
        vs, ks = str(v).strip(), str(k)
        if (vs in ("支持", "是", "有", "具备", "yes", "Yes") and ks not in fpills
                and len(ks) <= 10 and "尺寸" not in ks and "颜色" not in ks):
            # 键名是问题式（是否可壁挂/是否配备底座）→ 剥掉「是否」变成肯定短词
            pill = re.sub(r"^是否", "", ks).strip()
            if pill and pill not in fpills:
                fpills.append(pill)
        if len(fpills) >= 8:
            break
    if len(fpills) < 6:
        # 「支持」型参数不满 6 颗：卖点短句名（"风冷无霜，免手动除霜"→风冷无霜）+ 参数短词补位，
        # 绝不让「同时支持」空着或只挂一两颗（2026-10-21/22 用户两连实锤）
        for s_ in (sp or [])[:8]:
            nm = re.split(r"[，,]", str(s_))[0].strip()
            nm = re.sub(r"(动力|功能|设计)$", "", nm)
            # 说明书「安装注意事项」长句碎片不许进 pills（2026-11-27 KF70 实锤
            # 「热水器安装时」上卡）：含警告/安装/电路类词的一律不要
            if re.search(r"安装|注意|必须|禁止|严禁|电源|插座|断路|线路|漏电", nm):
                continue
            if 2 <= len(nm) <= 7 and nm not in fpills:
                fpills.append(nm)
            if len(fpills) >= 6:
                break
        for x in _short_feats(pd, info).split(" · "):
            x = x.strip()
            if x and x not in fpills and len(fpills) < 6:
                fpills.append(x)
    # 2026-11-26：科科标题=AI 份优先（用户令「标题一条就行」≥1 条才用），不足回退 _kit_titles 模板链
    titles = _ai_tts if len(_ai_tts) >= 1 else _kit_titles(brand, model, pd, info, sp)[:1]
    # 2026-12-01 用户令「三个标题一定要有品牌，型号」：科科标题出口硬闸——
    # 缺型号全码毙、缺品牌补开头；全被毙回退 _kit_titles 规则链（四要素自带品牌型号）
    try:
        import copywriter as _cwfix
        _fixed = _cwfix._fix_titles(titles, str(brand or '').strip(), model, log=log, tag='[科科]')
        if _fixed:
            titles = _fixed
        elif titles:
            titles = _kit_titles(brand, model, pd, info, sp)[:1]
    except Exception:
        pass
    # 文案区卖点 = AI 科科份优先，AI 挂了回退硬货模板行（2026-10-23 用户拍板样板口径）；
    # 2026-10-26 卖点图扩卡：上限 4→6（写文案是独立管线不读这里，不受影响）
    if len(_ai_pts) >= 4:
        points = _ai_pts
    else:
        # 回退硬货模板行同过品类矛盾闸（2026-12-03）：老脏池派生的行一样会踩
        _lban_fb = _cat_line_ban_re(model)
        points = [s.replace("dB(A)", "分贝").replace("dB", "分贝")
                  for s in hard if not (_lban_fb and _lban_fb.search(s))]
    # 2026-10-26 实锤坑：官网原始型号常带后缀（ES60H-Q3白），norm_model 不剥「白」，
    # model_dir(model) 会指到 kitset/ES60H-Q3白/ 而 generate 实际用归一化目录
    # kitset/ES60H-Q3/ —— sizeimg.jpg 明明落了盘这里却 isfile=False，img4 永远退化手绘。
    # 改为 generate 直传 mdir（同一次调用里落盘和读取必须同一目录）。
    _si = os.path.join(mdir, "sizeimg.jpg") if mdir else os.path.join(model_dir(model), "sizeimg.jpg")
    # 官网没抓到官方尺寸图时，用中关村的拼接/兜底尺寸图顶上（2026-11-16 用户令：
    # 中关村都有尺寸图了蓝底还画手绘线稿说不通）。复制成 sizeimg.jpg，一次落盘永久生效。
    if not os.path.isfile(_si) and mdir:
        _zs = os.path.join(mdir, "中关村", "zol_size.jpg")
        if os.path.isfile(_zs):
            if _clean_sizeimg(_zs, _si) and log:
                log("尺寸图：官网没有，用中关村拼接图顶上（已清洗掉源图自带标题/说明）")
        if not os.path.isfile(_si):
            # 官网编号图里补捞尺寸线稿（2026-11-17 LF4-519WDS9U1 实锤）
            _rescue_sizeimg_official(mdir, dims, log)
    cfg = {
        "brand": brand, "brand_en": brand_en, "model": model, "cat": cat, "cap": cap,
        "series": (brand + cat) or brand,
        "line1": line1, "line2": line2,
        "features_line": _short_feats(pd, info),
        "params_rows": rows,
        "size_label": "尺寸（宽×高×深）",
        "size_pills": size_pills,
        "dims": list(_d3n) if _dims_full else None,
        # 2026-12-04 尺寸铁律：部分三围也记下来（缺位 None），尺寸图三格永远渲染
        "dims_partial": _dims_p,
        "cells": cells,
        # 2026-11-26 AI 科科份标记：重渲染（缓存命中）看到它就直接沿用快照
        # titles/points，不让本地 hard 重算把 AI 写的卖点顶掉
        "points_ai": 1 if len(_ai_pts) >= 4 else 0,
        "feat_label": "同时支持",
        "feature_pills": fpills,
        "hole_dims": hole_dims,
        "sizeimg": _si if os.path.isfile(_si) else None,
        "url": info.get("url") or "",
    }
    # 售后多版本（2026-11-11 用户令「售后的可以搞多个版本，你先写我来挑好了再上传」）：
    # 出 4 版可选，面板上点选；aftersale 仍存第 1 版（老面板/参数对照兼容不炸）。
    # 成色口径 2026-11-11 用户令：一律「全新机」，不再写「全新未拆封」。
    aftersales = [
        "全新机，%s全国联保。\n支持到货验货，破损可拒收。\n看中了就联系我，聊得来价格好商量。" % brand,
        "%s官方正品，全新机，全国联保。\n品质保证，放心购买，售后无忧。" % brand,
        "全新机，%s全国联保。\n支持专业送货安装，当地有师傅上门。" % brand,
        "全新机，%s全国联保，支持验货。\n满意再确认，售后有保障。" % brand,
    ]
    aftersale = aftersales[0]
    return cfg, titles, points, aftersale, aftersales


def _load_pub_info(model):
    """pubwork 素材库 info（props/brand/url），对账重出用；取不到返回 None。"""
    try:
        import pubwork as _pw
        return _pw.load_info(model)
    except Exception:
        return None


def load_kinfo(model):
    """kitset 权威参数副本（kitset/<型号>/info.json，2026-10-29 聚光独立体系）。
    蓝底抓的真参数落这份，聚光读这份——不依赖写文案目录。取不到返回 None。"""
    try:
        p = os.path.join(model_dir(model), "info.json")
        if os.path.isfile(p):
            with io.open(p, encoding="utf-8") as f:
                info = json.load(f)
            if isinstance(info, dict):
                info["dir"] = model_dir(model)
                return info
    except Exception:
        pass
    return None


def _link_or_copy(src, dst):
    """硬链接（同盘零空间，源删除数据不丢）；跨盘/权限失败降级拷贝。幂等。"""
    if not os.path.isfile(src) or os.path.isfile(dst):
        return os.path.isfile(dst)
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
    except Exception:
        pass
    try:
        os.link(src, dst)
        return True
    except Exception:
        try:
            import shutil
            shutil.copy2(src, dst)
            return os.path.isfile(dst)
        except Exception:
            return False


def ensure_data(model, log=None):
    """聚光独立体系数据保障（2026-10-29 用户令「聚光路径跟着蓝底来，不跟写文案一起」）：
    kitset/<型号>/ 缺参数/抓取图/AI缓存/旧聚光成品时，从写文案目录 peiwork/<型号>/
    一次性搬入（硬链接，写文案侧一字不动；此后聚光只依赖 kitset）。
    幂等，可反复调；搬不进也不阻塞——聚光后续有自己的抓取兜底。"""
    log = log or (lambda s: None)
    n = 0
    try:
        import pubwork as _pw
        kd = model_dir(model)
        os.makedirs(kd, exist_ok=True)
        pdirs = []
        for nm in dict.fromkeys([norm_model(model) or model, _pw._safe(model)]):
            pd = os.path.join(_pw.sroot(), nm)
            if os.path.isdir(pd) and os.path.abspath(pd) != os.path.abspath(kd):
                pdirs.append(pd)
        for pd in pdirs:
            # ① 参数 + AI 缓存（info.json 一份进根，一份硬链进 官网\——同 inode 内容永远同步）
            _link_or_copy(os.path.join(pd, "info.json"), os.path.join(kd, "info.json")) and \
                _link_or_copy(os.path.join(pd, "info.json"), os.path.join(kd, "官网", "info.json"))
            for fn in ("_ai_pick_v6.json", "_ai_pick_v5.json", "_ai_pick_v4.json",
                       "_ai_pick.json", "_ai_read_v2.json"):
                if _link_or_copy(os.path.join(pd, fn), os.path.join(kd, "官网", fn)):
                    n += 1
            # ② 抓取图：peiwork 根 + 官网/ 子目录 → kitset/<型号>/官网/
            for sub in ("", "官网"):
                sd = os.path.join(pd, sub) if sub else pd
                for p in sorted(glob.glob(os.path.join(sd, "*.png")) +
                                glob.glob(os.path.join(sd, "*.jpg"))):
                    if os.path.isfile(p) and _link_or_copy(p, os.path.join(kd, "官网", os.path.basename(p))):
                        n += 1
            # ③ AI 背景不入伙（2026-11-17 用户令「AI背景全部型号都不要」：那是聚光
            #    内部工作缓存，拷进 官网\ 只会污染目录，已存量全删，这里不再拷）
            # ④ 旧聚光成品一次性入伙（迁移存量，不重跑；2026-10-31 起文件夹叫「聚光」）
            for _spnm in (SPOT_SUB, "AI6张_聚光"):
                sp = os.path.join(pd, _spnm)
                if not os.path.isdir(sp):
                    continue
                for p in glob.glob(os.path.join(sp, "*")):
                    if os.path.isfile(p) and _link_or_copy(p, os.path.join(kd, SPOT_SUB, os.path.basename(p))):
                        n += 1
        if n:
            log("聚光数据入伙：%d 个文件 → kitset\\%s（硬链接，写文案目录不动）" % (n, os.path.basename(kd)))
    except Exception as e:
        log("聚光数据搬入失败（不阻塞，后面还有抓取兜底）：%r" % (e,))
    return n


def fetch_candidates(model, log=None):
    """只抓图不渲染（2026-11-03 用户令「官网按键看的是我的机型，不是开官网」）：
    卡片「官网」按钮打开本型号抓取图库（extras.candidates 同一份数据）；
    一次都没抓过的型号现场跑一遍抓取链（爬虫→官网三站→欣盛→中关村兜底），
    图落 官网/欣盛/中关村/其他 子文件夹，顺带把 product.png 选出来（AI 选图同款）。
    返回 True=有图可看 / False=全网没抓到。"""
    log = log or (lambda s: None)
    mdir = model_dir(model)
    for sub in _SRC_TAG_DIRS:
        d = os.path.join(mdir, sub)
        if os.path.isdir(d):
            try:
                if any(f.lower().endswith((".jpg", ".jpeg", ".png")) for f in os.listdir(d)):
                    return True
            except Exception:
                pass
    info, img_urls = _gather_info(model, log)
    if not img_urls:
        return False
    # 2026-11-26 用户令「AI选图跟代码选图全部删除」：抓图全落盘+清单落盘，不选图
    _cand_collect(model, img_urls, mdir, log,
                  page_url=(info or {}).get("url") or None,
                  kind=(info or {}).get("kind") or (info or {}).get("cat") or "")
    return True


def spot_dir(model):
    """聚光四件套产物目录 = kitset/<型号>/聚光（2026-10-29 起跟蓝底同家；
    2026-10-31 用户令：文件夹名去「AI6张_」前缀，就叫「聚光」）。"""
    return os.path.join(model_dir(model), SPOT_SUB)


def _spot_out_dir(model):
    """聚光四件套产物目录（kitset/<型号>/聚光），norm 与 _safe 两种命名都试。
    旧 peiwork/<型号>/AI6张_聚光 由 ensure_data 硬链入伙后这里只认 kitset。"""
    try:
        for nm in dict.fromkeys([norm_model(model) or model, model]):
            d = os.path.join(kit_root(), nm, SPOT_SUB)
            if os.path.isdir(d):
                return d
        return os.path.join(model_dir(model), SPOT_SUB)
    except Exception:
        return ""


def sync_blue4_size(model, info, log=None):
    """蓝底 img_4 时间线对账：官方尺寸图比蓝底成品后到（聚光/ZOL 链路抓到的）时，
    蓝底参数图还是手绘旧版——按 mtime 自动重出（XQS100-BZ60E/CXW-258-C2910 实锤：
    「官网有的必须用官网的」必须贯穿两套成品，重跑一遍不该靠用户撞）。幂等：
    无成品/无官方图/官方图不比成品新，一律不动。"""
    log = log or (lambda s: None)
    try:
        kd = model_dir(model)
        si = os.path.join(kd, "sizeimg.jpg")
        b4 = os.path.join(kd, BLUE_SUB, "img_4.jpg")   # 蓝底四张住 蓝底\（2026-10-31 目录重组）
        prod = os.path.join(kd, "product.png")
        if not (os.path.isfile(si) and os.path.isfile(b4) and os.path.isfile(prod)):
            return
        if os.path.getmtime(si) <= os.path.getmtime(b4) + 2:
            return
        info = info if (info and (info.get("props") or [])) else _load_pub_info(model)
        if not (info and (info.get("props") or [])):
            return
        ai_dims = _ocr_dims3(si, log)   # 2026-11-24：本地 OCR，别再为两个数字问一次视觉 AI
        cfg = _build_cfg(info, mdir=kd, ai_dims=ai_dims, log=log)[0]   # 2026-11-11 修：_build_cfg 返回 5 元组，取 cfg（原来整包传给 _render_img4 必炸、被 except 吞成静默不重出）
        _render_img4(cfg, b4, prod)
        log("官方尺寸图后到，蓝底参数图已自动重出（img_4 换官方图版）")
    except Exception as e:
        log("蓝底参数图对账失败：%r" % (e,))


def sync_spot_size(model, info, log=None):
    """聚光尺寸图时间线对账：蓝底后抓到官方尺寸图时，聚光四件套可能早已按手绘
    落盘（XQS100-BZ60E/EB100Z35Pro2 实锤）——mtime 判定自动重出第 4 张。
    img_size 模块默认配色即聚光风（_spot_bg 程序绘制不依赖 AI 背景），单图直出无差。"""
    log = log or (lambda s: None)
    try:
        kd = model_dir(model)
        si = os.path.join(kd, "sizeimg.jpg")
        out = _spot_out_dir(model)
        dst = os.path.join(out, "5_尺寸图.jpg") if out else ""
        if not (dst and os.path.isfile(dst) and os.path.isfile(si)):
            return
        if os.path.getmtime(si) <= os.path.getmtime(dst) + 2:
            return
        info = info if (info and (info.get("props") or [])) else _load_pub_info(model)
        if not (info and (info.get("props") or [])):
            # 2026-11-24 EC8002-MG3U1 实锤：pub 素材库缺档（peiwork 清缓存连带）时
            # info=None 传进 img_size → _build_cfg 炸被 except 吞 → 聚光出空卡
            # （标题+免责文案、无线稿）。退 kitset 权威参数副本（props/brand/url 齐）。
            info = load_kinfo(model)
        import pei_ai9
        pei_ai9.P["brand"] = (info or {}).get("brand") or pei_ai9.P.get("brand") or ""
        pei_ai9.P["model"] = (info or {}).get("model") or model
        # 2026-10-31 修：img_size 里 out / "5_尺寸图.jpg" 要求 Path，传 str 会
        # TypeError("'str' / 'str'")——ES80HD-RC3PLUSA03U1 对账实锤，聚光 5_尺寸图 一直没自动重出
        from pathlib import Path as _Path
        pei_ai9.img_size(info, None, _Path(out))
        log("官方尺寸图后到，聚光尺寸图已自动重出（5_尺寸图 换官方图版）")
    except Exception as e:
        log("聚光尺寸图对账失败：%r" % (e,))


@serialized
def _rerender_cached(model, mdir, old, log):
    """用已抓好的 set.json 快照重渲染蓝底四张（2026-11-13 用户令「重新生成别重新抓」）。
    抓取产物（product.png / sizeimg.jpg / 官网图）都在盘上，只重跑渲染 + AI 复检，
    不走网络。set.json 或 product.png 缺料时调用方回退完整抓取链。"""
    cfg = old.get("cfg") or {}
    # 2026-11-25 用户令「参数卡全是尺寸有点过分」：快照 params_rows 是旧口径
    # （W1/D1/H1 预留行占卡、真参数挤不进）时，并上 info.json 真参数池重新精选——
    # 能效/容量/噪音顶上来，W1/D1/H1 预留行出局；精选结果随 set.json 回写，
    # 下次快照就是新口径。纯本地重排不走网络，不违背「重新生成别重新抓」。
    try:
        _props = [(str(k), str(v)) for k, v in ((load_kinfo(model) or {}).get("props") or [])]
        if _props:
            _labeled_in = any("外形尺寸" in k and "宽" in k and "高" in k for k, _ in _props)
            _pool = [(k, v) for k, v in _props
                     if v.strip() and not any(x in k for x in _SKIP_KEYS)
                     and not (_labeled_in and k in ("宽度", "高度", "深度", "宽", "高", "深"))]
            cfg["params_rows"] = _curate_param_rows(
                (cfg.get("params_rows") or []) + _pool, 8)
            if log:
                log("参数卡精选：并入 info.json 真参数池重排（W1/D1/H1 预留行出局）")
        # 尺寸对账（2026-11-25 EC8005-MV5U1 实锤）：快照 dims 可能是历史脏值（说明书
        # 全系表 OCR 串值 765/440/430），info.json 里「外形尺寸(宽*高*深)」带标签参数行
        # 才是正主——拆出的 dims 跟快照不一致时以带标签行为准，随 set.json 回写。
        _pd2 = pei_core.prop_dict([(str(k), str(v)) for k, v in (_props or [])])
        _reg_dims = _parse_dims(_pd2)
        if _reg_dims and all(_reg_dims) and tuple(cfg.get("dims") or ()) != tuple(_reg_dims):
            if log:
                log("尺寸对账：快照 %s ≠ 带标签参数行 %s，以后者为准"
                    % (cfg.get("dims"), tuple(_reg_dims)))
            cfg["dims"] = [int(x) for x in _reg_dims]
            cfg["size_pills"] = ["%d × %d mm" % (_reg_dims[0], _reg_dims[1]),
                                 "深 %d mm" % _reg_dims[2]]
    except Exception:
        pass
    # 用户手工图优先（2026-11-17）：官网/主图.* → product.png，官网/尺寸图*/zol_数字 →
    # sizeimg.jpg。重新生成走快照不重新抓，没有这道用户放的图永远晾着。
    _manual_overrides(mdir, log)
    # 2026-11-26 用户令「AI选图跟代码选图全部删除」：快照重渲不再自动补捞尺寸图
    # （中关村 zol_size 顶上/官网编号图 AI 补捞全砍）——手选覆盖命中即重建，
    # 缺尺寸图 → need_pick 交选图面板人工点选，不再自作主张。
    _si = os.path.join(mdir, "sizeimg.jpg")
    if not (cfg.get("sizeimg") and os.path.isfile(cfg["sizeimg"])):
        if os.path.isfile(_si):
            cfg["sizeimg"] = _si   # 末尾 res["cfg"]=cfg 会随 set.json 落盘回写
        elif cfg.get("model"):
            return {"ok": True, "need_pick": True, "model": cfg.get("model"),
                    "missing": ["尺寸图"],
                    "msg": "重出需要尺寸图——在选图面板点选一张，或点「没尺寸图？自动画」"}
    # 尺寸数字补账：旧快照 dims/size_pills 是空的 → img_2 只能写「以实物为准」、
    # img_4 底部没有宽高深（聚光却有，两版不对齐，2026-11-16 用户实锤）。
    # 2026-11-26：AI 读数字改纯本地 OCR（_ocr_dims3），选图全人工后不再烧视觉额度。
    if cfg.get("sizeimg") and not (cfg.get("dims") and all(cfg.get("dims") or [])):
        try:
            _dims = _ocr_dims3(cfg["sizeimg"], log)
            if _dims and all(_dims):
                cfg["dims"] = [int(x) for x in _dims]
                cfg["size_pills"] = ["%d × %d mm" % (_dims[0], _dims[1]),
                                     "深 %d mm" % _dims[2]]
                if log:
                    log("尺寸数字：本地 OCR 读官方图 %d/%d/%d，参数图与尺寸图底部已补" % tuple(_dims))
        except Exception:
            pass
    titles = old.get("titles") or []
    points = old.get("points") or []
    # 2026-11-26：AI 科科份快照直接沿用——本地 hard 重算只服务模板链旧快照，
    # 绝不把 AI 写的科科卖点顶掉（用户令「每次抓取下的所有数据全部给AI写两份卖点」）
    if not (cfg.get("points_ai") and points):
        # 2026-11-20 用户令「不要有这些什么鬼，全部按参数来写」：重渲染必须按最新话术
        # 模板从参数快照重算卖点——旧快照里的场景套话行（一周食材一次装下/夜里也不吵…）
        # 不许再带出去。纯本地重算（_hard_points + pei_core.sellpoints 都只吃参数），
        # 不走网络，不违背「重新生成别重新抓」。算崩了沿用快照，绝不让重渲染炸掉。
        try:
            _rows = cfg.get("params_rows") or []
            if isinstance(_rows, dict):
                _pairs = [(str(k), str(v)) for k, v in _rows.items()]
            else:
                _pairs = [(str(r[0]), str(r[1])) for r in _rows
                          if isinstance(r, (list, tuple)) and len(r) >= 2]
            _info = {"cat": cfg.get("cat") or "",
                     "title": ((cfg.get("series") or "") + " " + (cfg.get("model") or model)).strip(),
                     "props": _pairs}
            _pd = pei_core.prop_dict(_pairs)
            _sp = [str(x).strip() for x in (pei_core.sellpoints(_info) or []) if str(x).strip()]
            _hard = _hard_points(_info, _pd, _sp)
            if len(_hard) >= 3:
                points = [s.replace("dB(A)", "分贝").replace("dB", "分贝") for s in _hard]
                if log:
                    log("文案区卖点按最新模板重算 %d 条（旧套话行不再复用）" % len(points))
        except Exception as _e:
            if log:
                log("卖点重算失败，沿用快照：%r" % (_e,))
    aftersale = old.get("aftersale") or ""
    aftersales = old.get("aftersales") or ([aftersale] if aftersale else [])
    prod = os.path.join(mdir, "product.png")
    bdir = os.path.join(mdir, BLUE_SUB)
    os.makedirs(bdir, exist_ok=True)
    log("用已抓取的数据重新渲染（不重新抓）…")

    def _p(s):
        try:
            import jobman
            jobman.prog("kitset:" + model, s)
        except Exception:
            pass
    _p("渲染 1/4 主图…")
    _render_img1(cfg, Image.open(prod), os.path.join(bdir, "img_1.jpg"))
    _p("渲染 2/4 参数图…")
    _render_img2(cfg, Image.open(prod), os.path.join(bdir, "img_2.jpg"))
    _p("渲染 3/4 卖点图…")
    _render_img3(cfg, points, os.path.join(bdir, "img_3.jpg"))
    _p("渲染 4/4 尺寸图…")
    _render_img4(cfg, os.path.join(bdir, "img_4.jpg"), prod)
    # 2026-11-27 用户令「AI 选主图 + 成片自检删」：成片复检整体下马，连进度条也不报
    _p("聚光尺寸图对账…")
    try:
        sync_spot_size(model, None, log)
    except Exception:
        pass
    res = {"ok": True, "cached": False, "regen": True,
           "model": cfg.get("model") or model,
           "name": (cfg.get("series") or "") + " " + (cfg.get("model") or ""),
           "titles": titles, "points": points, "aftersale": aftersale, "aftersales": aftersales,
           "params": dict(cfg.get("params_rows") or {}), "src": cfg.get("url") or "",
           "imgs": ["1", "2", "3", "4"]}
    res["cfg"] = cfg
    try:
        apply_water(bdir)
    except Exception as _e:
        log("水印没叠上（不影响出图）：%r" % (_e,))
    try:
        res["blur"] = blur_warn(bdir)
    except Exception:
        res["blur"] = {}
    try:
        with io.open(os.path.join(mdir, "set.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False)
    except Exception:
        pass
    return res


def _pkey(k):
    # 跨源键名归一（2026-11-24 引入口径）：剥括号段+空格再比——
    # 官网「总容积(L)」vs 说明书「总容积」语义同键不重复收
    return re.sub(r"[（(].*?[)）]", "", str(k)).replace(" ", "").strip()


# 跨品类参数污染闸（2026-11-27 KF70/200-FE7CU1 实锤：联网搜参把烘干机的
# 「循环风量 600m³/h」并进热泵热水器参数池，AI 照着写「烘得更均匀」）。
# 左列=本机品类证据（既有参数键/值里命中即认），右列=该品类绝不该收的外类专属键。
_CAT_POLLUTE = (
    (re.compile(r"制热水|热泵制热|性能系数|COP|额定水压|电辅热|水箱"),
     re.compile(r"烘干|干衣|洗净比|洗涤容量|除湿量|循环风量|碗|脱水率|洗净")),
    (re.compile(r"洗净比|洗涤容量|脱水|洗衣"),
     re.compile(r"制热水|热泵制热|性能系数|额定水压|电辅热|冷藏|冷冻|保鲜")),
    (re.compile(r"冷藏|冷冻|保鲜"),
     re.compile(r"制热水|热泵制热|洗净比|洗涤容量|烘干|除湿量|循环风量")),
)


def _cat_conflict(ks, props):
    """新参数键 ks 是否与既有参数池品类冲突（冲突=拒收）。"""
    _ev_txt = "".join(str(k) + str(v) for k, v in (props or []))
    for _ere, _vre in _CAT_POLLUTE:
        if _ere.search(_ev_txt) and _vre.search(str(ks)):
            return True
    return False


# 品类↔参数键矛盾闸（2026-12-02 CS34B2U1 实锤：燃气灶参数池空，联网搜参把微波炉
# 规格「额定容量34L/烧烤功率1000W/纳米银内胆」整批并进来——值在池里=「有据」，
# 防编剔除/品类证据闸全放行，文案和参数卡整个写成烤箱。_CAT_POLLUTE 只在池里有
# 品类证据时才拒外类键，拦不住「第一口」。这里以自家价格表品类做权威先验：
# 品类认得出的机型，参数键命中该品类禁键 → 直接拒收。官网/说明书真参数天然
# 不带这些键，同闸无害。左列命中价格表 cat+商品名即认，右列=禁入参数键特征。
_CAT_KEY_BANS = (
    # 2026-12-03 CS34B2U1 三列全写微波炉规格实锤：补 prose 套话（一家五口/食材/
    # 装得下/衣物）——参数键闸只管键名，AI 换成整句照样漏，出口按同一张表兜
    ("灶", re.compile(r"容量|内胆|烧烤|微波|烘焙|蒸烤|蒸汽|洗涤|烘干|冷藏|冷冻|洗净|脱水|热泵|水箱|循环风量|食材|一家[二两三四五六]口|装得下|能装下|衣物")),
    ("油烟机", re.compile(r"额定容量|内胆|烧烤|微波|烘焙|蒸烤|洗涤|烘干|冷藏|冷冻|热泵|水箱|食材|一家[二两三四五六]口|装得下|能装下|衣物")),
    ("热水器", re.compile(r"烧烤|微波|烘焙|洗涤|烘干|冷藏|冷冻|洗净|脱水|循环风量|洗碗|食材|衣物|一家[二两三四五六]口")),
    ("冰箱", re.compile(r"烧烤|微波|烘焙|洗涤|烘干|洗碗|热负荷")),
    ("冷柜", re.compile(r"烧烤|微波|烘焙|洗涤|烘干|洗碗|热负荷")),
    ("洗衣机", re.compile(r"烧烤|微波|烘焙|冷藏|冷冻|洗碗|热负荷")),
    ("洗碗机", re.compile(r"烧烤|微波|烘焙|冷藏|冷冻|热负荷")),
    ("微波炉", re.compile(r"洗涤|烘干|冷藏|冷冻|洗净|热负荷")),
    ("烤箱", re.compile(r"洗涤|烘干|冷藏|冷冻|洗净|热负荷")),
)


def _price_cat_txt(model):
    """自家价格表认品类（cat 列 + 完整商品名），认不出返回空串。"""
    try:
        import payload as _pl
        _nm2 = norm_model(model) or ""
        for _r in (_pl.get_payload().get("rows") or []):
            _mo = str(_r.get("mo") or _r.get("c") or "")
            if _nm2 and norm_model(_mo) == _nm2:
                return (str(_r.get("cat") or "") + " " + str(_r.get("n") or "")).strip()
    except Exception:
        pass
    return ""


def _cat_key_banned(model, ks, info=None):
    """参数键 ks 是否与价格表/标题品类矛盾（矛盾=拒收，返回品类词；无品类先验返回 None）。
    集成灶自带蒸/烤/容量，不在禁列——「灶」命中但「集成灶」也命中时放行。"""
    _ctxt = _price_cat_txt(model)
    if not _ctxt.strip():
        for _src in ((info or {}).get("cat"), (info or {}).get("title")):
            _ctxt += " " + str(_src or "")
    if not _ctxt.strip():
        return None
    for _catw, _banre in _CAT_KEY_BANS:
        if _catw in _ctxt and not (_catw == "灶" and "集成灶" in _ctxt) \
                and _banre.search(str(ks)):
            return _catw
    return None


def _cat_line_ban_re(model, info=None):
    """本品类禁写正则（2026-12-03 用户令「文案一直都不行」）：价格表/标题认品类，
    认不出返回 None（无先验不乱杀）。文案出口（copywriter._verify / 科科闸 / 回退
    模板行）统一用它兜底——老脏池已存的键，出闸管不着，句子级一刀切。"""
    _ctxt = _price_cat_txt(model)
    if not _ctxt.strip():
        for _src in ((info or {}).get("cat"), (info or {}).get("title")):
            _ctxt += " " + str(_src or "")
    if not _ctxt.strip():
        return None
    for _catw, _banre in _CAT_KEY_BANS:
        if _catw in _ctxt and not (_catw == "灶" and "集成灶" in _ctxt):
            return _banre
    return None


def _cat_text_banned(model, text, info=None):
    """整句品类矛盾判定：True=句子踩了本品类禁写词，整句毙。"""
    _re = _cat_line_ban_re(model, info)
    return bool(_re and _re.search(str(text)))


def _pool_merge_extra(model, info, log=None):
    """官网/说明书之外的参数并入主池（2026-11-27 用户令「官网说明书欣盛抓到的参数
    卖点全部合并成一份给AI写文案、出参数卡」）：
    ① 欣盛详情图读参（视觉调用 85s 起步，读一次缓存 _xs_read_params.json 复用；
       详情图目录还没图时跳过且不记负缓存——选完图重文案时再试）；
    ② 联网搜参（glm-4.5-flash 挂 web_search 真联网，白名单闸防编；空手 7 天负缓存）。
    全部补缺键不覆盖；_ai_kk_copy 全量参数池与参数卡 rows（规则/AI 挑选）自动吃到。"""
    log = log or (lambda s: None)
    if info is None:
        info = {}
    props = info.setdefault("props", [])
    _mdir = model_dir(model)

    def _merge(rows, tag):
        _n = 0
        _have = {_pkey(k) for k, _v in props}
        for k, v in (rows or []):
            ks, vs = str(k).strip(), str(v).strip()
            if ks and vs and _pkey(ks) not in _have:
                # 品类↔参数键矛盾闸（2026-12-02 CS34B2U1 实锤：燃气灶被联网搜参
                # 塞进微波炉规格——池空时 _CAT_POLLUTE 无证据可依，拦不住第一口）：
                # 价格表品类权威先验，键与品类矛盾直接拒收
                _ban_cat = _cat_key_banned(model, ks, info)
                if _ban_cat:
                    if log:
                        log("品类矛盾参数拒收（%s 不该有「%s」类键）：%s"
                            % (_ban_cat, str(ks)[:12], str(ks)[:24]))
                    continue
                # 跨品类污染闸（2026-11-27 KF70 实锤）：已有参数品类证据强时，
                # 外品类专属键拒收，不给 AI 半点跑偏素材
                if _cat_conflict(ks, props):
                    if log:
                        log("并池污染闸拒收（外品类键）：%s" % ks)
                    continue
                props.append((ks, vs))
                _have.add(_pkey(ks))
                _n += 1
        if _n and log:
            log("%s并入参数池：%d 条（合计 %d 条）" % (tag, _n, len(props)))
        return _n

    # ① 欣盛详情图读参（结果缓存：视觉链只跑一次）
    _rp = os.path.join(_mdir, "_xs_read_params.json")
    rows = None
    if os.path.isfile(_rp):
        try:
            with io.open(_rp, encoding="utf-8") as f:
                rows = json.load(f) or []
        except Exception:
            rows = None
    if rows is None:
        _any = False
        for _d in ("欣盛", "官网"):
            _dd = os.path.join(_mdir, _d)
            try:
                if os.path.isdir(_dd) and any(
                        f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
                        and not f.startswith("_")
                        and not any(w in f for w in ("主图", "尺寸图", "手选"))
                        for f in os.listdir(_dd)):
                    _any = True
                    break
            except Exception:
                pass
        if not _any:
            if log:
                log("欣盛读参跳过（详情图目录还没图，选完图重文案时会并入）")
            rows = []
        else:
            try:
                try:
                    _xs = fetch_xinsheng(model, log)
                except Exception:
                    _xs = None
                rows = _xs_img_params(model, _xs, log) or []
                try:
                    with io.open(_rp, "w", encoding="utf-8") as f:
                        json.dump(rows, f, ensure_ascii=False)
                    if log:
                        log("欣盛读参结果已缓存（下次秒用，删 _xs_read_params.json 可重读）")
                except Exception:
                    pass
            except Exception as e:
                if log:
                    log("欣盛读参失败：%r" % (e,))
                rows = []
    _merge(rows, "欣盛读参")
    # ② 联网搜参（空手 7 天负缓存，与 legacy 链同 key）
    if not _neg_get(_mdir, "glm_params"):
        try:
            _gp = _glm_params(model, log) or []
        except Exception as e:
            if log:
                log("联网搜参失败：%r" % (e,))
            _gp = []
        if _gp:
            _merge(_gp, "联网搜参")
        else:
            _neg_set(_mdir, "glm_params")
            if log:
                log("联网搜参没有结果（已记住，7 天内不再重复找）")
    return info


def _pub_regen_spot_feature(model):
    """东星斑聚光卖点卡单张重出（2026-12-03 用户令「东星斑对应东星斑的文案出图」）：
    copyonly 文案重出后，聚光 2_机器图（核心卖点 2×3 白卡）按东星斑 v7 最新文案重印。
    pubwork.gen_style(only=2) 只重出这一个槽位，首图/参数图/尺寸图零动作。"""
    try:
        import pubwork as _pw
        _pw.gen_style(model, "spot", only=2)
    except Exception as _e:
        try:
            import state as _st
            _st.LOG.append("聚光卖点卡重印失败（不影响文案）：%r" % (_e,))
        except Exception:
            pass


def generate(model, force=0, log=None, chain="book", copyonly=0, pickdone=0, skipsize=0,
             skip_cache=0):
    """copyonly=1（2026-11-25 用户令「重新生成只对文案有用，不用重新生成图片」）：
    蓝底窗科科列「重新生成」专用——重抓数据、重算标题/卖点/售后、set.json 照落盘，
    但四张成片不重渲染、水印/糊图预警/聚光对账全跳过、product.png 不重选（AI 选图
    短路），sizeimg 也不挪备份——图零动作，只换文案。
    skip_cache=1（2026-11-26 用户令「婷的数据跟宝一样」）：白字薄快照自愈专用——
    快照在也不复用，落完整抓取链重抓全量（官网→说明书→欣盛→中关村）。"""
    log = log or (lambda s: None)
    if not os.path.isfile(F_REG):
        raise RuntimeError("缺系统字体 msyh.ttc（%s）" % F_REG)
    mdir = model_dir(model)
    cache = os.path.join(mdir, "set.json")
    if force and not copyonly:
        # 用户令 2026-11-13「重新生成别重新抓」：抓好的料还在（set.json 快照 + product.png）
        # 就用快照重渲染四张，不重新爬。缺料才落到底下的完整抓取链。
        _prod0 = os.path.join(mdir, "product.png")
        if not skip_cache and os.path.isfile(cache) and os.path.isfile(_prod0):
            try:
                with io.open(cache, encoding="utf-8") as f:
                    _old = json.load(f)
                _cfg = _old.get("cfg") or {}
                if _cfg.get("model") and (_cfg.get("params_rows") or {}):
                    # 2026-11-21 CWC8-B57GHU1 实锤：快照 cat 是废词「电器/家电」时快照也
                    # 不能信——品类错了卖点模板全串品类（洗碗机出「冷藏冷冻分储」），
                    # 重渲染救不回来，落完整抓取链自愈一次（pname 认品类 → 重写 set.json）
                    # 2026-12-04 CS34B2U1 实锤补「厨电」：大类词快照同样不可信
                    # （蓝底口径只有「厨电」→ AI 瞎猜类型，三列文案全崩），一并挡掉。
                    if str(_cfg.get("cat") or "") not in ("", "电器", "家电", "厨电"):
                        return _rerender_cached(model, mdir, _old, log)
            except Exception:
                pass
        # 强制重出时清掉旧的尺寸图缓存（251WBIU1 白门板假阳性实锤：不改代码也得能自愈）
        # 2026-11-22 CWC16-B07BK 实锤：直接删太狠——重抓一旦失败，唯一的官方尺寸图
        # 就永久丢了。改成挪备份：hunt 抓到新图用新图，抓不到自动还原（自愈但绝不丢图）。
        _stale = os.path.join(mdir, "sizeimg.jpg")
        if os.path.isfile(_stale):
            try:
                _bak = os.path.join(mdir, "sizeimg.jpg.bak")
                if os.path.isfile(_bak):
                    os.remove(_bak)
                os.rename(_stale, _bak)
            except Exception:
                pass
        # 2026-10-31 晚实锤（BCD-500WLCFD8FVAU1）：AI 终审把真尺寸图误否一次 →
        # 官网 hunt 失败记 7 天负缓存 → 用户之后每次点都被挡，看着像「有图却不出」。
        # 手动重出必须连负缓存一起清，真重试。
        _negp = os.path.join(mdir, "_neg.json")
        if os.path.isfile(_negp):
            try:
                os.remove(_negp)
            except Exception:
                pass
    cache = os.path.join(mdir, "set.json")
    if not force and os.path.isfile(cache):
        try:
            with io.open(cache, encoding="utf-8") as f:
                res = json.load(f)
            res["cached"] = True
            # 2026-10-31 出图提速：缓存命中但缺张（用户删了/搬目录丢了）→ 只补缺的那几张，
            # 不再为一两张图整套重跑一遍（整套 1-2 分钟，单张几秒）
            try:
                _bdir0 = os.path.join(mdir, BLUE_SUB)
                _miss = [n for n in (1, 2, 3, 4)
                         if not os.path.isfile(os.path.join(_bdir0, "img_%d.jpg" % n))]
                if _miss and res.get("cfg"):
                    log("缓存命中，补 %d 张缺图（%s）…" % (len(_miss), ",".join(map(str, _miss))))
                    for _n in _miss:
                        try:
                            regen_one(model, _n, log)
                        except Exception as _e2:
                            log("补第 %d 张失败：%r" % (_n, _e2))
                res["blur"] = blur_warn(_bdir0)
            except Exception:
                pass
            # 缓存命中也要对账：官方尺寸图可能后到（聚光先跑手绘落盘实锤），
            # 不重渲染蓝底（set.json 参数快照一致），只把聚光第 4 张按需重出
            sync_spot_size(model, None, log)
            return res
        except Exception:
            pass
    zimgs = []
    _resumed = False
    prod = None
    if pickdone or skipsize:
        # 选图面板接力（2026-11-26 用户令「下载完了就全部铺出来我来选」）：抓取已在
        # 上一轮完成（参数快照 _state_pick.json），用户手选/上传完主图尺寸图后
        # 从这里直接进渲染，不再重抓。skipsize=1 = 用户明确「无尺寸图出图」。
        _sp = os.path.join(mdir, "_state_pick.json")
        _st = {}
        if os.path.isfile(_sp):
            try:
                with io.open(_sp, encoding="utf-8") as f:
                    _st = json.load(f) or {}
            except Exception:
                _st = {}
        info = _st.get("info") or {}
        zimgs = _st.get("zimgs") or []
        _manual_overrides(mdir, log)
        prod = os.path.join(mdir, "product.png")
        if not os.path.isfile(prod):
            raise RuntimeError("还没选主图——在选图面板点选一张，或把图放进 官网/ 文件夹"
                               "（文件名带「主图」两个字），再点出图")
        if not os.path.isfile(os.path.join(mdir, "sizeimg.jpg")) and not skipsize:
            return {"ok": True, "need_pick": True, "model": model, "missing": ["尺寸图"],
                    "msg": "主图已定——尺寸图还没选，点一张候选图，或点「没尺寸图？自动画」"
                           "（自动画=主图描线稿当尺寸图，宽高深三围照印卡底）"}
        if not (info.get("props") or []):
            info = None      # 快照空壳（异常残留）→ 落完整抓取链兜底
        if info:
            _resumed = True
            try:
                os.remove(_sp)
            except Exception:
                pass
    if not _resumed:
        if chain == "legacy":
            # 婷（白字/婷宝版）专用老链：v3.0.87 原版行为（含 AI 选图），与宝新链互不影响
            log("抓参数/机图（婷老链：爬虫→官网→欣盛→中关村）…")
            info, img_urls = _gather_info_legacy(model, log,
                                                 force=1 if (force and not copyonly) else 0)
            if not img_urls or not (info.get("props") or []):
                # 官网/欣盛没图或没参数：中关村在线兜底（用户令 2026-10-21）
                log("常规渠道缺料，试中关村…")
                zimgs, zprops = _zol_data(model, (info or {}).get("brand") or "", log)
                zimgs = [(u, "中关村") for u in zimgs if u]   # 下载落盘按来源进 中关村\ 文件夹
                if zimgs and not img_urls:
                    img_urls = zimgs
                if zprops and not (info.get("props") or []):
                    info["props"] = zprops
            info, img_urls = _ensure_dims_legacy(info, mdir, img_urls, log)
        else:
            log("抓参数/机图（顺序：官网→说明书站→欣盛，限速潜行中）…")
            # copyonly=1：参数重抓（文案重出要新数据），图源不强制（选图层短路不换主图）
            info, img_urls = _gather_info(model, log, force=1 if (force and not copyonly) else 0)
            # 尺寸补漏（2026-10-29 用户令「一个机器怎么可能没有尺寸」；2026-11-23 新链：
            # 中关村下线，缺尺寸键改问说明书站——详见 _ensure_dims）。
            info, img_urls = _ensure_dims(info, mdir, img_urls, log)
        # 本机真实尺寸（中关村图集尺寸图的对号基准）：_ensure_dims 后 props 里该有的都有了
        try:
            _want = _parse_dims(dict(info.get("props") or []))
        except Exception:
            _want = None
        if chain == "legacy":
            # 2026-11-26 用户令「婷的窗口也改成跟宝的窗口一样自行选图」：婷老链同口径
            # 砍 AI/代码选图——抓图全落盘+全量清单（cand.json），缺主图/尺寸图
            # need_pick 交选图面板人工点选，选完 pickdone=1 接力渲染。
            if copyonly:
                prod = os.path.join(mdir, "product.png")
                prod = prod if os.path.isfile(prod) else None
            else:
                _prod2, _size2 = _cand_collect(
                    model, img_urls, mdir, log,
                    page_url=(info or {}).get("url") or None,
                    kind=(info or {}).get("kind") or (info or {}).get("cat") or "",
                    force=1 if (force and not copyonly) else 0)
                # 2026-12-02 CS34B2U1 死循环实锤：快照 props 空 → 落重抓兜底 →
                # 兜底 need_pick 不认 skipsize=1 → 用户点「没尺寸图？自动画」
                # → 重抓 → 又弹面板 → 无限循环（app.log 三轮实锤）。skipsize=1
                # = 用户明确「无尺寸图出图」——主图缺才弹面板，尺寸图缺照直渲染
                # （自动画=主图描线稿当尺寸图）。
                if not _prod2 or (not _size2 and not skipsize):
                    _miss = (["主图"] if not _prod2 else []) + (["尺寸图"] if not _size2 else [])
                    try:
                        with io.open(os.path.join(mdir, "_state_pick.json"), "w",
                                     encoding="utf-8") as f:
                            json.dump({"info": info, "zimgs": zimgs or []},
                                      f, ensure_ascii=False)
                    except Exception:
                        pass
                    return {"ok": True, "need_pick": True, "model": model, "missing": _miss,
                            "msg": "抓图完成——在选图面板点选%s，没有合适的直接上传"
                                   % "、".join(_miss)}
                prod = _prod2
        else:
            # 2026-11-26 用户令「AI选图跟代码选图全部删除，下载完了就全部铺出来我来选」：
            # 宝套图新链不再自动选主图/尺寸图——_cand_collect 抓图全落盘+全量清单
            # （cand.json），铺给选图面板人工点选；缺主图或缺尺寸图 → need_pick 返回
            # （前端开选图面板），选完 pickdone=1 接力渲染，不再重抓。
            if copyonly:
                # 文案重出图零动作（顺带修掉 copyonly 不短路选图的遗留）：只认现有产物
                prod = os.path.join(mdir, "product.png")
                prod = prod if os.path.isfile(prod) else None
            else:
                _prod2, _size2 = _cand_collect(
                    model, img_urls, mdir, log,
                    page_url=(info or {}).get("url") or None,
                    kind=(info or {}).get("kind") or (info or {}).get("cat") or "",
                    force=1 if (force and not copyonly) else 0)
                # 2026-12-02 CS34B2U1 死循环实锤：快照 props 空 → 落重抓兜底 →
                # 兜底 need_pick 不认 skipsize=1 → 用户点「没尺寸图？自动画」
                # → 重抓 → 又弹面板 → 无限循环（app.log 三轮实锤）。skipsize=1
                # = 用户明确「无尺寸图出图」——主图缺才弹面板，尺寸图缺照直渲染
                # （自动画=主图描线稿当尺寸图）。
                if not _prod2 or (not _size2 and not skipsize):
                    _miss = (["主图"] if not _prod2 else []) + (["尺寸图"] if not _size2 else [])
                    try:
                        with io.open(os.path.join(mdir, "_state_pick.json"), "w",
                                     encoding="utf-8") as f:
                            json.dump({"info": info, "zimgs": zimgs or []},
                                      f, ensure_ascii=False)
                    except Exception:
                        pass
                    return {"ok": True, "need_pick": True, "model": model, "missing": _miss,
                            "msg": "抓图完成——在选图面板点选%s，没有合适的直接上传"
                                   % "、".join(_miss)}
                prod = _prod2
    log("组装套图数据…")
    # 2026-11-27 用户令「官网说明书欣盛抓到的参数卖点全部合并成一份给AI写文案
    # 还有给出图的」：欣盛详情图读参+联网搜参在此并池（图已落盘，读参有料可看），
    # _ai_kk_copy 全量参数池与参数卡 rows 自动吃到。
    _pool_merge_extra(model, info, log)
    # 2026-11-24 用户令「别一张一张问 AI」：这里原来为给 img4 印「宽×高×深」两个数字，
    # 每次出图都问一次视觉 AI（Qwen 限流时 45s→180s+ 卡死实锤）。改成纯本地 OCR：
    # 只认带「宽/高/深」标签的数字；读不出就不印 pill（官方尺寸图上本来就有图注）。
    _ai_dims = _ocr_dims3(os.path.join(mdir, "sizeimg.jpg"), log) if (
        mdir and os.path.isfile(os.path.join(mdir, "sizeimg.jpg"))) else None
    if not _ai_dims or 0 in _ai_dims:
        # 2026-11-25 XQB120-BS5VE1 实锤：六列图注「W=580mm W1=620mm D=590mm…」
        # OCR 丢段（「W=580」整段没读出），_ocr_dims3 只凑齐 h/d → dims=[0,966,590]、
        # pill 变「0 × 966 mm」。说明书数值表（W/D/H 语义对号）是结构化权威：
        # 全缺整组取，部分缺（0 位）逐位补。
        _tb_dims = _dims_from_book_table((info or {}).get("_book_dim_table") or (), model)
        if _tb_dims:
            if not _ai_dims:
                _ai_dims = _tb_dims
                if log:
                    log("尺寸数字取说明书数值表（宽×高×深）：%s" % "×".join(str(x) for x in _ai_dims))
            else:
                _ai_dims = tuple(_tb_dims[i] if not _ai_dims[i] else _ai_dims[i]
                                 for i in range(3))
                if log:
                    log("尺寸数字 OCR 缺项，说明书数值表补齐：%s" % "×".join(str(x) for x in _ai_dims))
    cfg, titles, points, aftersale, aftersales = _build_cfg(info, mdir=mdir, ai_dims=_ai_dims, log=log)
    if copyonly:
        # 2026-11-25 用户令「重新生成只对文案有用，不用重新生成图片」：文案算完直接
        # 落 set.json 收工——四张成片/水印/糊图预警/聚光对账全跳过，其余图零动作。
        # 2026-12-03 用户令「卖点也是科科对应科科的文案，东星斑对应东星斑的文案出图」：
        # 卖点图例外——① 蓝底卖点图（img_3）当场按新科科文案重印（_render_img3 纯
        # 本地合成秒回，水印从 _raw 原图重叠不吃双层）；② 东星斑聚光卖点卡（2_机器图）
        # 后台 pubwork.gen_style(only=2) 单张重出（读东星斑 v7 最新文案）。其余图不动。
        log("只重文案：跳过整套渲染，卖点图跟着新文案重印")
        res = {"ok": True, "cached": False, "copyonly": True,
               "model": cfg["model"], "name": cfg["series"] + " " + cfg["model"],
               "titles": titles, "points": points, "aftersale": aftersale, "aftersales": aftersales,
               "params": dict(cfg["params_rows"]), "src": cfg["url"],
               "imgs": ["1", "2", "3", "4"]}
        res["cfg"] = cfg
        try:
            with io.open(cache, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False)
        except Exception:
            pass
        try:
            _bdir = os.path.join(mdir, BLUE_SUB)
            if os.path.isdir(_bdir) and points:
                _render_img3(cfg, points, os.path.join(_bdir, "img_3.jpg"))
                try:
                    apply_water(_bdir)
                except Exception:
                    pass
                log("卖点图已按新科科文案重印（img_3）")
        except Exception as _e:
            log("卖点图重印失败（不影响文案）：%r" % (_e,))
        try:
            import threading as _th_kk
            _th_kk.Thread(target=_pub_regen_spot_feature, args=(model,),
                          daemon=True).start()
        except Exception:
            pass
        return res
    log("渲染四张 1080×1080…")

    def _p(s):
        # 细粒度进度（2026-10-30 用户令「生成中要看到底在哪一步」）：粗阶段走 log→prog，
        # 渲染/复检这类一条 log 盖一大段的在这里逐张报
        try:
            import jobman
            jobman.prog("kitset:" + model, s)
        except Exception:
            pass
    _p("渲染 1/4 主图…")
    # 蓝底四张住 蓝底\ 文件夹（2026-10-31 用户令：蓝底也要有自己的文件夹）
    bdir = os.path.join(mdir, BLUE_SUB)
    os.makedirs(bdir, exist_ok=True)
    _render_img1(cfg, Image.open(prod), os.path.join(bdir, "img_1.jpg"))
    _p("渲染 2/4 参数图…")
    _render_img2(cfg, Image.open(prod), os.path.join(bdir, "img_2.jpg"))
    _p("渲染 3/4 卖点图…")
    _render_img3(cfg, points, os.path.join(bdir, "img_3.jpg"))
    _p("渲染 4/4 尺寸图…")
    _render_img4(cfg, os.path.join(bdir, "img_4.jpg"), prod)
    # 2026-11-14 用户令：成片 AI 复检停用（拦住烂图靠选图把关，不靠画完再查）
    # 时间线对账：本次拿到的官方尺寸图可能比聚光四件套新（聚光先跑手绘落盘实锤）——
    # 自动重出聚光第 4 张，两套成品永远用官网图（2026-10-29 用户令）
    _p("聚光尺寸图对账…")
    sync_spot_size(model, info, log)
    res = {"ok": True, "cached": False, "model": cfg["model"], "name": cfg["series"] + " " + cfg["model"],
           "titles": titles, "points": points, "aftersale": aftersale, "aftersales": aftersales,
           "params": dict(cfg["params_rows"]), "src": cfg["url"],
           "imgs": ["1", "2", "3", "4"]}
    # 2026-10-31（用户令「剩下全改」）：
    #   ① cfg 一并存进 set.json —— 以后「只重出单张」「参数对照」都不用再抓一遍网络；
    #   ② 水印（设置里开了才叠）；③ 出图后做一次糊/空图预警，前端卡片上标出来
    res["cfg"] = cfg
    try:
        apply_water(bdir)
    except Exception as _e:
        log("水印没叠上（不影响出图）：%r" % (_e,))
    try:
        res["blur"] = blur_warn(bdir)
    except Exception:
        res["blur"] = {}
    with io.open(cache, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)
    return res


# ---------------- 单张重出 / 水印 / 糊图预警（2026-10-31 用户令「剩下全改」） ----------------
def _pagelink_cache(save=None):
    """官网详情页链接缓存（2026-11-03）：型号 → {u, brand, t}。搜一次存一次，7 天过期。"""
    fp = os.path.join(kit_root(), "_pagelinks.json")
    if save is None:
        try:
            with io.open(fp, encoding="utf-8") as f:
                return json.load(f) or {}
        except Exception:
            return {}
    try:
        with io.open(fp, "w", encoding="utf-8") as f:
            json.dump(save, f, ensure_ascii=False)
    except Exception:
        pass
    return save


def _index_link(nm, brand=""):
    """本地三站官网索引（assets/pei/*_index.json，型号→产品页）查深链，秒回不走网络。
    先查本品牌索引，再查另外两站；精确 → 去符号全等 → 长前缀（≥6 字符）三级匹配。"""
    order = ["haier", "casarte", "leader"]
    bmap = {"海尔": "haier", "卡萨帝": "casarte", "统帅": "leader", "Leader": "leader"}
    bk = bmap.get(brand or "")
    if bk in order:
        order.remove(bk)
        order.insert(0, bk)

    def _norm(s):
        return re.sub(r"[^0-9A-Za-z]", "", str(s or "")).upper()

    for sk in order:
        try:
            p = pei_core.res_path("%s_index.json" % sk)
            with io.open(p, encoding="utf-8") as f:
                idx = json.load(f)
        except Exception:
            continue
        if not isinstance(idx, dict):
            continue
        ent = idx.get(nm)
        if not ent:
            tgt = _norm(nm)
            for k, v in idx.items():
                if _norm(k) == tgt:
                    ent = v
                    break
        if not ent:
            # 型号带后缀/颜色码时按长前缀命中（XQGL100-J532W → XQGL100-J532）
            best = None
            for k, v in idx.items():
                kk = _norm(k)
                if len(kk) >= 6 and (_norm(nm).startswith(kk) or kk.startswith(_norm(nm))):
                    if best is None or len(kk) > len(_norm(best[0])):
                        best = (k, v)
            ent = best[1] if best else None
        u = str((ent or {}).get("url") or "").strip()
        if re.match(r"^https?://[^/]+/.+", u):
            return u, (ent or {}).get("model") or nm
    return None, ""


def page_link(model, log=None):
    """型号对应的**官网产品详情页**深链（2026-11-03 用户令：官网按钮不许开搜索页）。

    顺序：①set.json 里存过的深链（多级路径才算产品页）→ ②海尔/卡萨帝/统帅三站搜索
    按型号精确匹配 → ③缓存。找不到返回 (None, brand)，调用方提示「官网没这台」，
    绝不再拿搜索页糊弄。
    """
    log = log or (lambda s: None)
    nm = norm_model(model) or re.sub(r"\s+", "", str(model or ""))
    if not nm:
        return None, ""
    cj, md = _cfg_of(model)
    brand = str(((cj or {}).get("cfg") or {}).get("brand") or (cj or {}).get("brand") or "")
    # ① 已存深链（必须是三站之一的产品页，站点根不算）
    for u in (str((cj or {}).get("url") or ""), str(((cj or {}).get("cfg") or {}).get("url") or "")):
        if not re.match(r"^https?://[^/]+/.+", u or ""):
            continue
        if any(h in u for h in ("haier.com", "casarte.com", "leader.com.cn")):
            return u, brand
    # ② 本地三站官网索引（assets/pei，秒回）
    u2, _m2 = _index_link(nm, brand)
    if u2:
        ck = _pagelink_cache()
        ck[nm] = {"u": u2, "brand": brand, "t": time.time()}
        _pagelink_cache(ck)
        return u2, brand

    # ③ 缓存（在线搜索过的结果留 7 天）
    ck = _pagelink_cache()
    ce = ck.get(nm) or {}
    if ce.get("u") and (time.time() - float(ce.get("t") or 0) < 7 * 86400):
        return ce["u"], (ce.get("brand") or brand)
    # ④ 三站在线搜索（统帅 WAF 常 403，兜底而已）
    try:
        import copywriter as _cw
    except Exception:
        return None, brand
    keys = [nm]
    if model and model.strip() != nm:
        keys.append(model.strip())
    for sk in ("haier", "casarte", "leader"):
        s = _cw.SITES[sk]
        for w in keys:
            try:
                rows = _cw.site_search(sk, w)
            except Exception:
                continue
            row = _cw.match_row(rows, nm)
            if not row:
                continue
            u = str(row.get("docPubUrl") or row.get("docPuburl") or row.get("url") or "").strip()
            if not u:
                continue
            if not u.startswith("http"):
                u = s["home"] + "/" + u.lstrip("/")
            log("官网[%s]详情页：%s" % (s["name"], u))
            ck[nm] = {"u": u, "brand": s["name"], "t": time.time()}
            _pagelink_cache(ck)
            return u, s["name"]
    return None, brand


def _cfg_of(model, mdir=None):
    """从 set.json 取上次生成的参数快照（含 cfg）。没有就返回 (None, None)。"""
    mdir = mdir or model_dir(model)
    fp = os.path.join(mdir, "set.json")
    if not os.path.isfile(fp):
        return None, mdir
    try:
        with io.open(fp, encoding="utf-8") as f:
            j = json.load(f)
        return j, mdir
    except Exception:
        return None, mdir


def regen_one(model, n, log=None):
    """只重出第 n 张（1 主图 / 2 参数 / 3 卖点 / 4 尺寸），其余三张一个字都不动。
    用户 2026-10-31 要求：某一张不满意不用等整套重跑（整套 1-2 分钟，单张几秒）。"""
    log = log or (lambda s: None)
    n = int(n or 1)
    if n not in (1, 2, 3, 4):
        return {"ok": False, "msg": "n 只能是 1-4"}
    j, mdir = _cfg_of(model)
    if not j or not j.get("cfg"):
        # 老数据没存 cfg：退回整套生成（会顺带把 cfg 补上）
        log("老数据没有参数快照，改走整套重出…")
        return generate(model, 1, log=log)
    cfg = j["cfg"]
    bdir = os.path.join(mdir, BLUE_SUB)
    os.makedirs(bdir, exist_ok=True)
    prod = os.path.join(mdir, "product.png")
    out = os.path.join(bdir, "img_%d.jpg" % n)
    if n in (1, 2) and not os.path.isfile(prod):
        return {"ok": False, "msg": "主图丢了（product.png 不在），得整套重出"}
    log("重出第 %d 张…" % n)
    if n == 1:
        _render_img1(cfg, Image.open(prod), out)
    elif n == 2:
        _render_img2(cfg, Image.open(prod), out)
    elif n == 3:
        _render_img3(cfg, j.get("points") or [], out)
    else:
        _render_img4(cfg, out, prod if os.path.isfile(prod) else None)
    try:
        apply_water(bdir)
    except Exception:
        pass
    # 2026-11-27 用户令「成片自检删」：单张也不再跑成片复检
    return {"ok": True, "n": n, "file": out, "blur": blur_warn(bdir)}


@serialized
def _ting_pick_rows(info, cfg):
    """婷号白字参数挑选（2026-11-27 用户令「婷直接读抓取下来的参数，不要跟
    科科+东星斑有关系」）：从抓取原始 info.props 全量池挑 6-8 条——避开
    cfg.params_rows 科科批已用键（防婷图与宝蓝底参数图重复），含数字值优先
    （参数卡大数字版式吃数字），预留黑名单剔除。空池返回 []（调用方回退 cfg）。"""
    try:
        used = set()
        _pr = (cfg or {}).get("params_rows") or []
        for r0 in _pr:
            if isinstance(r0, (list, tuple)) and len(r0) >= 2:
                used.add(str(r0[0]).strip())
        pool = []
        for r0 in (info.get("props") or []):
            if not (isinstance(r0, (list, tuple)) and len(r0) >= 2):
                continue
            k, v = str(r0[0]).strip(), str(r0[1]).strip()
            if not k or not v or k in used or k == "尺寸":
                continue
            if v in ("暂无数据", "暂无", "无", "-", "/"):
                continue
            if _PARAM_RESERVED_RE.search(k):
                continue
            pool.append((k, v))
        pool.sort(key=lambda r0: 0 if re.search(r"\d", r0[1]) else 1)
        return pool[:8]
    except Exception:
        return []


def white_hero(model, tone="blue", log=None):
    """白字套图（2026-11-03 用户令「跟蓝底一样配够四张 + 文案搬过来 + 微改不跟本家同款」）：
    用蓝底同一套 cfg/机图/AI 选图结果，整套四张按 tone 出变体——
    tone='blue' 蓝底白字（深蓝胶囊微改版，不跟本家同款）、tone='purple' 紫底白字。
    产物落 peiwork/<型号>/白字/蓝底/img_1..4.jpg 与 白字/紫底/img_1..4.jpg（2026-11-03 分文件夹），
    配文窗图片库按「首图 · 白字」组带出。没有参数快照时自动先跑一遍蓝底。"""
    log = log or (lambda s: None)
    _tone_purple = (str(tone or "").lower().startswith("p") or "紫" in str(tone or ""))
    _tone = "purple" if _tone_purple else "blue"
    _pre = "紫底白字" if _tone_purple else "蓝底白字"
    j, mdir = _cfg_of(model)
    _thin = False
    if j and j.get("cfg"):
        # 2026-11-26 用户令「婷的数据跟宝一样」：婷老链跑过的快照偏薄（参数行<5，
        # 说明书独有键/卖点全缺）——白字照它渲染永远瘦。薄快照自愈：绕过快照缓存
        # 落宝链完整抓取（skip_cache=1），跑完 set.json 全量落盘，之后秒开。
        _pr = j["cfg"].get("params_rows") or {}
        _n = len(list(_pr.items()) if isinstance(_pr, dict) else _pr)
        _thin = (not _pr) or _n < 5
    if not j or not j.get("cfg") or _thin:
        # 2026-11-04 实锤死锁：老数据（白字功能上线前出的）set.json 没有 cfg，而
        # generate(force=0) 缓存命中直接短路返回，cfg 永远补不上 → 每开窗必弹
        # 「蓝底参数快照拿不到」。改 force=1 真重出一遍（跟 regen_one 老数据同口径），
        # 跑完 cfg 落盘，之后白字秒开。
        log(("参数快照偏薄（旧婷链数据，参数行%d<5），重走宝链全量抓取…" % _n) if _thin
            else "没有参数快照，先跑一遍蓝底（1-2 分钟，跑一次以后秒开）…")
        # 2026-11-26 用户令「婷的抓取图模式跟宝的一样，数据也是——官网+说明书，
        # 实在不行欣盛」：婷链缺快照重跑改走宝链完整抓取（官网→说明书→尺寸补漏），
        # 不再走婷老链瘦数据（爬虫→官网→欣盛→中关村，没说明书 OCR，卖点/参数薄）。
        # legacy 分支代码保留成死路，婷/宝数据彻底同源；选图 need_pick 透传不变。
        _g = generate(model, 1, log=log, skip_cache=1)
        if _g and _g.get("need_pick"):
            return {"ok": True, "need_pick": True, "model": model,
                    "missing": _g.get("missing") or ["主图"],
                    "msg": _g.get("msg") or "抓图完成——请在选图面板点选主图/尺寸图"}
        j, mdir = _cfg_of(model)
        if not j or not j.get("cfg"):
            raise RuntimeError("蓝底参数快照拿不到——先在蓝底里给这个型号出一次图")
    cfg = j["cfg"]
    prod = os.path.join(mdir, "product.png")
    if not os.path.isfile(prod):
        raise RuntimeError("主图丢了（product.png 不在），先在蓝底里重出一次")
    # 2026-11-26 用户令「婷的文件存储肯定是跟宝的是一样的」：白字产物迁 kitset/<型号>/白字/
    # （跟蓝底/聚光/抓取图库同一屋檐——官网/欣盛/中关村/说明书 分文件夹也在 kitset），
    # peiwork 只留写文案缓存不再存套图；旧 peiwork/<型号>/白字/ 历史图硬链入伙（幂等）。
    wroot = os.path.join(mdir, "白字")
    try:
        import pubwork as _pw_w
        _ow = os.path.join(_pw_w.mdir(model), "白字")
        if os.path.isdir(_ow) and os.path.abspath(_ow) != os.path.abspath(wroot):
            for _osub in ("蓝底", "紫底", ""):
                _sd = os.path.join(_ow, _osub) if _osub else _ow
                if not os.path.isdir(_sd):
                    continue
                for _f in os.listdir(_sd):
                    if not _f.lower().endswith((".jpg", ".jpeg", ".png")):
                        continue
                    _link_or_copy(os.path.join(_sd, _f),
                                  os.path.join(wroot, _osub, _f) if _osub else os.path.join(wroot, _f))
    except Exception:
        pass
    # 2026-11-03 用户令：蓝/紫分文件夹（白字\蓝底\ 与 白字\紫底\），文件名统一 img_1..4
    _sub = "紫底" if _tone_purple else "蓝底"
    wdir = os.path.join(wroot, _sub)
    os.makedirs(wdir, exist_ok=True)
    # 老版单张文件清掉（升级成四张套后留着只会让图片库出现孤儿）；
    # 旧版混在 白字\ 根下的四张套搬进对应子文件夹（幂等：目标已有就删源不覆盖）
    for _old in ("蓝底白字.jpg", "紫底白字.jpg"):
        _op = os.path.join(wroot, _old)
        if os.path.isfile(_op):
            try:
                os.remove(_op)
            except Exception:
                pass
    for _pfx, _dst in (("蓝底白字", "蓝底"), ("紫底白字", "紫底")):
        for _n in (1, 2, 3, 4):
            _op = os.path.join(wroot, "%s_%d.jpg" % (_pfx, _n))
            if os.path.isfile(_op):
                try:
                    _dd = os.path.join(wroot, _dst)
                    os.makedirs(_dd, exist_ok=True)
                    if not os.path.isfile(os.path.join(_dd, "img_%d.jpg" % _n)):
                        shutil.move(_op, os.path.join(_dd, "img_%d.jpg" % _n))
                    else:
                        os.remove(_op)
                except Exception:
                    pass
    points = j.get("points") or []
    # 2026-11-27 用户令「婷号发白字蓝+白字紫就直接读抓取下来的参数就好了，
    # 不要跟我的科科+东星斑有关系」：婷号图数据彻底与 AI 文案体系分家——
    # ①参数图吃抓取原始 props 全量挑（避开科科批已用键，防与宝蓝底参数图重复）；
    # ②卖点图吃官网卖点原文（pei_core.sellpoints，非 AI 生成）；③缺数据回退原
    # cfg 链不让图空。首图胶囊/尺寸图为客观信息不动。
    info_t = load_kinfo(model) or {}
    ting_rows = _ting_pick_rows(info_t, cfg)
    ting_cfg = dict(cfg)
    if ting_rows:
        ting_cfg["params_rows"] = ting_rows
    try:
        import pei_core as _pc_t
        ting_points = [str(x).strip() for x in (_pc_t.sellpoints(info_t) or [])
                       if str(x).strip()]
        if not ting_points:
            ting_points = [str(x).strip() for x in (info_t.get("selling") or [])
                           if str(x).strip()]
    except Exception:
        ting_points = []
    if len(ting_points) < 3:
        ting_points = points   # 抓取原文不够 → 回退（宁用 AI 份也不让卖点图空）
    if log and ting_rows:
        log("婷号参数走抓取原始 %d 条（避开科科批），卖点走官网原文 %d 条"
            % (len(ting_rows), len(ting_points)))
    outs = []
    for n in (1, 2, 3, 4):
        out = os.path.join(wdir, "img_%d.jpg" % n)
        log("渲染白字第 %d/4 张…" % n)
        if n == 1:
            _render_img1(cfg, Image.open(prod), out, tone=_tone, ting=True)
        elif n == 2:
            # 2026-11-03 用户令：白字蓝/紫的②③④全部用专属版式，绝不跟本家蓝底同款
            (_wp_img2 if _tone_purple else _wv_img2)(ting_cfg, Image.open(prod), out, _tone, ting=True)
        elif n == 3:
            (_wp_img3 if _tone_purple else _wv_img3)(ting_cfg, ting_points, out, _tone, ting=True)
        else:
            (_wp_img4 if _tone_purple else _wv_img4)(cfg, Image.open(prod), out, _tone, ting=True)
        outs.append(out)
    return {"ok": True, "tone": _tone, "files": outs}


def apply_water(bdir):
    """按 extras 里的水印设置，给 蓝底/img_1..4 右下（可换角）叠一行半透明字。
    每一次重出都会重叠 —— 原图先备份在 蓝底/_raw/ 里，叠的时候永远从原图开始（不叠两层）。"""
    try:
        import extras
        w = extras.water_cfg()
    except Exception:
        return
    if not w or not w.get("on") or not str(w.get("text") or "").strip():
        return
    txt = str(w.get("text")).strip()[:40]
    pos = str(w.get("pos") or "br")
    size = float(w.get("size") or 0.032)
    color = str(w.get("color") or "#ffffff")
    alpha = float(w.get("alpha") or 0.55)
    raw = os.path.join(bdir, "_raw")
    os.makedirs(raw, exist_ok=True)
    for n in (1, 2, 3, 4):
        fp = os.path.join(bdir, "img_%d.jpg" % n)
        if not os.path.isfile(fp):
            continue
        bak = os.path.join(raw, "img_%d.jpg" % n)
        if not os.path.isfile(bak):
            try:
                shutil.copy2(fp, bak)
            except Exception:
                continue
        try:
            im = Image.open(bak).convert("RGBA")
            W, H = im.size
            f = _font(F_BOLD, max(14, int(W * size)))
            layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(layer)
            tb = d.textbbox((0, 0), txt, font=f)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            pad = int(W * 0.035)
            x = W - tw - pad if "r" in pos else pad
            y = H - th - pad if "b" in pos else pad
            col = _hex_rgba(color, alpha)
            d.text((x - tb[0], y - tb[1]), txt, font=f, fill=col)
            out = Image.alpha_composite(im, layer).convert("RGB")
            out.save(fp, quality=92)
        except Exception:
            continue


def _hex_rgba(s, a):
    s = str(s or "#ffffff").lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    try:
        r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except Exception:
        r = g = b = 255
    return (r, g, b, max(0, min(255, int(a * 255))))


def blur_warn(bdir):
    """糊图/空图预警：成片太小（<55KB）或短边 <1000 → 标出来让你换图重出。"""
    out = {}
    for n in (1, 2, 3, 4):
        fp = os.path.join(bdir, "img_%d.jpg" % n)
        if not os.path.isfile(fp):
            continue
        kb = os.path.getsize(fp) / 1024.0
        side = 0
        try:
            with Image.open(fp) as im:
                side = min(im.size)
        except Exception:
            pass
        if kb < 55 or (side and side < 1000):
            out["img_%d" % n] = "糊（%dKB%s）" % (int(kb), "，短边 %d" % side if side else "")
    return out

def hero_lines(model, info=None):
    """蓝底首图那两句文案（line1 / line2 去掉型号段），给聚光首图复用同一套口径。
    2026-11-06 用户令「蓝底都是对的，聚光的字怎么就不对了」——聚光标题不再取软件条目
    标题（那格可能是表格报错值 #N/A），改成跟蓝底同源：set.json 里已有的 cfg 优先，
    没有就现算一份 _build_cfg。返回 (line1, line2)；取不到返回 ('','')。"""
    m = norm_model(model) or str(model or '')
    def _dedup(l2):
        # 官网标题堆砌去重（2026-11-06 样张实锤「强排恒温强排式」）：
        # 结尾是「XX式」且这个词根在前半段已经出现过 → 删掉前半段那个，
        # 「强排恒温」+「强排式」→「恒温强排式」。只动聚光展示，不动蓝底 cfg。
        try:
            # 官网标题堆砌去重：2~3 字词根出现 ≥2 次（如「强排」×2）→ 删第一次出现，
            # 「强排恒温强排式」→「恒温强排式」。只动聚光展示，不动蓝底 cfg。
            for _n in (3, 2):
                _cnt = {}
                for _i in range(len(l2) - _n):
                    _w = l2[_i:_i + _n]
                    _cnt[_w] = _cnt.get(_w, 0) + 1
                _reps = [w for w, c in _cnt.items() if c > 1]
                if _reps:
                    _w = min(_reps, key=lambda x: l2.index(x))
                    _f = l2.index(_w)
                    _s = l2.index(_w, _f + _n)
                    l2 = l2[:_f] + l2[_f + _n:_s] + _w + l2[_s + _n:]
                    break
        except Exception:
            pass
        return l2
    # ① 蓝底已出过 → 直接读它落地的那两句（口径 100% 一致）
    try:
        p = os.path.join(model_dir(model), "set.json")
        if os.path.isfile(p):
            d = json.load(io.open(p, encoding="utf-8"))
            cfg = d.get("cfg") or {}
            l1, l2 = str(cfg.get("line1") or "").strip(), str(cfg.get("line2") or "").strip()
            mm = str(cfg.get("model") or m)
            if l1 and l2:
                if mm and l2.endswith(mm):
                    l2 = l2[:-len(mm)].strip()
                return l1, _dedup(l2)
    except Exception:
        pass
    # ② 蓝底还没出 → 用同一套 _build_cfg 现算（不依赖条目名称）
    try:
        info = info or load_kinfo(model) or {}
        if not info:
            return "", ""
        cfg = (_build_cfg(info, mdir=model_dir(model)) or (None,))[0] or {}   # 2026-11-11 修：取 5 元组首项 cfg（原来整包 .get() 必炸、被 except 吞成空标题行）
        l1, l2 = str(cfg.get("line1") or "").strip(), str(cfg.get("line2") or "").strip()
        mm = str(cfg.get("model") or m)
        if mm and l2.endswith(mm):
            l2 = l2[:-len(mm)].strip()
        return l1, _dedup(l2)
    except Exception:
        return "", ""
