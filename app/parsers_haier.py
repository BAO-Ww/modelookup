# -*- coding: utf-8 -*-
"""海尔系两表解析（2026-10-11 拆分一期二级细拆：从 main.py 原样搬出，纯搬运零行为变化）。
公布版清理明细（滞销 l / 样机 s）+ LYDF 价格表。
依赖方向：normalize → parsing（xlsx_core / parsers_haier / parsers_yr）。"""
from normalize import norm_model, nat_kind
from xlsx_core import col_of, header_map, nc, rows_of, sc


def _pan_of(r):
    """货盘标记（2026-11-09 用户令）：表最后一列没有表头，行里写「皓群货盘」这类字样。
    取该行最后一个非空单元格，内容含「货盘」才算（全国可发列的「不能发/0/广东省内可发」都不会误中）。"""
    for v in reversed(r):
        t = str(v).strip() if v is not None else ""
        if t:
            return t if "货盘" in t else ""
    return ""


def parse_clean(ws, kind):
    """公布版清理明细。kind: 'l'=滞销  's'=样机。"""
    rows = rows_of(ws)
    hi, col = header_map(rows, need=("型号", "品牌"))
    i_mo = col["型号"]
    i_q = col_of(col, "滞销清理数量" if kind == "l" else "样机清理数量")
    i_p = col_of(col, "滞销清理价" if kind == "l" else "样机清理价")
    i_rb = col_of(col, "滞销出库奖励" if kind == "l" else "样机出库奖励", "样机出库存奖励")
    # ⚠ 库存就在这两个 sheet 里（用户明确要求）——滞销看「可用量」，样机看「现存量」，
    #   不再去读「现存量10.4 / 现存量」那两张表
    i_av = col_of(col, "可用量" if kind == "l" else "现存量")
    out = []
    for r in rows[hi + 1:]:
        if not r:
            continue
        mo = sc(i_mo, r)
        if not mo or norm_model(mo) == "型号":
            continue
        if sc(i_q, r) is None and sc(i_p, r) is None:
            continue
        nat_raw, nat_k = nat_kind(sc(col_of(col, "全国可发"), r))
        out.append({
            "kind": kind, "mo": mo,
            "b": sc(col_of(col, "品牌"), r), "cat": sc(col_of(col, "品类"), r),
            "code": sc(col_of(col, "YS物料编码"), r), "n": sc(col_of(col, "YS物料名称"), r),
            "lp": nc(col_of(col, "零售指导价"), r), "nat": nat_raw, "natk": nat_k,
            "q": nc(i_q, r), "p": nc(i_p, r), "rb": nc(i_rb, r), "av": nc(i_av, r),
            "st": sc(col_of(col, "产品状态"), r),
            "hp": _pan_of(r),
        })
    return out


def parse_price(ws):
    """价格表「型号价格表（只看这个）」。r1 是分组标题行，真表头在 r2，数据 r3+。"""
    rows = rows_of(ws)
    hi, col = header_map(rows, need=("型号", "品牌"))
    i_mo = col["型号"]
    out = []
    for r in rows[hi + 1:]:
        if not r:
            continue
        mo = sc(i_mo, r)
        if not mo or norm_model(mo) == "型号":
            continue
        rec = {
            "mo": mo,
            "b": sc(col_of(col, "品牌"), r), "cat": sc(col_of(col, "品类"), r),
            "code": sc(col_of(col, "编码"), r), "n": sc(col_of(col, "名称"), r),
            "lp": nc(col_of(col, "零售指导价"), r),
            # 价格（⚠ 是价格不是数量）
            # 2026-10-10 用户拍板：价格表只读「价格含税」；滞销价格/样机价格不要了
            # （滞销/样机一律只认「公布版-滞销样机清理明细」的清理价 lpz/spz）
            "pt": nc(col_of(col, "价格含税"), r),
            # 库存不再从金山取（2026-10 改版：全部走用友实时接口）
            # 发货
            "ship": sc(col_of(col, "发货区域"), r),
            "from_src": sc(col_of(col, "货来源"), r),
            # 闲鱼
            "xyid": sc(col_of(col, "闲鱼商品ID"), r),
            "xyp": nc(col_of(col, "闲鱼价格"), r),
            "profit": nc(col_of(col, "利润"), r),
            # 补贴
            "s69": sc(col_of(col, "补贴69码"), r),
            "smax": nc(col_of(col, "补贴最高价格"), r),
            "searn": nc(col_of(col, "补贴可赚"), r),
            "suser": nc(col_of(col, "用户补贴金额"), r),
            "base": nc(col_of(col, "裸价"), r),
            "t2": sc(col_of(col, "产品状态"), r),
        }
        if not any(rec.get(k) not in (None, "") for k in
                   ("pt", "s69", "xyp")):
            continue          # 这一行什么都没，跳过
        out.append(rec)
    return out


def _hq_cat_of(mo, name):
    """皓群总表没有品类列：按型号前缀 + YS物料名称推（跟前端 catGroup 同款口径）。"""
    t = str(name or "") + " " + str(mo or "")
    up = str(mo or "").upper()
    if "冰箱" in t or up.startswith("BCD"):
        return "冰箱"
    if "冷柜" in t or "冰柜" in t or up.startswith("BC") or up.startswith("BD"):
        return "冷柜"
    if "洗衣机" in t or "洗烘" in t or up.startswith("XQG") or up.startswith("XQB") or up.startswith("GWT"):
        return "洗衣机"
    if "热水器" in t or "热水" in t or up.startswith("ES") or up.startswith("EC"):
        return "热水器"
    if "空调" in t or up.startswith("KFR") or up.startswith("KFRD"):
        return "空调"
    if "电视" in t or "彩电" in t:
        return "电视"
    if "净水" in t or "净饮" in t or "饮水" in t or "纯水" in t:
        return "净水"
    return ""


def parse_hq_price(ws):
    """「皓群总表」sheet（2026-12-14 用户令：价格表里新加的皓群价格表）。
    列：序号/品牌/YS物料编码/YS物料名称/型号/产品状态/政策类型/供价/直扣/开单价/
        无条件达成裸价/零售指导价/批发价=店长价。
    「批发价=店长价」就是货价（皓群货源的拿货价 → pt，from_src=皓群 → 卡片「价格含税·皓群」，
    库存跟皓群组织的用友走——前端 _zpSrcOk 皓群分流已有，这里只管把价带进来）。
    没填货价的行不进；sheet 名带月份（26.12皓群总表），靠「皓群总表」子串识别。"""
    rows = rows_of(ws)
    hi, col = header_map(rows, need=("型号", "品牌"))
    i_mo = col["型号"]
    i_pt = col_of(col, "批发价=店长价", "批发价")
    out = []
    for r in rows[hi + 1:]:
        if not r:
            continue
        mo = sc(i_mo, r)
        if not mo or norm_model(mo) == "型号":
            continue
        pt = nc(i_pt, r)
        if pt is None:
            continue                    # 没货价的行（纯参考/汇总行）不进
        n = sc(col_of(col, "YS物料名称"), r)
        out.append({
            "kind": None, "mo": mo,
            "b": sc(col_of(col, "品牌"), r), "cat": _hq_cat_of(mo, n),
            "code": sc(col_of(col, "YS物料编码"), r), "n": n,
            "lp": nc(col_of(col, "零售指导价"), r),
            "pt": pt,
            "ship": None, "from_src": "皓群",
            "xyid": None, "xyp": None, "profit": None,
            "s69": None, "smax": None, "searn": None, "suser": None,
            "base": None, "t2": sc(col_of(col, "产品状态"), r),
        })
    return out
