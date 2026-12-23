/**
 * modelookup 账号服务 — Cloudflare Worker + KV
 * =============================================
 * 管理号/子账号 + 逐项权限。所有数据存 KV，免费额度足够用。
 *
 * 部署（dashboard 手动版）：
 *   1. CF 控制台 → Workers & Pages → Create Worker → 名字 modelookup-auth → Deploy
 *   2. 把本文件全部代码粘贴进编辑器覆盖 → Deploy
 *   3. Storage & Databases → KV → Create namespace → 名字 modelookup-users
 *   4. Worker → Settings → Bindings → KV Namespace：变量名 KV，绑上面的 namespace
 *   5. Worker → Settings → Variables → 添加：
 *        ADMIN_USER = boss            （管理号用户名）
 *        ADMIN_PASS = 你的管理密码     （明文，部署后登录会自动转哈希）
 *        SETUP_CODE = 一串随机字符     （首次初始化用，之后可删）
 *   6. 访问 https://modelookup-auth.<你的子域>.workers.dev/ 出现 ok 即部署成功
 *
 * API（全部 JSON）：
 *   POST /login          {u, p}                → {ok, token, role, perm, name}
 *   POST /init           {code}                → 首次初始化（建管理号）
 *   GET  /perm?u=xxx     Header: X-Token       → {ok, role, perm}   （客户端每次启动校验）
 *   POST /changepw       {old, new}            → 改自己密码
 *   GET  /admin/list     Header: X-Token       → {ok, users:[{u, note, disabled, perm}]}
 *   POST /admin/save     {users:[...]}         → 批量保存子账号（权限/备注/停用/新建/改密）
 *                                                管理号 token 才能调。
 */

const PERM_KEYS = [
  "live",        // 库存明细行（各仓）
  "sum",         // 汇总行（正品/样机/次品仓几台）
  "nat",         // 发往（可发区域）
  "code",        // 物料编码行
  "subsidy",     // 补贴栏（69码/售价）
  // 2026-10-30 移除 "xianyu"：电脑端/手机端都没有对应开关，云端存得进但永远勾不上（死键）
  "calc",        // 闲鱼定价计算器 + 标记已发布 + 复制
  "p_mh",        // 拿货价·慧买卖（美的系，也是计算器成本下拉项）
  "p_m2",        // 给二批价（美的系）
  "p_mr",        // 价格取整（美的系）
  "supplier",    // 发货 / 货源（隆阳电器）
  // 价格格逐格权限（2026-10 五次改版：管理号一格一格决定给不给看）
  "p_pt",        // 价格含税（也是计算器成本下拉项）
  // 2026-10-30 移除 "p_np"(滞销价格) / "p_ny"(样机价格)：2026-10-10 用户拍板这两项价格不再显示，
  // 电脑端/手机端都没有开关，留在 worker 里只会让键集对不上（34 vs 31）
  "p_lpz",       // 滞销清理价（也是计算器成本下拉项）
  "p_spz",       // 样机清理价（也是计算器成本下拉项）
  "p_lp",        // 零售指导价
  "p_mp",        // 官网价
  "p_jd",        // 京东价 / 国补后
  "p_lb",        // 滞销出库奖励
  "p_sb",        // 样机出库奖励
  "p_qty",       // 清理数量
  "upd_kdocs",   // 「从金山文档更新数据」按钮
  "upd_yy",      // 「更新实时库存（用友）」按钮
  "addimg",      // 补图 / 导出比价图
  "copy",        // 文案生成（闲鱼/小红书）—— 2026-10-13 漏加导致勾了存不上（同 v2.7.11 updpanel 坑）
  "pubview",     // 「已发布」筛选按钮（看已发布的型号）
  "updpanel",    // 更新面板（型号数/数据/库存时间 + 全部更新）—— v2.7.11 漏加导致勾了存不上，v2.7.12 补
  "pubmeta",     // 发布卡片显示「闲鱼定价 / 发布于」小字（2026-10-09：管理号要看，子用户默认不给、要了再勾）
  "xysj",        // 闲鱼数据（数据管家）入口——主区内嵌显示（2026-10-17；后台入口同日删，键下架）
  "xyops",       // 闲鱼操作链接（编辑/改价/查看/下架）显示开关（2026-10-17）
  "xysoft",      // 闲鱼操作打开方式：勾=软件内嵌（默认），不勾=系统浏览器（2026-10-17）
  "tbyp",        // 婷宝电器优选（出图出文案）入口——内嵌婷宝版文案窗（2026-10-17，独立权限管理号定给谁）
  "kitset",      // 蓝底套图入口（2026-10-23 独立权限开关，原来搭「写文案 copy」的车没法单独关）
  // 2026-11-26 用户令「把这两个也做成权限」：原来写死只渲染给管理号的两颗卡片按钮
  "hjdb",        // 号价对比按钮（看所有人的闲鱼定价对比——勾给谁谁能看，/puball 同步放行）
  "natforce",    // 定死发全国按钮（卡片上把发往定死「全国·100运费」）
];

// 旧权限键 → 新键映射（v2.5 之前的 perm 只存 guide/clear_price 两个粗键）
const PERM_MIGRATE = {
  guide:       ["p_pt", "p_lp", "p_mp", "p_jd"],
  clear_price: ["p_lpz", "p_spz", "p_lb", "p_sb", "p_qty"],
  meidi_cost:  ["p_mh", "p_m2", "p_mr"],
};
function migratePerm(perm) {
  // 2026-10-10 审计修复（静态4）：perm 传字符串/数字会被 Object.assign 拆成下标键，非对象一律归 {}
  const p = Object.assign({}, perm && typeof perm === "object" ? perm : {});
  for (const [oldK, newKeys] of Object.entries(PERM_MIGRATE)) {
    if (oldK in p) {
      const on = !!p[oldK];
      delete p[oldK];
      for (const k of newKeys) if (!(k in p)) p[k] = on;
    }
  }
  return p;
}

// ---- 拿货价加价（2026-11-26 用户令「子用户看不到我的任何加价」）----
// 每个子账号一个 mk（固定金额·元，管理号在账号管理里设）。下发链路在云端就
// 把拿货价六档（pt/lpz/spz/mh/m2/mr）按人改掉——子用户机器落盘的就已经是
// 加过的价，原价根本不下发；加价值本身只走 /mk 给客户端后端，页面永远碰不到。
const MK_KEYS = { pt: 1, lpz: 1, spz: 1, mh: 1, m2: 1, mr: 1 };
function mkPrices(o, mk, depth) {
  if (o == null || (depth = depth || 0) > 8) return o;
  if (Array.isArray(o)) return o.map((x) => mkPrices(x, mk, depth + 1));
  if (typeof o !== "object") return o;
  const out = {};
  for (const k of Object.keys(o)) {
    const v = o[k];
    out[k] = (MK_KEYS[k] && typeof v === "number" && isFinite(v))
      ? v + mk : mkPrices(v, mk, depth + 1);
  }
  return out;
}
// 管理员升级（2026-11-26 用户令）：子账号可升成管理员（全权限·看原价·可管账号）。
// 管理号本体（root）受保护：谁都不能改/删/降。root 判定 = KV root_admin，
// 没有时回退「users 里第一个 admin」（bootstrap 管理号永远最先插入，顺序可靠）。
async function rootAdminName(env, users) {
  try {
    const r = await env.KV.get("root_admin");
    if (r && users[r] && users[r].role === "admin") return r;
  } catch (e) {}
  return Object.keys(users).find((u) => users[u].role === "admin") || "";
}

// 机器专用账号名单（2026-11-26）：/admin/newacct 建的抓取链账号（ci）本来就是 admin，
// 面板现在会把它列出来——身份锁死，防误降级断抓取链。逗号分隔，要加机器号改这里。
const MACH_ACCTS = "ci";

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "Content-Type, X-Token",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
};

const enc = new TextEncoder();
// 2026-10-10 审计修复（S3）：SECRET 缺失时不再退回 ADMIN_PASS 签名（那个组合能被猜出 SECRET 的人伪造）
function hmacKey(env) {
  if (!env.SECRET) throw new Error("SECRET 未配置，拒绝签发/校验 token");
  return env.SECRET;
}
// 2026-10-10 审计修复（静态3）：签名比较改恒时，消计时侧信道
function ctEq(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let r = 0;
  for (let i = 0; i < a.length; i++) r |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return r === 0;
}
// 2026-10-10 审计修复（S4）：对象键名黑名单（__proto__/constructor/prototype 写进对象会原型污染）
const BAD_KEY = /^(__proto__|constructor|prototype)$/;
function safeKey(s, max) {
  s = String(s == null ? "" : s).trim().slice(0, max || 100);
  return BAD_KEY.test(s) ? "" : s;
}
// 2026-10-10 审计修复（G6-G14）：KV 读 JSON 统一兜底——损坏当 fallback + console.error，不再 500 卡死功能
async function getJSON(env, key, fallback) {
  try {
    const raw = await env.KV.get(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch (e) {
    console.error("KV 键 " + key + " JSON 损坏：" + e.message);
    return fallback;
  }
}
// ---------------- KV 隔离缓存（2026-11-13 读额度整改） ----------------
// 免费版 KV 读 10 万/天：多客户端 60s 轮询 /diag /stockmeta /xlsxmeta，每请求现读
// users+maintenance+业务键，实测一天烧 6 万次读触发 CF 警报。这些键本来就低频变更
// （users 改号才动 / stocklive 每小时跑批 / cronlog 一班一条），加 isolate 内 TTL
// 缓存砍 ~90% 读。写路径全部同步失效；跨 isolate / 边缘节点最多 TTL 内旧值
// （users 90s：新建账号后立刻换机登录，极端情况要等一分半）。
const _KVC = new Map();   // 解析值缓存：key -> {exp,v}；裸字符串用 "#raw:"+key
const KV_TTL = { users: 90000, stocklive: 300000, xlsxm: 120000, cronlog: 120000,
                 maintenance: 300000, aikeys: 300000, mpayload: 300000, mhtml: 300000 };
function kvInval(key) { _KVC.delete(key); _KVC.delete("#raw:" + key); }
async function getJSONc(env, key, fallback) {
  const ttl = KV_TTL[key] || 0;
  if (ttl) {
    const hit = _KVC.get(key);
    if (hit && hit.exp > Date.now()) return hit.v;
  }
  const v = await getJSON(env, key, fallback);
  if (ttl) _KVC.set(key, { exp: Date.now() + ttl, v: v });
  return v;
}
async function kvGetc(env, key) {
  const ck = "#raw:" + key;
  const ttl = KV_TTL[key] || 0;
  if (ttl) {
    const hit = _KVC.get(ck);
    if (hit && hit.exp > Date.now()) return hit.v;
  }
  const v = await env.KV.get(key);
  if (ttl) _KVC.set(ck, { exp: Date.now() + ttl, v: v });
  return v;
}
// ---------------- D1：pub_/pubp_ 存取层（2026-10-15 迁移） ----------------
// KV 免费版写 1000/天被批量操作打爆（10-14 迁移 32 并发丢 16 条实锤），且 KV 无原子读改写。
// pub_/pubp_（发布记录/价格镜像，高频写）迁 D1：免费 10 万行写/天（KV 的 100 倍），
// 单行 UPSERT 强一致，同 isolate 还有 withLock 串行 —— 并发覆盖从根上治掉。
// users/xy_/myimgs/snap_ 留 KV（低频写 + 登录态不动）。
// 表结构：store(k TEXT PRIMARY KEY, v TEXT, updated_at INTEGER)，k 与 KV 键名同构（pub_B/pubp_B…）。
// env.DB 未绑（部署漏 binding）→ 退回 KV 不炸；D1 已绑但读写失败 → 抛错，绝不退 KV 读旧数据。
let _d1ok = null;   // null=没试过，true/false=建表结果（每 isolate 一次）
let _d1P = null;    // 初始化中的 Promise（并发安全，见下）
async function d1Init(env) {
  if (_d1ok !== null) return _d1ok;
  /* 2026-11-01 严重修复（并发读空数据实锤）：原来是 `_d1ok=false; await 建表; _d1ok=true`，
     串行调用没事，可一旦同一个请求里并发读（/puball 三账号同时查），后到的调用看到
     _d1ok===false 直接返回「D1 不可用」→ 静默退 KV / 返回 {}：实测 /puball 里 XU 的 20 条
     发布、TB 的 168 条定价全被吞成空，界面看着就是「没发布/没定价」。
     改成共享同一个初始化 Promise：并发的都等这一次建表完，结果一致。 */
  if (!_d1P) {
    _d1P = (async () => {
      try {
        if (!env.DB) { _d1ok = false; return false; }
        await env.DB.prepare("CREATE TABLE IF NOT EXISTS store (k TEXT PRIMARY KEY, v TEXT NOT NULL, updated_at INTEGER)").run();
        _d1ok = true;
        return true;
      } catch (e) {
        _d1ok = false;
        return false;
      }
    })();
  }
  return await _d1P;
}
async function d1Get(env, key, fallback) {
  if (!(await d1Init(env))) return getJSON(env, key, fallback);
  const r = await env.DB.prepare("SELECT v FROM store WHERE k = ?").bind(key).first();
  return r && r.v != null ? JSON.parse(r.v) : fallback;
}
async function d1Put(env, key, obj) {
  const body = JSON.stringify(obj);
  if (!(await d1Init(env))) { await env.KV.put(key, body); return; }
  await env.DB.prepare(
    "INSERT INTO store (k,v,updated_at) VALUES (?,?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated_at=excluded.updated_at"
  ).bind(key, body, Date.now()).run();
}
async function d1Del(env, key) {
  if (!(await d1Init(env))) { await env.KV.delete(key); return; }
  await env.DB.prepare("DELETE FROM store WHERE k = ?").bind(key).run();
}
// 快照用：D1 全表平铺（键就 pub_/pubp_ 每账号一个，量小）；失败返回空数组让快照降级
async function d1List(env) {
  if (!(await d1Init(env))) return [];
  const r = await env.DB.prepare("SELECT k, v FROM store").all();
  return (r.results || []).map((x) => ({ name: x.k, v: x.v }));
}

// ---------------- myimgs 补图行级存储（2026-10-24 D1 化）----------------
// 之前 myimgs = KV 一坨整包（1399 张 / 8.9MB），每次传/删一张 = 读 8.9MB 改一张写 8.9MB——
// 并发覆盖 + 写放大 + 逼近 KV 单值 25MB 上限。现在一图一行 myimg_<卡片key>（值 {b,by}）：
//   · 传图/删图 = 单行 UPSERT/DELETE，原子且并发安全
//   · 读全量分页（D1 单查询响应有上限，1399 行约 8.9MB 一口吞不下）
//   · KV 键 "myimgs" 保留作惰性迁移源（D1 首次读到空时整包搬入），迁移后可手动清掉
//   · env.DB 未绑 → 退 KV 整包（老部署兼容）
const MI_PFX = "myimg_";
// 官网参数行级存储（2026-11-10）：par_<norm型号> 一行一型号，值 {参数名:值}；
// 全量读走前缀分页（同 myimgs 模式，D1 单查询响应有上限）。
const PAR_PFX = "par_";
async function parAll(env) {
  const out = {};
  if (!(await d1Init(env))) return out;
  const PAGE = 150;
  // 2026-12-21 治 D1 读放大：substr() 前缀过滤走不了索引 = 每页全表扫 store（几十次/传图）。
  // 改成主键范围扫描（k >= 前缀 AND k < 前缀上界）+ 游标分页（k > 末键），
  // 每页只读本页行数，不再扫整表。12-21 批量传 205 张补图把 500 万行/天读额度烧穿实锤。
  const HI = PAR_PFX.slice(0, -1) + String.fromCharCode(PAR_PFX.charCodeAt(PAR_PFX.length - 1) + 1);
  let last = null;
  for (;;) {
    const r = last
      ? await env.DB.prepare(
          "SELECT k, v FROM store WHERE k > ? AND k < ? ORDER BY k LIMIT ?"
        ).bind(last, HI, PAGE).all()
      : await env.DB.prepare(
          "SELECT k, v FROM store WHERE k >= ? AND k < ? ORDER BY k LIMIT ?"
        ).bind(PAR_PFX, HI, PAGE).all();
    const rows = r.results || [];
    for (const x of rows) {
      try { out[x.k.slice(PAR_PFX.length)] = JSON.parse(x.v); } catch (e) {}
    }
    if (rows.length < PAGE) break;
    last = rows[rows.length - 1].k;
  }
  return out;
}
async function myimgsD1All(env) {
  const out = {};
  const PAGE = 120;
  // 2026-12-21 同 parAll：substr → 主键范围 + 游标分页（治读放大，见 parAll 注释）
  const HI = MI_PFX.slice(0, -1) + String.fromCharCode(MI_PFX.charCodeAt(MI_PFX.length - 1) + 1);
  let last = null;
  for (;;) {
    const r = last
      ? await env.DB.prepare(
          "SELECT k, v FROM store WHERE k > ? AND k < ? ORDER BY k LIMIT ?"
        ).bind(last, HI, PAGE).all()
      : await env.DB.prepare(
          "SELECT k, v FROM store WHERE k >= ? AND k < ? ORDER BY k LIMIT ?"
        ).bind(MI_PFX, HI, PAGE).all();
    const rows = r.results || [];
    for (const x of rows) {
      try { out[x.k.slice(MI_PFX.length)] = JSON.parse(x.v); } catch (e) {}
    }
    if (rows.length < PAGE) break;
    last = rows[rows.length - 1].k;
  }
  return out;
}
async function myimgsGet(env) {
  if (!(await d1Init(env))) return getJSON(env, "myimgs", {});
  // 2026-12-21：count 同步改主键范围扫描（substr 全表扫同款读放大）
  const n = await env.DB.prepare("SELECT count(*) AS n FROM store WHERE k >= ? AND k < ?").bind(MI_PFX, MI_PFX.slice(0, -1) + String.fromCharCode(MI_PFX.charCodeAt(MI_PFX.length - 1) + 1)).first();
  if (!n || !n.n) {
    const raw = await env.KV.get("myimgs");          // 惰性迁移（只发生一次；之后 KV 键不再被读）
    if (raw) {
      try {
        const obj = JSON.parse(raw);
        if (obj && typeof obj === "object") {
          const ks = Object.keys(obj);
          for (let i = 0; i < ks.length; i += 40) {
            const st = [];
            for (const k of ks.slice(i, i + 40))
              st.push(env.DB.prepare(
                "INSERT INTO store (k,v,updated_at) VALUES (?,?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated_at=excluded.updated_at"
              ).bind(MI_PFX + k, JSON.stringify(obj[k]), Date.now()));
            await env.DB.batch(st);
          }
          return obj;
        }
      } catch (e) {}
    }
    return {};
  }
  return myimgsD1All(env);
}
async function myimgsPut(env, imgs) {               // 整包形态 = 与 D1 现状 diff（行级 upsert/delete）
  if (!(await d1Init(env))) { await env.KV.put("myimgs", JSON.stringify(imgs)); return; }
  const cur = await myimgsD1All(env);
  const st = [];
  for (const [k, v] of Object.entries(imgs)) {
    const s = JSON.stringify(v);
    if (cur[k] === undefined || JSON.stringify(cur[k]) !== s)
      st.push(env.DB.prepare(
        "INSERT INTO store (k,v,updated_at) VALUES (?,?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated_at=excluded.updated_at"
      ).bind(MI_PFX + k, s, Date.now()));
  }
  for (const k of Object.keys(cur))
    if (imgs[k] === undefined)
      st.push(env.DB.prepare("DELETE FROM store WHERE k = ?").bind(MI_PFX + k));
  for (let i = 0; i < st.length; i += 40) await env.DB.batch(st.slice(i, i + 40));
}

// ---------------- 标记发布行级存储（2026-10-15 大改）----------------
// 之前 pub_<u> = 整个账号一坨 JSON，每次标记 = 读整坨改一条写整坨——并发覆盖/写放大/单点损坏
// 三宗罪的根源。现在拆三张表，一条标记一行，写入原子化：
//   marks(u,c,xy,k,t,p,xid)   一条发布记录一行（xy = 闲鱼号|口径组合键，与 blob xys 键同构）
//   markmeta(u,c,k,t,cs_l,cs_v,bn_lb,bn_sb,nat)  型号级镜像（顶层 t/k + cs/bn/nat）
//   prices(u,c,p)             价格镜像（原 pubp_，含没发布过只收过价的历史型号）
// 旧 pub_*/pubp_* blob 迁移后原样留在 store 表当只读备份，worker 不再读写它们。
const MARKS_TABLES_SQL = [
  "CREATE TABLE IF NOT EXISTS marks (u TEXT NOT NULL, c TEXT NOT NULL, xy TEXT NOT NULL, k TEXT, t INTEGER, p REAL, xid TEXT, PRIMARY KEY (u, c, xy))",
  "CREATE TABLE IF NOT EXISTS markmeta (u TEXT NOT NULL, c TEXT NOT NULL, k TEXT, t INTEGER, cs_l TEXT, cs_v REAL, bn_lb INTEGER, bn_sb INTEGER, nat INTEGER, PRIMARY KEY (u, c))",
  "CREATE TABLE IF NOT EXISTS prices (u TEXT NOT NULL, c TEXT NOT NULL, p REAL, PRIMARY KEY (u, c))",
  // 2026-12-19 回收站：发布记录删除前先进这里（兼删除审计），留 60 天可恢复。
  // 12-09 TB「一键取消发布」误删 242 条的事故之后定的规矩。
  "CREATE TABLE IF NOT EXISTS marktrash (u TEXT NOT NULL, c TEXT NOT NULL, xy TEXT NOT NULL, k TEXT, t INTEGER, p REAL, xid TEXT, cs_l TEXT, cs_v REAL, bn_lb INTEGER, bn_sb INTEGER, nat INTEGER, by TEXT, at INTEGER, PRIMARY KEY (u, c, xy, at))"
];
let _marksOK = false;
let _marksP = null;   // 建表 Promise（并发时只建一次，别 6 个查询各建一遍）
async function marksInit(env) {
  if (!(await d1Init(env))) return false;
  if (_marksOK) return true;
  if (!_marksP) {
    _marksP = (async () => {
      for (const s of MARKS_TABLES_SQL) await env.DB.prepare(s).run();
      _marksOK = true;
      return true;
    })().catch((e) => { _marksP = null; throw e; });
  }
  return await _marksP;
}
const DEF_XY = "默认";
// 组装：行 → 与 blob 时代完全同构的 {c: {t,k,cs?,bn?,nat?,xys:{...}}}
async function pubGet(env, u) {
  if (!(await marksInit(env))) return {};
  const out = {};
  // 2026-11-02 治「已发布同步不了」：原来两条查询串行（marks 全表 + markmeta 全表），
  // 单次 /pubsync 光读就 2 个往返。改成并发，少一个 RTT。
  const [ms, mt] = await Promise.all([
    env.DB.prepare("SELECT c, xy, k, t, p, xid FROM marks WHERE u = ?").bind(u).all(),
    env.DB.prepare("SELECT c, k, t, cs_l, cs_v, bn_lb, bn_sb, nat FROM markmeta WHERE u = ?").bind(u).all(),
  ]);
  const meta = {};
  for (const m of mt.results || []) meta[m.c] = m;
  for (const r of ms.results || []) {
    const c = r.c;
    if (!out[c]) {
      const m = meta[c] || {};
      out[c] = { t: +m.t || 0, k: m.k === "s" ? "s" : "l", xys: {} };
      if (m.cs_l != null || m.cs_v != null) out[c].cs = { l: m.cs_l || "", v: m.cs_v == null ? null : +m.cs_v };
      if (m.bn_lb != null || m.bn_sb != null) out[c].bn = { lb: m.bn_lb == null ? 0 : +m.bn_lb, sb: m.bn_sb == null ? 0 : +m.bn_sb };
      if (m.nat != null) out[c].nat = +m.nat;
    }
    const e = { t: +r.t || 0, k: r.k === "s" ? "s" : "l" };
    if (r.p != null && isFinite(+r.p)) e.p = +r.p;
    if (r.xid) e.xid = r.xid;
    out[c].xys[r.xy] = e;
  }
  return out;
}
async function pubGetP(env, u) {
  if (!(await marksInit(env))) return {};
  const out = {};
  const rs = await env.DB.prepare("SELECT c, p FROM prices WHERE u = ?").bind(u).all();
  for (const r of rs.results || []) if (r.p != null && isFinite(+r.p)) out[r.c] = +r.p;
  return out;
}
async function pubpSet(env, u, c, p) {              // 单价镜像 upsert；p 非法 = 删
  if (!(await marksInit(env))) return;
  if (p == null || !isFinite(+p)) { await env.DB.prepare("DELETE FROM prices WHERE u = ? AND c = ?").bind(u, c).run(); return; }
  await env.DB.prepare("INSERT INTO prices (u,c,p) VALUES (?,?,?) ON CONFLICT(u,c) DO UPDATE SET p = excluded.p").bind(u, c, +p).run();
}
/* 2026-11-02 治「已发布同步不了」：/pubsync 带全量 prices（170+ 条），原来逐条 await
   一条一个往返，实测 4~10 秒直接顶穿前端超时被中断。改成一次 batch（D1 单往返）。
   语义不变：仍是 upsert，只是合并成一批发。 */
async function pubpSetMany(env, u, pairs) {         // pairs = [[c, p], ...]
  if (!pairs || !pairs.length) return 0;
  if (!(await marksInit(env))) return 0;
  const stmts = [];
  for (const [c, p] of pairs) {
    if (!c) continue;
    if (p == null || !isFinite(+p)) {
      stmts.push(env.DB.prepare("DELETE FROM prices WHERE u = ? AND c = ?").bind(u, c));
    } else {
      stmts.push(env.DB.prepare("INSERT INTO prices (u,c,p) VALUES (?,?,?) ON CONFLICT(u,c) DO UPDATE SET p = excluded.p").bind(u, c, +p));
    }
  }
  if (!stmts.length) return 0;
  await env.DB.batch(stmts);
  return stmts.length;
}
async function markRowUpsert(env, u, c, xy, e) {    // 一条发布记录 upsert
  if (!(await marksInit(env))) return;
  await env.DB.prepare(
    "INSERT INTO marks (u,c,xy,k,t,p,xid) VALUES (?,?,?,?,?,?,?) ON CONFLICT(u,c,xy) DO UPDATE SET k=excluded.k, t=excluded.t, p=excluded.p, xid=excluded.xid"
  ).bind(u, c, xy, e.k === "s" ? "s" : "l", +e.t || 0,
         (e.p != null && isFinite(+e.p)) ? +e.p : null, e.xid ? String(e.xid).slice(0, 40) : null).run();
}
async function markRowDel(env, u, c, xy) {
  if (!(await marksInit(env))) return;
  await env.DB.prepare("DELETE FROM marks WHERE u = ? AND c = ? AND xy = ?").bind(u, c, xy).run();
}
async function markCardDel(env, u, c) {             // 整卡删除（最后一条取消发布时）
  if (!(await marksInit(env))) return;
  await env.DB.prepare("DELETE FROM marks WHERE u = ? AND c = ?").bind(u, c).run();
  await env.DB.prepare("DELETE FROM markmeta WHERE u = ? AND c = ?").bind(u, c).run();
}
async function markMetaUpsert(env, u, c, m) {       // m = 组装态卡对象（取顶层镜像与 cs/bn/nat）
  if (!(await marksInit(env))) return;
  await env.DB.prepare(
    "INSERT INTO markmeta (u,c,k,t,cs_l,cs_v,bn_lb,bn_sb,nat) VALUES (?,?,?,?,?,?,?,?,?) " +
    "ON CONFLICT(u,c) DO UPDATE SET k=excluded.k, t=excluded.t, cs_l=excluded.cs_l, cs_v=excluded.cs_v, bn_lb=excluded.bn_lb, bn_sb=excluded.bn_sb, nat=excluded.nat"
  ).bind(u, c, m.k === "s" ? "s" : "l", +m.t || 0,
         m.cs ? (m.cs.l || "") : null, m.cs ? (m.cs.v == null ? null : +m.cs.v) : null,
         m.bn ? (isFinite(+m.bn.lb) ? +m.bn.lb : 0) : null, m.bn ? (isFinite(+m.bn.sb) ? +m.bn.sb : 0) : null,
         m.nat == null ? null : +m.nat).run();
}
// ---------- 回收站（2026-12-19）：删除先入 marktrash 留 60 天，可恢复 + 兼删除审计 ----------
const TRASH_DAYS = 60;
async function markTrashAdd(env, u, c, rows, by) {  // rows = [{xy, e, meta}]；meta = 顶层镜像（cs/bn/nat）
  if (!(await marksInit(env))) return;
  const at = Date.now();
  const stmts = [];
  for (const r of rows) {
    if (!r || !r.e || !r.xy) continue;
    const m = r.meta || {};
    stmts.push(env.DB.prepare(
      "INSERT OR REPLACE INTO marktrash (u,c,xy,k,t,p,xid,cs_l,cs_v,bn_lb,bn_sb,nat,by,at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    ).bind(u, c, r.xy, r.e.k === "s" ? "s" : "l", +r.e.t || 0,
           isFinite(+r.e.p) ? +r.e.p : null, r.e.xid ? String(r.e.xid).slice(0, 40) : null,
           m.cs ? (m.cs.l || "") : null, m.cs ? (isFinite(+m.cs.v) ? +m.cs.v : null) : null,
           m.bn ? (isFinite(+m.bn.lb) ? +m.bn.lb : 0) : null, m.bn ? (isFinite(+m.bn.sb) ? +m.bn.sb : 0) : null,
           m.nat == null ? null : (+m.nat === 1 ? 1 : 0), String(by || "").slice(0, 24), at));
  }
  if (stmts.length) await env.DB.batch(stmts);
}
// 老格式（数字 / {t,k}）包上 xys，价从镜像带进默认号（纯函数，迁移/快照也用）
function normMarkG(v, flatP) {
  if (typeof v !== "object" || !v) v = { t: +v || Date.now(), k: "l" };
  if (!v.xys || typeof v.xys !== "object") {
    const d = { t: +v.t || Date.now(), k: v.k === "s" ? "s" : "l", p: isFinite(+flatP) ? +flatP : null };
    v = { t: d.t, k: d.k, xys: { [DEF_XY]: d } };
  }
  return v;
}
async function markUserDel(env, u, by) {            // 删账号时连行级数据一起清（2026-12-19 先整账号入回收站）
  if (!(await marksInit(env))) return;
  try {
    const rs = await env.DB.prepare("SELECT * FROM marks WHERE u = ?").bind(u).all();
    const mts = await env.DB.prepare("SELECT * FROM markmeta WHERE u = ?").bind(u).all();
    const mm = {};
    for (const m of (mts.results || [])) mm[m.c] = m;
    const byCard = {};
    for (const r of (rs.results || [])) (byCard[r.c] = byCard[r.c] || []).push(r);
    for (const [c0, rws] of Object.entries(byCard))
      await markTrashAdd(env, u, c0, rws.map((r) => ({ xy: r.xy, e: r, meta: mm[c0] || {} })), by || "userDel");
  } catch (e) { /* 回收站失败不挡删除 */ }
  await env.DB.prepare("DELETE FROM marks WHERE u = ?").bind(u).run();
  await env.DB.prepare("DELETE FROM markmeta WHERE u = ?").bind(u).run();
  await env.DB.prepare("DELETE FROM prices WHERE u = ?").bind(u).run();
}
// blob → 行（restore / 迁移用；替换式导入一张卡的所有行 + 镜像）
async function pubImport(env, u, blobMarks, ts) {
  if (!(await marksInit(env))) return;
  for (const [c0, v] of Object.entries(blobMarks || {})) {
    const c = safeKey(c0, 100);
    if (!c) continue;
    const m = normMarkG(v, null);
    if (!(+m.t || 0)) m.t = ts || Date.now();       // 归一化补的时间戳不落库成假数据
    await env.DB.prepare("DELETE FROM marks WHERE u = ? AND c = ?").bind(u, c).run();
    for (const [xy, e] of Object.entries(m.xys || {})) await markRowUpsert(env, u, c, xy, e);
    await markMetaUpsert(env, u, c, m);
  }
}
async function pubpImport(env, u, prices) {
  if (!(await marksInit(env))) return;
  for (const [c0, p] of Object.entries(prices || {})) {
    const c = safeKey(c0, 100);
    if (!c) continue;
    await pubpSet(env, u, c, isFinite(+p) ? +p : null);
  }
}
// 2026-10-10 审计修复（G15/并发）：进程内 async 锁——同 isolate 的读改写操作串行化，消并发丢更新。
// Cloudflare Worker 同一 isolate 串行处理请求，但 fetch 是异步交错执行的，全路由套一把锁最稳。
let _lock = Promise.resolve();
function withLock(fn) {
  const run = _lock.then(fn, fn);
  _lock = run.then(function () {}, function () {});
  return run;
}
async function sha256hex(s) {
  const h = await crypto.subtle.digest("SHA-256", enc.encode(s));
  return [...new Uint8Array(h)].map(b => b.toString(16).padStart(2, "0")).join("");
}
async function hmac(key, msg) {
  const k = await crypto.subtle.importKey("raw", enc.encode(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", k, enc.encode(msg));
  return [...new Uint8Array(sig)].map(b => b.toString(16).padStart(2, "0")).join("");
}
const J = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json", ...CORS } });
const jerr = (msg, status = 400) => J({ ok: false, msg }, status);

// 2026-11-05 增量同步用：单个 xlsx 的内容指纹。
// 为什么不用 crypto.subtle.digest：整包 20MB base64，Workers 的 CPU 限额扛不住（免费档 10ms）。
// 采样步长 997 的 FNV-1a（约 2 万次循环 + 长度），表格改一行必然同时改长度或改动命中点。
function cheapHash(s) {
  s = String(s || "");
  const n = s.length;
  let h = 2166136261 >>> 0;
  for (let i = 0; i < n; i += 997) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619) >>> 0;
  }
  // 头尾再各掺 64 字符（改标题/表尾这类小改动也能抓）
  const a = s.slice(0, 64), b = s.slice(-64);
  for (let i = 0; i < a.length; i++) { h ^= a.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
  for (let i = 0; i < b.length; i++) { h ^= b.charCodeAt(i) * 31; h = Math.imul(h, 16777619) >>> 0; }
  return n.toString(36) + "-" + h.toString(36);
}

// ---------------- token ----------------
// 2026-10-10 审计修复（静态2）：token 里烤进密码版本号 pv——改密码后旧 token（含被偷的）全部作废。
// 旧格式 3 段（u|exp|sig，无 pv）兼容读取：视为 pv="0"，等价于用户从未改过密。
async function makeToken(env, u, pv, permanent) {
  /* 2026-11-09：permanent=true 发永久令牌（exp 记 "0"，checkToken 不做过期判断）。
     只给「机器专用账号」（CI 抓取链）用——人用的令牌仍然 30 天 + 客户端自动续期，
     因为永久令牌一旦泄漏等于永久授权。 */
  const exp = permanent ? "0" : String(Date.now() + 30 * 86400 * 1000);
  const payload = u + "|" + exp + "|" + String(pv || 0);
  const sig = await hmac(hmacKey(env), payload);
  return btoa(unescape(encodeURIComponent(payload + "|" + sig)));
}
/* 读 token 里的 exp（不解签名，只给「还剩几天 / 是否永久」这类本机判断用） */
function tokenExp(token) {
  try {
    const raw = decodeURIComponent(escape(atob(token)));
    const parts = raw.split("|");
    if (parts.length !== 3 && parts.length !== 4) return null;
    return parts[1];
  } catch (e) { return null; }
}
async function checkToken(env, token, users) {
  try {
    const raw = decodeURIComponent(escape(atob(token)));
    const parts = raw.split("|");
    if (parts.length !== 3 && parts.length !== 4) return null;
    const u = parts[0], exp = parts[1];
    const pv = parts.length === 4 ? parts[2] : "0";
    const sig = parts[parts.length - 1];
    if (exp !== "0" && parseInt(exp) < Date.now()) return null;   // "0" = 永久令牌
    const want = await hmac(hmacKey(env),
      u + "|" + exp + (parts.length === 4 ? "|" + pv : ""));
    if (!ctEq(sig, want)) return null;
    const user = users ? users[u] : null;
    if (user && String(user.pv || 0) !== pv) return null;   // 改密后旧 token 作废
    return u;
  } catch (e) { return null; }
}

// ---------------- KV helpers ----------------
const K_USERS = "users";     // { [u]: {ph, salt, role, note, disabled, perm, pv} }
async function getUsers(env) {
  return getJSONc(env, K_USERS, {});
}
async function putUsers(env, users) {
  await env.KV.put(K_USERS, JSON.stringify(users));
  kvInval(K_USERS);
}
// ---------------- 密码加固（2026-10-13，免费档方案） ----------------
// 裸 SHA-256(salt+pw) 撞库成本太低 → PBKDF2-SHA256。格式烤进 ph 字段：
//   新格式 "pbkdf2$<iter>$<salt>$<hex>"；老格式就是裸 hex，登录成功时静默升级（不惊动用户）。
// 免费套餐每次请求 10ms CPU：1 万次迭代走 WebCrypto 原生实现实测毫秒级，余量足；
// OWASP 推荐的 21 万次要付费版（默认 30s CPU）才跑得动——哪天升 ¥36 只改下面这一个数。
const PBKDF2_ITER = 10000;
async function pbkdf2hex(p, saltHex, iter) {
  const salt = new Uint8Array(saltHex.match(/.{2}/g).map(h => parseInt(h, 16)));
  const key = await crypto.subtle.importKey("raw", enc.encode(p), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations: iter }, key, 256);
  return [...new Uint8Array(bits)].map(b => b.toString(16).padStart(2, "0")).join("");
}
// 老格式密码 → 新格式（换个新盐；pv 不动，已登录的 token 不掉线）
async function upgradePw(env, users, u, p) {
  const user = users[u];
  if (!user || String(user.ph || "").startsWith("pbkdf2$")) return;
  const salt2 = crypto.randomUUID().replaceAll("-", "");
  user.salt = salt2;
  user.ph = "pbkdf2$" + PBKDF2_ITER + "$" + salt2 + "$" + (await pbkdf2hex(p, salt2, PBKDF2_ITER));
  await putUsers(env, users);
}
async function verifyPw(user, p) {
  const ph = String(user.ph || "");
  if (ph.startsWith("pbkdf2$")) {
    const parts = ph.split("$");                       // [pbkdf2, iter, salt, hex]
    if (parts.length !== 4 || !/^\d+$/.test(parts[1])) return false;
    try { return (await pbkdf2hex(p, parts[2], +parts[1])) === parts[3]; } catch (e) { return false; }
  }
  const h = await sha256hex(user.salt + p);
  return h === ph;
}

// ---------- CF Cron 兜底派班（2026-10-30 方案B'：本机优先，云端兜底）----------
// 本机触发器（ModelLookupDataTrigger）是主力；CF cron 每班【延后 10 分钟】醒做兜底：
//   ① 查该 workflow 最近 run：创建时间 ≥ 班点（= 醒点-10min）→ 本机/手动已按过，跳过不双按
//   ② 本班没有 run = 本机触发走不了 → runner 在线派本机抓；明确离线（电脑关机）
//      → dispatch mode=cloud 派 GitHub 云 runner 抓（yml 里 pull-*-cloud job）
// 四条 cron 与本机 _trigger_data.py 同表再 +10 分钟（CF cron 走 UTC，北京 = UTC+8）：
//   kd  "50 0-15 * * *"    班点北京 8:40–23:40 每小时 → 兜底 :50（金山价格）
//   yy  "40 2 * * *"       班点北京 10:30 → 兜底 10:40（用友库存）
//   yy  "10 5,7 * * *"     班点北京 13:00 / 15:00 → 兜底 :10
//   yy  "10,40 8-15 * * *" 班点北京 16:00–23:30 半时轮 → 兜底 :10/:40
// 日志写 KV cronlog（最近40条），/cistatus 带回软件更新面板。
const CRON_WF_MAP = {
  "50 0-15 * * *": "kdocs-cloud-data.yml",
  "40 2 * * *": "yonyou-cloud-stock.yml",
  "10 5,7 * * *": "yonyou-cloud-stock.yml",
  "10,40 8-15 * * *": "yonyou-cloud-stock.yml"
};

async function cronRunnerOnline(env) {
  try {
    const r = await fetch("https://api.github.com/repos/BAO-Ww/modelookup/actions/runners?per_page=20",
      { headers: { "Authorization": "Bearer " + (env.GH_TOKEN || ""),
                   "User-Agent": "modelookup-worker", "Accept": "application/vnd.github+json" } });
    if (!r.ok) return null;                        // 查不动（权限/抖动）→ 不拦班，照派
    const d = await r.json();
    return (d.runners || []).some(x => x.status === "online");
  } catch (e) { return null; }
}

async function cronDispatch(env, wf, cloud) {
  try {
    const r = await fetch(
      "https://api.github.com/repos/BAO-Ww/modelookup/actions/workflows/" + wf + "/dispatches",
      { method: "POST",
        headers: { "Authorization": "Bearer " + (env.GH_TOKEN || ""),
                   "User-Agent": "modelookup-worker", "Accept": "application/vnd.github+json",
                   "Content-Type": "application/json" },
        body: JSON.stringify(cloud ? { ref: "main", inputs: { mode: "cloud" } }
                                   : { ref: "main" }) });
    return r.status === 204;
  } catch (e) { return false; }
}

async function cronLog(env, line) {
  try {
    let lg = [];
    try { lg = JSON.parse((await kvGetc(env, "cronlog")) || "[]"); } catch (e) {}
    lg.push(line);
    while (lg.length > 40) lg.shift();
    await env.KV.put("cronlog", JSON.stringify(lg));
    kvInval("cronlog");
  } catch (e) {}
}

async function cronTick(controller, env) {
  const bj = new Date(Date.now() + 8 * 3600000);   // 北京墙钟（UTC+8 平移后取 ISO 字段）
  const tag = bj.toISOString().slice(5, 16).replace("T", " ");
  const wf = CRON_WF_MAP[controller.cron];
  if (!wf) { await cronLog(env, tag + " 未识别的班次 " + controller.cron); return; }
  // 兜底判定：查最近一次 run，创建时间 ≥ 班点（now-10min）= 本机已按过 → 跳过（含手动「全部更新」）
  let lastAt = 0, lastEv = "";
  try {
    const r = await fetch(
      "https://api.github.com/repos/BAO-Ww/modelookup/actions/workflows/" + wf + "/runs?per_page=1",
      { headers: { "Authorization": "Bearer " + (env.GH_TOKEN || ""),
                   "User-Agent": "modelookup-worker", "Accept": "application/vnd.github+json" } });
    if (r.ok) {
      const run = ((await r.json()).workflow_runs || [])[0];
      if (run) { lastAt = new Date(run.created_at).getTime(); lastEv = run.event || ""; }
    }
  } catch (e) {}
  const cutoff = Date.now() - 12 * 60000;          // 班点-2min（2026-10-30 实测本机钟快 ~75s，
                                                   // kdocs@17:40 的 run 落在班点前 18s——窗口放宽到 12min 才兜得住）
  if (lastAt >= cutoff) {
    await cronLog(env, tag + " " + wf + " 本班已有run(" + (lastEv || "?") + ")，本机优先跳过");
    return;
  }
  const online = await cronRunnerOnline(env);
  if (online === false) {
    // 本机 runner 明确离线（电脑关机）→ 派 GitHub 云 runner 抓（2026-10-30 用户令
    // 「抓取的动作本机抓取不了了就走 GitHub 抓取，优先走我本机的」）
    const ok = await cronDispatch(env, wf, true);
    await cronLog(env, tag + " " + wf + " 本机离线→云runner兜底" + (ok ? "已派" : "派发失败"));
    return;
  }
  const ok = await cronDispatch(env, wf, false);   // 在线/状态未知 → 派本机（本机优先）
  await cronLog(env, tag + " " + wf + " 本机兜底" + (ok ? "已派" : "派发失败") +
                (online === null ? "（runner状态未知照派本机）" : ""));
}

export default {
  async fetch(request, env, ctx) {
    if (request.method === "OPTIONS") return new Response(null, { headers: CORS });
    const url = new URL(request.url);
    const path = url.pathname;
    // 维护开关（2026-10-15）：KV 键 "maintenance" = "1" 时断所有用户读写（存储手术/升级用）。
    // 只放行 /appcheck、/appdl（无副作用的版本检查与下载）；其余一律 503，客户端显示维护中。
    // 解除：删掉 KV 里的 maintenance 键即可（运维口 /admin/restore 同权限级别，不暴露到前端）。
    if (path !== "/appcheck" && path !== "/appdl") {
      try {
        if ((await kvGetc(env, "maintenance")) === "1")
          return jerr("系统维护中（正在升级存储），请几分钟后重试", 503);
      } catch (e) {}
    }
    try {
      if (ctx) ctx.waitUntil(dailySnap(env));   // 每日 users 快照（当天首次请求触发，不挡响应）
      // 全路由串行化（审计 G15）：读改写型操作（pub/pubsync/admin/save/myimgs…）不再有并发丢更新
      return await withLock(() => route(request, env, path, ctx));
    }
    catch (e) { return jerr("服务异常：" + e.message, 500); }
  },

  // CF Cron 兜底入口（2026-10-30 方案B'）：本机优先，班点+10min 才醒做兜底
  async scheduled(controller, env, ctx) {
    try { await cronTick(controller, env); }
    catch (e) { try { await cronLog(env, "cron 异常：" + (e.message || e)); } catch (e2) {} }
  }
};

// 每日快照（2026-10-13 起做 users；2026-10-14 体检 P1-D4 扩到业务核心；2026-10-24 扩 myimgs）：
// 当天第一个请求把 users + 全部 pub_/pubp_/xy_ + myimgs 图池整包
// 写进 snap_YYYYMMDD，只留最近 7 份（按键名日期清旧的）。写量 2 次/天，额度无压力。
// myimgs 已 D1 行级化（myimg_* 行），快照时组装回整包 ~9MB < KV 25MB 单值上限。
// 兼容：旧快照是 users 裸串、新快照是 {users:..., pub_B:...} 对象，恢复口两样都认。
// 就算忘了手动 /admin/backup，也永远有一周的滚动恢复点。
let _snapDay = null;
async function dailySnap(env) {
  const today = new Date().toISOString().slice(0, 10).replaceAll("-", "");
  if (_snapDay === today) return;
  _snapDay = today;
  try {
    if ((await env.KV.get("snap_last")) === today) return;
    const users = await env.KV.get(K_USERS);
    if (users == null) return;                        // 还没 init 过，没得备
    const snap = { users };
    for (const pre of ["xy_"]) {                      // xy_ 留 KV（低频写）；pub_/pubp_ 已迁 D1，从下面补进来
      const lst = await env.KV.list({ prefix: pre });
      for (const k of (lst.keys || [])) {
        try {
          const v = await env.KV.get(k.name);
          if (v != null) snap[k.name] = v;
        } catch (e) {}                                // 单键读失败跳过，别拖垮整个快照
      }
    }
    try {
      for (const u of Object.keys(JSON.parse(users))) {   // pub_/pubp_ 已行级化：按账号现组装成 blob 形态进快照
        try { snap["pub_" + u] = JSON.stringify(await pubGet(env, u)); } catch (e) {}
        try { snap["pubp_" + u] = JSON.stringify(await pubGetP(env, u)); } catch (e) {}
      }
    } catch (e) { console.error("快照取行级数据失败（降级只备 KV）：" + e.message); }
    // myimgs 图池进快照（2026-10-24）：D1 行级读全量组装，整包 ~9MB < KV 25MB 单值上限
    try {
      const mi = await myimgsGet(env);
      if (Object.keys(mi).length) snap["myimgs"] = JSON.stringify(mi);
    } catch (e) { console.error("快照收 myimgs 失败（跳过）：" + e.message); }
    await env.KV.put("snap_" + today, JSON.stringify(snap));
    await env.KV.put("snap_last", today);
    const cutoff = new Date(Date.now() - 8 * 86400000).toISOString().slice(0, 10).replaceAll("-", "");
    const lst = await env.KV.list({ prefix: "snap_" });
    for (const k of (lst.keys || [])) {
      const d = k.name.slice(5);
      if (/^\d{8}$/.test(d) && d <= cutoff) await env.KV.delete(k.name);   // snap_last 不匹配 8 位日期，天然不动
    }
    // 回收站清仓（2026-12-19）：marktrash 只留 60 天，到期随每日快照顺手清
    try {
      if (await marksInit(env))
        await env.DB.prepare("DELETE FROM marktrash WHERE at < ?").bind(Date.now() - TRASH_DAYS * 86400000).run();
    } catch (e2) { console.error("回收站清仓失败：" + e2.message); }
  } catch (e) { console.error("每日快照失败：" + e.message); }
}

async function route(request, env, path, ctx) {
  // 2026-10-12 修复：/appcheck /appdl 用 url.searchParams 取 ?plat=，但 url 从未在
  // route() 作用域定义（它定义在外层 fetch 里）→ 检查更新必抛「url is not defined」
  const url = new URL(request.url);
  // ---------- 首次初始化 ----------
  if (path === "/init" && request.method === "POST") {
    const b = await request.json().catch(() => ({}));
    if (!env.SETUP_CODE || b.code !== env.SETUP_CODE) return jerr("初始化码不对", 403);
    // 审计（静态8）：init 成功后记 inited，之后拒绝再次 init——就算 users KV 被清空，
    // 持有 SETUP_CODE 的人也不能用 env.ADMIN_PASS 重建设同样密码的管理号。
    // 万一真要重置：到 CF 控制台把 KV 键 inited 删掉再 init。
    if ((await env.KV.get("inited")) === "1") return jerr("已初始化过，如确需重置请到 CF 控制台删 KV 键 inited", 403);
    const users = await getUsers(env);
    if (users[env.ADMIN_USER]) {
      await env.KV.put("inited", "1");
      return J({ ok: true, msg: "已有管理号，跳过" });
    }
    const salt = crypto.randomUUID().replaceAll("-", "");
    users[env.ADMIN_USER] = {
      ph: "pbkdf2$" + PBKDF2_ITER + "$" + salt + "$" + (await pbkdf2hex(env.ADMIN_PASS, salt, PBKDF2_ITER)),
      salt, role: "admin", note: "管理号", disabled: false, perm: {}, pv: 0,
    };
    await putUsers(env, users);
    await env.KV.put("inited", "1");
    return J({ ok: true });
  }

  // ---------- 登录 ----------
  if (path === "/login" && request.method === "POST") {
    const b = await request.json().catch(() => ({}));
    const u = String(b.u || "").trim(), p = String(b.p || "");
    if (!u || !p) return jerr("账号和密码都要填");
    // 审计（静态1）防爆破：按「账号+天」计失败次数，一天错 10 次锁 1 小时（KV 尽力而为）
    const day = new Date().toISOString().slice(0, 10);
    const fk = "faillog_" + safeKey(u, 24);   // 审计（2026-10-26）：u 未过滤可造无限 KV 键烧写额度
    const fl = await getJSON(env, fk, { d: "", n: 0, lock: 0 });
    if (fl.d === day && fl.n >= 10) {
      if (Date.now() < (fl.lock || 0))
        return jerr("失败次数过多，请 " + Math.ceil((fl.lock - Date.now()) / 60000) + " 分钟后再试", 429);
      fl.n = 0; fl.lock = 0;                     // 锁期满，重新计数
    }
    const users = await getUsers(env);
    const user = users[u];
    if (!user || user.disabled) return jerr("账号不存在或已停用", 403);
    if (!(await verifyPw(user, p))) {
      if (fl.d !== day) { fl.d = day; fl.n = 0; }
      fl.n++;
      if (fl.n >= 10) fl.lock = Date.now() + 3600000;
      try { await env.KV.put(fk, JSON.stringify(fl)); } catch (e) {}
      return jerr("密码不对", 403);
    }
    try { await env.KV.delete(fk); } catch (e) {}   // 登录成功清失败计数
    /* 密码加固（2026-10-13）：老格式（裸 SHA-256）登录成功这一次静默升级成 PBKDF2，用户无感 */
    if (!String(user.ph || "").startsWith("pbkdf2$")) {
      try { await upgradePw(env, users, u, p); } catch (e) { console.error("密码升级失败：" + e.message); }
    }
    const token = await makeToken(env, u, user.pv);
    return J({ ok: true, token, u, role: user.role || "sub",
               perm: user.role === "admin" ? {} : migratePerm(user.perm) });
  }

  // ---------- 手机版 H5（2026-10-12）：/m 出页面（免登录，登录框在页面里） ----------
  if (path === "/m" && request.method === "GET") {
    const html = await kvGetc(env, "mhtml");
    if (!html) return jerr("手机版还没上云", 404);
    /* 2026-11-18 16:05 终版：max-age=3600 + 客户端版本检测的组合在 iOS 独立模式打转
       （缓存旧条目刷不掉 → 每次冷启动都「有新版」→ 更新白屏 → 下次又是旧页）。
       回退 no-store 每次拿最新页，永远没有更新提示；打开稍慢由页面启动屏（蓝屏转圈）盖住。 */
    return new Response(html, { headers: { "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "no-store, must-revalidate", ...CORS } });
  }

  // ---------- 苹果主屏图标 /appicon（2026-11-18）：apple-touch-icon 用，180x180 PNG base64 内嵌 ----------
  if (path === "/appicon" && request.method === "GET") {
    const bin = atob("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");
    const arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return new Response(arr, { headers: { "Content-Type": "image/png", "Cache-Control": "public, max-age=86400", ...CORS } });
  }

  // ---------- iPhone 引导页 /ios（2026-11-18 用户选 A 方案）：免登录，教加主屏幕（苹果不给网页自动装图标，只能引导） ----------
  if (path === "/ios" && request.method === "GET") {
    const iosHtml = '<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">'
      + '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
      + '<title>型号查询 · iPhone 安装</title>'
      + '<style>body{margin:0;background:#f4f6fa;font-family:-apple-system,"PingFang SC",sans-serif;color:#1c2733}'
      + '.wrap{max-width:420px;margin:0 auto;padding:28px 18px 40px}'
      + 'h1{font-size:22px;margin:0 0 4px} .sub{color:#7a8699;font-size:13px;margin-bottom:22px}'
      + '.st{background:#fff;border-radius:14px;padding:14px 16px;margin-bottom:12px;box-shadow:0 1px 4px rgba(20,30,50,.06)}'
      + '.st b{display:block;font-size:15px;margin-bottom:6px}'
      + '.st p{margin:0;font-size:13.5px;line-height:1.7;color:#4a5568}'
      + '.n{display:inline-block;width:22px;height:22px;border-radius:50%;background:#2e6be6;color:#fff;text-align:center;line-height:22px;font-size:13px;margin-right:8px}'
      + '.go{display:block;text-align:center;background:#2e6be6;color:#fff;text-decoration:none;font-size:16px;font-weight:700;border-radius:12px;padding:13px 0;margin:22px 0 10px}'
      + '.tip{font-size:12px;color:#9aa6b8;text-align:center;line-height:1.7}'
      + '#wx{display:none;background:#fff7e6;border:1px solid #f0c060;border-radius:12px;padding:12px 14px;font-size:13px;color:#8a5b00;margin-bottom:14px}</style></head><body><div class="wrap">'
      + '<h1>iPhone 安装「型号查询」</h1><div class="sub">两分钟搞定，装完跟 APP 一样用</div>'
      + '<div id="wx">⚠ 你现在是在微信里看这个页面——微信里装不了。请点右上角「…」→ 选「在 Safari 中打开」，再用下面步骤。</div>'
      + '<div class="st"><b><span class="n">1</span>先用 Safari 打开本页</b><p>点页面最下面的蓝色按钮进入登录页。如果已经登录过，直接进列表。</p></div>'
      + '<div class="st"><b><span class="n">2</span>点 Safari 底部中间的「分享」按钮</b><p>就是那个 □↑ 方框加箭头的图标（在地址栏旁边）。</p></div>'
      + '<div class="st"><b><span class="n">3</span>选「添加到主屏幕」</b><p>在弹出的菜单里往下找，点「添加到主屏幕」，再点右上「添加」。</p></div>'
      + '<div class="st"><b><span class="n">4</span>完成 ✓</b><p>桌面出现「型号查询」图标，点开就是全屏 APP 的样子，数据秒开（第二次起不用等）。</p></div>'
      + '<a class="go" id="gom" href="/m">打开型号查询 ›</a>'
      + '<div class="tip">苹果的安全策略不允许网页自动往桌面加图标，所以装这一下要手动点——一次就好，装完不用再管。<br>安卓手机不用看这页，直接装 APK 就行。</div>'
      + '<script>if(!(/iPhone|iPad|iPod/i.test(navigator.userAgent))){document.getElementById("wx").style.display="block";document.getElementById("wx").textContent="⚠ 这页是给 iPhone 用的——当前设备不像 iPhone/iPad。安卓直接装 APK 就行。"}if(/MicroMessenger/i.test(navigator.userAgent)){document.getElementById("wx").style.display="block";}<\/script>'
      + '</div></body></html>';
    return new Response(iosHtml, { headers: { "Content-Type": "text/html; charset=utf-8", ...CORS } });
  }

  // 2026-10-13 手机端真软件化：CI 打 APK 时用 X-Cloud-Key 烤数据快照进包
  // （正常用户走下面登录态的同路径，互不影响）
  if (path === "/mpayload" && request.method === "GET") {
    const ck = env.CLOUD_KEY;
    if (ck && (request.headers.get("X-Cloud-Key") || "") === ck) {
      const v0 = await kvGetc(env, "mpayload");
      if (!v0) return jerr("手机端数据还没上云", 404);
      return new Response(v0, { headers: { "Content-Type": "application/json; charset=utf-8", ...CORS } });
    }
  }

  // ---------- 官网图库（2026-11-10 任务25：R2 直读，免登录） ----------
  // GET /kitimg2/<型号>/<子目录/文件名>  → R2 桶 modelookup-img 的 gw/<型号>/... 对象。
  // 免登录放行（同 /m 先例）：官网图本来就是公开的产品图，客户端 <img> 走本地
  // /api/kitimg 代理时不必带 token；边缘可缓存。写入口在门禁后的 /kitup。
  if (path.startsWith("/kitimg2/") && request.method === "GET") {
    if (!env.IMG) return jerr("图库未启用（worker 缺 IMG binding）", 503);
    const rel = decodeURIComponent(path.slice("/kitimg2/".length));
    if (!rel || rel.includes("..")) return jerr("bad path", 400);
    try {
      // Range 支持（2026-11-12）：客户端拉 AI 抠图模型 u2net.partN 用 Range 逐片下，
      // R2 get 原生支持 {range:{offset,length}}；不带 Range 照旧全量。
      let opts, roff = 0, rend = null;
      const rng = request.headers.get("Range") || "";
      const m = /^bytes=(\d+)-(\d*)$/.exec(rng);
      if (m) {
        roff = Number(m[1]);
        rend = m[2] ? Number(m[2]) : null;
        opts = { range: { offset: roff, length: rend !== null ? rend - roff + 1 : undefined } };
      }
      // Range 越界先探明大小直接回 416，别让 R2 get 抛异常变 500
      //（2026-11-12：客户端按整包偏移请求分片时全线 500，排查半天才定位到这）
      if (opts) {
        const head = await env.IMG.head(rel);
        if (!head) return jerr("no such image", 404);
        if (roff >= head.size) {
          return new Response(null, {
            status: 416,
            headers: { "Content-Range": "bytes */" + head.size, ...CORS },
          });
        }
        if (rend !== null && rend >= head.size) {
          rend = head.size - 1;
          opts.range.length = rend - roff + 1;
        }
      }
      const obj = await env.IMG.get(rel, opts);
      if (!obj) return jerr("no such image", 404);
      const h = { "Cache-Control": "public, max-age=86400", ...CORS };
      const ct = obj.httpMetadata && obj.httpMetadata.contentType;
      if (ct) h["Content-Type"] = ct;
      if (opts && obj.range) {
        const end2 = rend !== null ? rend : obj.size - 1;
        h["Content-Range"] = "bytes " + roff + "-" + end2 + "/" + obj.size;
        return new Response(obj.body, { status: 206, headers: h });
      }
      return new Response(obj.body, { headers: h });
    } catch (e) { return jerr("图库读取失败：" + e.message, 500); }
  }

  // GET /kitidx?m=<型号> → {ok, model, keys:["官网/01.png", "src_2.jpg", ...]}
  // 2026-11-10 用户令「顺序错了，是先去 R2 云端找没有再去爬」：客户端抓素材前先问一句
  // 云端有没有这个型号的图，有就直接拉下来出图，绝不白爬一遍。官网抓不动时云端图是
  // 唯一活路（leader.com.cn 整站 403、连 CF 边缘 fetch 都 522 实锤，真浏览器也进不去）。
  // 免登录放行（同 /kitimg2：官网图本来就是公开产品图）；边缘缓存 5 分钟，
  // 客户端只在「本地无图」时问一次，量很小。
  if (path === "/kitidx" && request.method === "GET") {
    if (!env.IMG) return jerr("图库未启用（worker 缺 IMG binding）", 503);
    const m = (url.searchParams.get("m") || "").trim();
    if (!m || m === "." || m === ".." || /[\\:*?"<>|\x00-\x1f]/.test(m) || m.length > 80)
      return jerr("型号不合法", 400);
    const pre = m + "/";
    const keys = [];
    let cursor = undefined;
    for (let i = 0; i < 6; i++) {
      const lst = await env.IMG.list({ prefix: pre, limit: 1000, cursor });
      for (const o of (lst.objects || [])) {
        const k = String(o.key || "").slice(pre.length);
        if (k) keys.push(k);
      }
      if (!lst.truncated || !lst.cursor) break;
      cursor = lst.cursor;
    }
    return new Response(JSON.stringify({ ok: true, model: m, keys }), {
      headers: {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "public, max-age=300",
        ...CORS,
      },
    });
  }

  // GET /imgpx?u=<图片URL> → 由 CF 边缘代拉海尔系图床（2026-11-10）
  // 背景：本机/机场出口 IP 被网宿按 IP 段封死——image.leader.com.cn 与 image.haier.com
  // 一个 403、一个 TCP RST，换节点/换 UA/真浏览器/多 DNS 全试过无解。CF 出口与我们完全
  // 不同，可能就是那条活路。**严格 host 白名单**（只放行海尔系图床），绝不做开放代理
  // （开放代理会被秒滥用、也会连累 worker 域名）。结果进边缘缓存 7 天，同一张图只回源一次。
  if (path === "/imgpx" && request.method === "GET") {
    const u = (url.searchParams.get("u") || "").trim();
    if (!u) return jerr("缺 u 参数", 400);
    let t;
    try { t = new URL(u); } catch (e) { return jerr("u 不是合法 URL", 400); }
    if (t.protocol !== "https:" && t.protocol !== "http:") return jerr("只支持 http(s)", 400);
    const host = t.hostname.toLowerCase();
    const ALLOW = ["image.haier.com", "image.leader.com.cn", "image.casarte.com",
                   "www.haier.com", "www.leader.com.cn", "www.casarte.com",
                   "dms.haier.net"];
    const okHost = ALLOW.some(h => host === h || host.endsWith("." + h.replace(/^www\./, "")));
    if (!okHost) return jerr("域名不在白名单：" + host, 403);
    // 走 CF 缓存：同一 URL 只回源一次
    const cache = caches.default;
    const ck = new Request(t.toString(), { method: "GET" });
    let hit = null;
    try { hit = await cache.match(ck); } catch (e) { hit = null; }
    if (hit) return hit;
    let r;
    try {
      r = await fetch(t.toString(), {
        headers: {
          "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 " +
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
          "Referer": t.origin + "/",
          "Accept": "image/avif,image/webp,image/png,image/*,*/*;q=0.8",
          "Accept-Language": "zh-CN,zh;q=0.9",
        },
        redirect: "follow",
      });
    } catch (e) { return jerr("回源失败：" + e.message, 502); }
    if (!r.ok) return jerr("图床返回 " + r.status + "（" + t.hostname + "）", r.status === 404 ? 404 : 502);
    const h = new Headers();
    h.set("Content-Type", r.headers.get("Content-Type") || "image/jpeg");
    const cl = r.headers.get("Content-Length");
    if (cl) h.set("Content-Length", cl);
    h.set("Cache-Control", "public, max-age=604800");
    h.set("Access-Control-Allow-Origin", "*");
    const out = new Response(r.body, { status: 200, headers: h });
    try { await cache.put(ck, out.clone()); } catch (e) {}
    return out;
  }

  // ---------- 救火通道（2026-10-13）：users 账本整包恢复 ----------
  // POST /admin/restore，鉴权走 X-Cloud-Key（CI 同款，范本就是上面的 /mpayload）。
  // 故意不用登录态：要用它的场景恰恰是「账本坏了谁都登不进去」，要求先登录等于
  // 把钥匙锁在屋里。配套 GET /admin/backup（登录态，在下面门禁之后）导出快照。
  if (path === "/admin/restore" && request.method === "POST") {
    const ck = env.CLOUD_KEY;
    if (!ck || (request.headers.get("X-Cloud-Key") || "") !== ck) return jerr("没有权限", 403);
    const snap = await request.json().catch(() => null);
    if (!snap || typeof snap !== "object" || Array.isArray(snap))
      return jerr("body 应为 users 对象，或每日快照整包 {users:..., pub_B:...}");
    // 2026-10-14 兼容两种快照形态：旧=users 裸对象；新={users:..., pub_/pubp_/xy_ 各键}
    let usersObj = snap, extra = null;
    if (snap.users != null) {
      try {
        usersObj = typeof snap.users === "string" ? JSON.parse(snap.users) : snap.users;
      } catch (e) { return jerr("快照 users 字段解析失败"); }
      extra = snap;
    }
    if (!usersObj || typeof usersObj !== "object" || Array.isArray(usersObj))
      return jerr("快照里没有合法的 users 对象");
    for (const [u0, x] of Object.entries(usersObj)) {
      if (!String(u0).trim() || !x || typeof x !== "object" ||
          !String(x.ph || "") || !String(x.salt || ""))
        return jerr("快照里「" + u0 + "」缺 ph/salt，拒绝整包恢复（不覆盖现有账本）");
    }
    await env.KV.put(K_USERS, JSON.stringify(usersObj));
    kvInval(K_USERS);
    await env.KV.put("inited", "1");
    let nBiz = 0;
    if (extra) {
      for (const [k, v] of Object.entries(extra)) {
        if (k === "users") continue;
        if (k === "myimgs") {
          // 2026-10-24：myimgs 图池恢复（写 R2 主存；R2 未绑退 KV）
          try {
            const o = typeof v === "string" ? JSON.parse(v) : v;
            if (o && typeof o === "object" && !Array.isArray(o)) { await myimgsPut(env, o); nBiz++; }
          } catch (e) {}
          continue;
        }
        if (!/^(pub_|pubp_|xy_)/.test(k) || typeof v !== "string") continue;
        try {
          // 2026-10-15 行级化：恢复口把 blob 拆成行导入（marks/markmeta/prices），不再整包覆盖
          if (/^pubp_/.test(k)) await pubpImport(env, k.slice(5), JSON.parse(v));
          else if (/^pub_/.test(k)) await pubImport(env, k.slice(4), JSON.parse(v));
          else await env.KV.put(k, v);                                        // xy_ 留 KV
          nBiz++;
        } catch (e) {}
      }
    }
    return J({ ok: true, msg: "已恢复 " + Object.keys(usersObj).length + " 个账号"
      + (nBiz ? " + " + nBiz + " 个业务键（发布/定价/闲鱼号）" : "") + "，inited 已重设" });
  }

  const token = request.headers.get("X-Token") || "";
  const usersGate = await getUsers(env);       // 审计（G2/G3）：所有带 token 接口统一校验账号还在、没停用
  const who = await checkToken(env, token, usersGate);
  if (!who) return jerr("登录已过期，请重新登录", 401);
  if (!usersGate[who]) return jerr("账号不存在或已删除，请重新登录", 403);
  if (usersGate[who].disabled) return jerr("账号已停用", 403);

  // 在线心跳已彻底下线（2026-10-10 深夜，用户最终拍板不要了）：
  // KV 免费额度 1000 写/天，心跳哪怕 60 分钟节流也是纯开销，砍掉写入口零成本。

  // ---------- 启动校验 / 权限拉取 ----------
  if (path === "/perm" && request.method === "GET") {
    const users = await getUsers(env);
    const user = users[who];
    if (!user || user.disabled) return jerr("账号不存在或已停用", 403);
    return J({ ok: true, u: who, role: user.role || "sub",
               perm: user.role === "admin" ? {} : migratePerm(user.perm) });
  }

  // ---------- AI 密钥下发（2026-11-12） ----------
  // 背景：硅基流动/智谱 key 原先硬编码在 app/pei_core.py、app/copywriter.py，随公开仓库
  // 明文暴露，被 GitHub 爬虫抓走跑 DeepSeek 烧钱（11-11 账单实锤：deepseek-v4.1-flash）。
  // 改法：key 只存云端（KV 键 aikeys），客户端登录后按需拉一次并缓存本机，仓库零明文。
  // GET  /aikey        Header: X-Token → {ok, sf, glm, ts}
  // POST /admin/aikey  {sf, glm}，仅管理号；字段传空=保留原值
  if (path === "/aikey" && request.method === "GET") {
    const ak = await getJSONc(env, "aikeys", {});
    if (!ak.sf && !ak.glm) return jerr("云端还没配 AI 密钥", 404);
    return J({ ok: true, sf: ak.sf || "", glm: ak.glm || "", ts: ak.ts || 0 });
  }
  if (path === "/admin/aikey" && request.method === "POST") {
    const users = await getUsers(env);
    const me = users[who];
    if (!me || me.role !== "admin") return jerr("只有管理号能改", 403);
    const b = await request.json().catch(() => ({}));
    const cur = await getJSONc(env, "aikeys", {});
    const sf = String(b.sf || "").trim() || cur.sf || "";
    const glm = String(b.glm || "").trim() || cur.glm || "";
    try { await env.KV.put("aikeys", JSON.stringify({ sf, glm, ts: Date.now() })); kvInval("aikeys"); }
    catch (e) { return jerr("写 KV 失败：" + e.message, 500); }
    return J({ ok: true, sf: sf.slice(0, 6) + "…" + sf.slice(-4),
               glm: glm.slice(0, 6) + "…" });
  }

  // ---------- 令牌自动续期（2026-11-09） ----------
  // 背景：令牌 30 天到期 → 用户/子账号每 30 天被踢一次（CI 更惨，直接断数据）。
  // 客户端在「剩 7 天内」或启动时调这里，用当前有效令牌换一枚新的（同账号同密码版本）。
  // 永久令牌（exp="0"）续出来的还是永久，不会因为续期降级。
  if (path === "/renew" && request.method === "POST") {
    const users = await getUsers(env);
    const me = users[who];
    if (!me) return jerr("账号不存在", 403);
    const oldExp = tokenExp(token) || "";
    const token2 = await makeToken(env, who, me.pv, oldExp === "0");
    return J({ ok: true, token: token2, u: who, permanent: oldExp === "0",
               exp: tokenExp(token2) });
  }

  // 管理号发永久令牌（2026-11-09）：只给机器专用账号用（CI 抓取链）。
  // 发完在 GitHub Secrets 里替换 CLOUD_TOKEN 即可；令牌与密码版本绑定，改密自动作废。
  if (path === "/admin/permtoken" && request.method === "POST") {
    const me = usersGate[who];
    if (!me || me.role !== "admin") return jerr("只有管理号能发永久令牌", 403);
    const b = await request.json().catch(() => ({}));
    const tu = String(b.u || "").trim();
    if (!tu) return jerr("要指定账号");
    const users = await getUsers(env);
    const tgt = users[tu];
    if (!tgt) return jerr("账号不存在：" + tu);
    const token2 = await makeToken(env, tu, tgt.pv, true);
    return J({ ok: true, u: tu, token: token2, permanent: true });
  }

  // 管理号建「机器专用账号」（2026-11-09）：CI 抓取链要管理号权限（/kdauth /xlsxcloud /stockcloud
  // 都只认 admin），但它的令牌必须是永久的，所以不能跟人用的号共用。
  // 只新建，绝不覆盖已有账号（同名直接拒），密码同样走 PBKDF2。
  if (path === "/admin/newacct" && request.method === "POST") {
    const me = usersGate[who];
    if (!me || me.role !== "admin") return jerr("只有管理号能建号", 403);
    const b = await request.json().catch(() => ({}));
    const nu = String(b.u || "").trim(), np = String(b.p || "");
    const role = b.role === "admin" ? "admin" : "sub";
    if (!/^[A-Za-z0-9_\-\u4e00-\u9fa5]{2,20}$/.test(nu)) return jerr("账号名不合法（2-20位字母数字中文）");
    if (BAD_KEY.test(nu)) return jerr("账号名不合法");
    if (np.length < 4) return jerr("密码至少 4 位");
    const users = await getUsers(env);
    if (users[nu]) return jerr("账号已存在：" + nu + "（不会覆盖）");
    const salt = crypto.randomUUID().replaceAll("-", "");
    users[nu] = { salt, role, note: String(b.note || "").slice(0, 50),
                  disabled: false, perm: {},
                  ph: "pbkdf2$" + PBKDF2_ITER + "$" + salt + "$" + (await pbkdf2hex(np, salt, PBKDF2_ITER)),
                  pv: 0 };
    await putUsers(env, users);
    return J({ ok: true, u: nu, role });
  }

  // 管理号「我的显示开关」上云（2026-10-09）：跟账号走，换电脑登录不用重弄
  // KV: selfhide_<u> = { 权限key: true(=隐藏) }；子账号无此设置（显示由管理号 perm 管）
  if (path === "/selfhide" && request.method === "GET") {
    const users = await getUsers(env);
    const me = users[who];
    if (!me || me.role !== "admin") return jerr("只有管理号有显示开关", 403);
    const r = await env.KV.get("selfhide_" + who);
    let hide = {};
    try { hide = r ? JSON.parse(r) : {}; } catch (e) {}
    return J({ ok: true, hide: hide && typeof hide === "object" ? hide : {} });
  }
  if (path === "/selfhide" && request.method === "POST") {
    const users = await getUsers(env);
    const me = users[who];
    if (!me || me.role !== "admin") return jerr("只有管理号有显示开关", 403);
    const b = await request.json().catch(() => ({}));
    if (!b.hide || typeof b.hide !== "object") return jerr("参数错误");
    await env.KV.put("selfhide_" + who, JSON.stringify(b.hide));
    return J({ ok: true });
  }

  // /presence 接口已随心跳一起下线（2026-10-10 深夜）：
  // 没有写入口了，读出来也全是死数据。旧客户端模板对 404 有 .catch + 空值兜底，不会崩。

  if (path === "/changepw" && request.method === "POST") {
    const b = await request.json().catch(() => ({}));
    const users = await getUsers(env);
    const user = users[who];
    if (!user) return jerr("账号不存在", 403);
    if (!(await verifyPw(user, String(b.old || "")))) return jerr("旧密码不对", 403);
    const np = String(b.new || "");
    if (np.length < 4) return jerr("新密码至少 4 位");
    await upgradePw(env, users, who, np);   // 新密码直接存 PBKDF2 新格式（2026-10-13）
    user.pv = (user.pv || 0) + 1;      // 审计（静态2）：密码版本号 +1，旧 token 全部作废，客户端自动重新登录
    await putUsers(env, users);
    return J({ ok: true });
  }

  // ---------- 救火通道（2026-10-13）：users 账本整包导出 ----------
  // GET /admin/backup，管理号登录态。导出的文件配合 POST /admin/restore 用；
  // 平时也可以直接对着每日快照 snap_* 键（见 dailySnap）手动抄。
  if (path === "/admin/backup" && request.method === "GET") {
    const me = usersGate[who];
    if (!me || me.role !== "admin") return jerr("只有管理号能导出", 403);
    return new Response(JSON.stringify(usersGate, null, 2), {
      headers: {
        "Content-Type": "application/json; charset=utf-8",
        "Content-Disposition": 'attachment; filename="users-backup-' + new Date().toISOString().slice(0, 10) + '.json"',
        ...CORS,
      },
    });
  }

  // ---------- 管理号：批量保存 ----------
  if (path === "/admin/save" && request.method === "POST") {
    const users = await getUsers(env);
    const me = users[who];
    if (!me || me.role !== "admin") return jerr("只有管理号能改", 403);
    const b = await request.json().catch(() => ({}));
    const list = Array.isArray(b.users) ? b.users : [];
    // 防误删保护：云端明明有子账号、请求却一个都没带（多半是面板没加载出来）→ 拒绝保存
    const subCount = Object.values(users).filter((x) => x.role !== "admin").length;
    if (subCount > 0 && list.length === 0) return jerr("请求里一个账号都没有，疑似面板没加载好，已拒绝保存");
    // 2026-11-26 管理员升级：root（管理号本体）谁都不能动；升上去的管理员可改可降
    const rootAdm = await rootAdminName(env, users);
    for (const it of list) {
      const u = String(it.u || "").trim();
      if (!u || u === who) continue;
      // 审计（S4）：__proto__/constructor/prototype 当用户名会原型污染整个 users 对象
      if (BAD_KEY.test(u)) return jerr("用户名「" + u + "」不合法");
      if (!/^[A-Za-z0-9_\-\u4e00-\u9fa5]{2,20}$/.test(u)) return jerr("用户名「" + u + "」不合法（2-20位字母数字中文）");
      const cur = users[u] || {
        salt: crypto.randomUUID().replaceAll("-", ""), role: "sub",
        ph: "", note: "", disabled: false, perm: {},
      };
      if (u === rootAdm) continue;             // 管理号本体不可改（原「admin 不可改」的收窄版）
      const _mach = MACH_ACCTS.split(",").map((s) => s.trim()).includes(u);
      if (it.pw) {                              // 传了密码 = 新建/改密
        if (String(it.pw).length < 4) return jerr(u + " 的密码至少 4 位");
        // 2026-11-04 P1-3：管理号新建/改密改 PBKDF2（原来裸 SHA-256，与登录路径不一致）
        const s2 = crypto.randomUUID().replaceAll("-", "");
        cur.salt = s2;
        cur.ph = "pbkdf2$" + PBKDF2_ITER + "$" + s2 + "$" + (await pbkdf2hex(String(it.pw), s2, PBKDF2_ITER));
      }
      if (!cur.ph) return jerr(u + " 还没设密码");
      cur.note = String(it.note || "").slice(0, 50);
      cur.disabled = !!it.disabled;
      const perm = {};
      for (const k of PERM_KEYS) perm[k] = !!(it.perm && it.perm[k]);
      cur.perm = perm;
      // 拿货价加价（2026-11-26）：固定金额·元，0=不加；管理员恒不生效（/mk 恒回 0）
      const _mk = Math.max(0, Math.min(100000, Number(it.mk) || 0));
      cur.mk = Math.round(_mk * 100) / 100;
      // 升级/降级管理员：只认面板明确传来的 adm（老客户端不带就保持原状，防误降）；
      // 机器账号（ci）身份锁死永远 admin——抓取链 /kdauth /xlsxcloud /stockcloud 只认 admin
      if (it.adm !== undefined && !_mach) cur.role = it.adm ? "admin" : "sub";
      if (_mach) cur.role = "admin";
      users[u] = cur;
    }
    // 删除：列表里消失的旧子账号 → 移除并清掉 TA 的发布记录/定价/补图残留
    // 审计（S5）防误删补齐：原来只拦「list 全空」，list=[自己] 这类「面板少渲染」场景会把
    // 全部子账号连 pub_/pubp_ 删光。现在只要删名单非空就要求 confirm:true 明确确认。
    const keep = new Set(list.map((it) => String(it.u || "").trim()));
    // 2026-11-26：升上去的管理员也允许删（原来一刀切排除所有 admin）；root 仍排除
    const doomed = Object.keys(users).filter((u) => u !== rootAdm && u !== who && !keep.has(u));
    if (doomed.length && b.confirm !== true)
      return jerr("本次保存将删除子账号：" + doomed.join(", ") + "。如果是误操作请检查面板；确认要删请带 confirm:true", 400);
    for (const u of doomed) {
      delete users[u];
      await d1Del(env, "pub_" + u);      // 行级化后这里只是残留备份 blob，一并清
      await d1Del(env, "pubp_" + u);
      await markUserDel(env, u, who);    // 行级三表按账号清（2026-12-19 起先进回收站，审计记操作人）
    }
    await putUsers(env, users);
    return J({ ok: true, deleted: doomed });
  }

  if (path === "/admin/list" && request.method === "GET") {
    const users = await getUsers(env);
    const me = users[who];
    if (!me || me.role !== "admin") return jerr("只有管理号能看", 403);
    // 2026-11-26：升上去的管理员也列出来（root 本体仍不列）；带 mk（加价）和 adm（身份）
    const rootAdm = await rootAdminName(env, users);
    const out = Object.entries(users).filter(([u]) => u !== rootAdm)
      .map(([u, x]) => ({ u, note: x.note || "", disabled: !!x.disabled,
                          hasPw: !!x.ph, perm: x.perm || {},
                          mk: +x.mk || 0, adm: x.role === "admin",
                          mach: MACH_ACCTS.split(",").map((s) => s.trim()).includes(u) }));
    return J({ ok: true, keys: PERM_KEYS, users: out });
  }

  // 拿货价加价查询（2026-11-26）：只给客户端后端用（带 token 的本机服务），
  // 页面 JS 永远不调这个——加价值对子用户页面零暴露（用户铁律）。
  if (path === "/mk" && request.method === "GET") {
    const users = await getUsers(env);
    const me = users[who];
    const mk = (me && me.role !== "admin") ? Math.max(0, +me.mk || 0) : 0;
    return J({ ok: true, mk });
  }

  // ---------- 发布记录（云端，跟账号走，换电脑登录也在） ----------
  // 2026-10-15 行级化：读写已搬到顶层行级助手（marks/markmeta/prices 三表），这里只是薄壳。
  // 数据形态与 blob 时代同构：{型号: {t,k,cs?,bn?,nat?,xys:{闲鱼号|口径: {t,k,p,xid?}}}}
  const DEF_XY = "默认";
  const pubTs = (v) => (typeof v === "object" && v ? (+v.t || 0) : (+v || 0));
  async function getPub(u) {
    return pubGet(env, u);
  }
  async function getPubP(u) {
    return pubGetP(env, u);
  }
  // 顶层镜像重算：取 xys 里最新一条的 t/k/p
  function markTop(m) {
    let lt = 0, lk = "l", lp = null;
    for (const e of Object.values(m.xys)) {
      const tt = +e.t || 0;
      if (tt >= lt) { lt = tt; lk = e.k === "s" ? "s" : "l"; lp = isFinite(+e.p) ? +e.p : null; }
    }
    m.t = lt || Date.now(); m.k = lk;
    return m;
  }
  // 老格式（数字 / {t,k}）包上 xys，价从 pubp_ 带进默认号
  function normMark(v, flatP) {
    if (typeof v !== "object" || !v) v = { t: +v || Date.now(), k: "l" };
    if (!v.xys || typeof v.xys !== "object") {
      const d = { t: +v.t || Date.now(), k: v.k === "s" ? "s" : "l", p: isFinite(+flatP) ? +flatP : null };
      v = { t: d.t, k: d.k, xys: { [DEF_XY]: d } };
    }
    return v;
  }
  async function getPubN(u) {
    const m = await getPub(u), pp = await getPubP(u), out = {};
    for (const [c, v] of Object.entries(m)) out[c] = normMark(v, pp[c]);
    return out;
  }

  // 自己的发布记录（带各自的闲鱼定价）
  if (path === "/pub" && request.method === "GET") {
    return J({ ok: true, marks: await getPubN(who), prices: await getPubP(who) });
  }
  // 标记/取消一条：{c, on, k: 'l'|'s', p: 闲鱼定价(可选), xy: 闲鱼号(可选，缺省=默认), cs: {l,v} 成本口径(可选，2026-10-13)}
  //   2026-10-14 管理号代管：带 u=子账号 → 改 TA 的发布记录（仅管理号）；
  //   ponly=true → 只改价不动口径/时间；xidonly=true → 只写/删闲鱼ID
  if (path === "/pub" && request.method === "POST") {
    const b = await request.json().catch(() => ({}));
    const c = safeKey(b.c, 100);                       // 审计（G1/S4）：长度上限 + 键名黑名单
    if (!c) return jerr("型号不能为空");
    let target = who;
    if (b.u) {
      if (usersGate[who].role !== "admin") return jerr("只有管理号能改别人的发布记录", 403);
      const tu = safeKey(b.u, 24);
      if (!tu) return jerr("用户名不合法");
      target = tu;
    }
    const xy = safeKey(b.xy, 24) || DEF_XY;
    const marks = await getPub(target);                // 行级组装（读便宜，写才是原子的）
    if (b.on === false) {
      const cur = marks[c];
      // 指了号且还有多条 → 只删那一条；否则整条删（老客户端行为不变）
      if (cur && typeof cur === "object" && cur.xys && Object.keys(cur.xys).length > 1 && cur.xys[xy]) {
        await markTrashAdd(env, target, c, [{ xy, e: cur.xys[xy], meta: cur }], who);  // 2026-12-19 先入回收站
        delete cur.xys[xy];
        markTop(cur);
        marks[c] = cur;
        await markRowDel(env, target, c, xy);          // 行级：只删那一行
        await markMetaUpsert(env, target, c, cur);     // 顶层镜像跟新
        // pubp_ 镜像跟到剩余最新一条的价（没价就删镜像）
        const rest = Object.values(cur.xys).sort((a, z) => (+z.t || 0) - (+a.t || 0))[0] || null;
        await pubpSet(env, target, c, rest && isFinite(+rest.p) ? +rest.p : null);
      } else {
        // 2026-12-19 整卡删除前整卡入回收站（含各号行 + 镜像）
        if (cur && cur.xys) await markTrashAdd(env, target, c, Object.entries(cur.xys).map(([x0, e]) => ({ xy: x0, e, meta: cur })), who);
        await markCardDel(env, target, c);             // 行级：整卡删除（记录行 + 镜像行）
        await pubpSet(env, target, c, null);           // 2026-10-10 新规矩：取消发布，定价一并清掉
      }
    } else {
      const now = Date.now();
      const k = b.k === "s" ? "s" : "l";
      const cur = normMark(marks[c], (await getPubP(target))[c]);
      // 只删/写闲鱼ID（2026-10-14）：不动口径、不动时间、不动价
      if (b.xidonly) {
        const e = cur.xys[xy];
        if (!e) return jerr("没有这条发布记录");
        if (b.xid) e.xid = String(b.xid).trim().slice(0, 40); else delete e.xid;
        await markRowUpsert(env, target, c, xy, e);    // 行级：只动这一行的 xid
        return J({ ok: true });
      }
      // 只改价（2026-10-14 管理号在子用户发布视图里改价）：不动口径、不动记录时间
      if (b.ponly) {
        const keys = Object.keys(cur.xys);
        if (!keys.length) return jerr("该型号还没有发布记录");
        const e = cur.xys[xy] || keys.map(x => cur.xys[x]).sort((a, z) => (+z.t || 0) - (+a.t || 0))[0];
        if (!isFinite(+b.p)) return jerr("价格不对");
        e.p = +b.p;
        await markRowUpsert(env, target, c, xy, e);    // 行级：只动这一行的价
        const lt = Object.values(cur.xys).sort((a, z) => (+z.t || 0) - (+a.t || 0))[0];
        await pubpSet(env, target, c, lt && isFinite(+lt.p) ? +lt.p : null);
        return J({ ok: true });
      }
      // 成本口径跟发布记录走（2026-10-13 用户定稿）：搭车存，旧客户端发的没这字段自动跳过
      if (b.cs && typeof b.cs === "object" && !Array.isArray(b.cs))
        cur.cs = { l: safeKey(b.cs.l, 40) || "", v: isFinite(+b.cs.v) ? +b.cs.v : null };
      // 2026-10-13 修「价格乱跳」：请求没带 p（客户端本地没价，绝不能发 null 抹价）
      // → 保留该号现价；明确带了数字才盖，显式 null 才清（弹窗必填价路径不受影响）
      const oldE = cur.xys[xy];
      const np = b.p === undefined
        ? (oldE && isFinite(+oldE.p) ? +oldE.p : null)
        : (isFinite(+b.p) ? +b.p : null);
      // 闲鱼ID（2026-10-13）：带了就存（截40位），没带保留这条原本的——改价/改口径不抹ID
      const nxid = b.xid === undefined
        ? (oldE && oldE.xid != null ? String(oldE.xid).slice(0, 40) : null)
        : (b.xid ? String(b.xid).trim().slice(0, 40) : null);
      // 2026-11-25 用户令「已发布修改不重新排序」：重标同一条记录（改价/改ID/同号换口径搬家）
      // 保留第一次发布的时间——客户端已发布列表按首发布时间排序，t 一盖卡片就跳位。
      // 客户端搬家（老键删、落新键）时带 pt=老记录的 t，只认过去的时间戳（防未来时间灌入）；
      // 不带 pt 就看同键旧记录 oldE——有就沿用它的 t；全新发布才盖 now。
      const _pt = (isFinite(+b.pt) && +b.pt > 0 && +b.pt <= now + 60000) ? +b.pt : 0;
      const ne = { t: _pt || (oldE && +oldE.t) || now, k, p: np };
      if (nxid) ne.xid = nxid;
      cur.xys[xy] = ne;
      markTop(cur);
      marks[c] = cur;
      await markRowUpsert(env, target, c, xy, ne);     // 行级：这一行 upsert（原子）
      await markMetaUpsert(env, target, c, cur);       // 顶层镜像 + cs/bn/nat
      if (isFinite(np)) await pubpSet(env, target, c, +np);
    }
    return J({ ok: true });
  }
  // ---------- 回收站（2026-12-19）：GET 看删除记录，POST /trash/rest 恢复 ----------
  // GET /trash[?u=子账号(仅管理号)] → {cards: {c: [{xy,k,t,p,xid,cs,bn,nat,by,at}]}, days: 60}
  if (path === "/trash" && request.method === "GET") {
    let target = who;
    if (url.searchParams.get("u")) {
      if (usersGate[who].role !== "admin") return jerr("只有管理号能看别人的回收站", 403);
      target = safeKey(url.searchParams.get("u"), 24) || who;
    }
    if (!(await marksInit(env))) return J({ ok: true, cards: {}, days: TRASH_DAYS });
    const rs = await env.DB.prepare("SELECT * FROM marktrash WHERE u = ? ORDER BY at DESC LIMIT 5000").bind(target).all();
    const cards = {};
    for (const r of (rs.results || [])) {
      (cards[r.c] = cards[r.c] || []).push({
        xy: r.xy, k: r.k, t: +r.t || 0, p: isFinite(+r.p) ? +r.p : null, xid: r.xid || null,
        cs: r.cs_l ? { l: r.cs_l, v: r.cs_v } : null,
        bn: (r.bn_lb != null || r.bn_sb != null) ? { lb: r.bn_lb || 0, sb: r.bn_sb || 0 } : null,
        nat: r.nat == null ? null : +r.nat, by: r.by || "", at: +r.at || 0,
      });
    }
    return J({ ok: true, cards, days: TRASH_DAYS });
  }
  // POST /trash/rest {c?（不传=全部）, u?(仅管理号)} → 恢复到发布记录。
  // 同 (c,xy) 多次删除取最新一次；当前 marks 里还挂着的 xy 不覆盖（防旧档盖新标）。
  if (path === "/trash/rest" && request.method === "POST") {
    const b = await request.json().catch(() => ({}));
    let target = who;
    if (b.u) {
      if (usersGate[who].role !== "admin") return jerr("只有管理号能恢复别人的记录", 403);
      target = safeKey(b.u, 24) || who;
    }
    if (!(await marksInit(env))) return jerr("回收站没就绪");
    const wantC = b.c ? safeKey(b.c, 100) : null;
    const rs = await env.DB.prepare("SELECT * FROM marktrash WHERE u = ? ORDER BY at DESC LIMIT 5000").bind(target).all();
    const live = new Set(((await env.DB.prepare("SELECT c, xy FROM marks WHERE u = ?").bind(target).all()).results || [])
      .map((r) => r.c + "|" + r.xy));
    const seen = new Set(); const pick = []; const metaSample = {};
    for (const r of (rs.results || [])) {
      if (wantC && r.c !== wantC) continue;
      const key = r.c + "|" + r.xy;
      if (seen.has(key) || live.has(key)) continue;
      seen.add(key); pick.push(r);
      if (!metaSample[r.c]) metaSample[r.c] = r;   // 该卡删除时点最新的镜像（cs/bn/nat）
    }
    if (!pick.length) return J({ ok: true, restored: 0, cards: [] });
    const now = Date.now();
    const stmts = [];
    for (const r of pick) {
      stmts.push(env.DB.prepare("INSERT OR REPLACE INTO marks (u,c,xy,k,t,p,xid) VALUES (?,?,?,?,?,?,?)")
        .bind(target, r.c, r.xy, r.k === "s" ? "s" : "l", +r.t || now, isFinite(+r.p) ? +r.p : null, r.xid || null));
      stmts.push(env.DB.prepare("DELETE FROM marktrash WHERE u = ? AND c = ? AND xy = ?").bind(target, r.c, r.xy));
    }
    await env.DB.batch(stmts);
    // 顶层镜像 + 定价镜像跟到恢复后的最新一条（cs/bn/nat：现存镜像优先，缺了用删除时点快照补）
    for (const c0 of Object.keys(metaSample)) {
      const rows = ((await env.DB.prepare("SELECT * FROM marks WHERE u = ? AND c = ?").bind(target, c0).all()).results || [])
        .sort((a, z) => (+z.t || 0) - (+a.t || 0));
      if (!rows.length) continue;
      const newest = rows[0];
      const m = normMark({ t: newest.t, k: newest.k, xys: {} }, null);
      for (const r of rows) m.xys[r.xy] = { t: +r.t || 0, k: r.k === "s" ? "s" : "l", p: isFinite(+r.p) ? +r.p : null, ...(r.xid ? { xid: r.xid } : {}) };
      const mt0 = (await env.DB.prepare("SELECT * FROM markmeta WHERE u = ? AND c = ?").bind(target, c0).first()) || null;
      const ts0 = metaSample[c0];
      const src = mt0 || ts0;
      if (src) {
        if (src.cs_l) m.cs = { l: src.cs_l, v: isFinite(+src.cs_v) ? +src.cs_v : null };
        if (src.bn_lb != null || src.bn_sb != null) m.bn = { lb: isFinite(+src.bn_lb) ? +src.bn_lb : 0, sb: isFinite(+src.bn_sb) ? +src.bn_sb : 0 };
        if (src.nat != null) m.nat = +src.nat === 1 ? 1 : 0;
      }
      markTop(m);
      await markMetaUpsert(env, target, c0, m);
      await pubpSet(env, target, c0, isFinite(+newest.p) ? +newest.p : null);
    }
    return J({ ok: true, restored: pick.length, cards: Object.keys(metaSample) });
  }
  // 整包合并（登录后把本机旧记录并上云端）：{marks: {c: {t,k} | {t,k,xys}}, prices: {c: 价}, xyp: {c: {号: 价}}}
  if (path === "/pubsync" && request.method === "POST") {
    const b = await request.json().catch(() => ({}));
    if (Array.isArray(b.prices)) return jerr("prices 格式错误（应为对象）");   // 审计：数组下标会被当型号
    // 2026-11-02：两读并发（原来串行，单次同步多花一个 RTT）
    const [marks, pp0] = await Promise.all([getPub(who), getPubP(who)]);
    const pendP = {};        // 待写单价镜像（最后一次性 batch，别再逐条 await）
    const inc = b.marks && typeof b.marks === "object" && !Array.isArray(b.marks) ? b.marks : {};
    for (const [c0, v] of Object.entries(inc)) {
      const c = safeKey(c0, 100);
      if (!c) continue;                                // 审计（S4）：脏键直接丢
      if (v && typeof v === "object" && v.xys && typeof v.xys === "object" && Object.keys(v.xys).length) {
        // 新客户端：逐号并（只新盖旧，不删云端已有号）
        const cur = normMark(marks[c], pp0[c]);
        let touched = false;
        for (const [x0, e] of Object.entries(v.xys)) {
          const x = safeKey(x0, 24);
          if (!x || !e || typeof e !== "object") continue;
          if (!cur.xys[x] || (+cur.xys[x].t || 0) < (+e.t || 0)) {
            const ne = { t: +e.t || Date.now(), k: e.k === "s" ? "s" : "l", p: isFinite(+e.p) ? +e.p : null };
            if (e.xid) ne.xid = String(e.xid).trim().slice(0, 40);   // 闲鱼ID跟着记录走（2026-10-13）
            cur.xys[x] = ne;
            await markRowUpsert(env, who, c, x, ne);   // 行级：一条一行，天然原子
            touched = true;
          }
        }
        if (v.cs && typeof v.cs === "object" && !Array.isArray(v.cs))
          cur.cs = { l: safeKey(v.cs.l, 40) || "", v: isFinite(+v.cs.v) ? +v.cs.v : null };
        if (touched || v.cs) {
          markTop(cur);
          marks[c] = cur;
          await markMetaUpsert(env, who, c, cur);      // 顶层镜像 + cs 跟行级走
        }
      } else {
        // 老客户端：并进默认号
        const t = pubTs(v) || Date.now();
        const k = typeof v === "object" && v ? (v.k === "s" ? "s" : "l") : "l";
        const cur = normMark(marks[c], pp0[c]);
        const d = cur.xys[DEF_XY];
        if (!d || (+d.t || 0) < t) {
          const ne = { t, k, p: isFinite(+pp0[c]) ? +pp0[c] : null };
          cur.xys[DEF_XY] = ne;
          markTop(cur);
          marks[c] = cur;
          await markRowUpsert(env, who, c, DEF_XY, ne);
          await markMetaUpsert(env, who, c, cur);
        }
      }
    }
    // cs/bn/nat 通道（2026-10-13）：口径 cs、出库奖励点击状态 bn、发全国勾选 nat
    // 跟 markmeta 表走，只动各自字段，不碰 xys/时间戳/pubp_。行级天然全归一化，无「老格式补写」之说
    let chC = false;
    if (b.cs && typeof b.cs === "object" && !Array.isArray(b.cs)) {
      for (const [c0, v] of Object.entries(b.cs)) {
        const c = safeKey(c0, 100);
        if (!c || !v || typeof v !== "object" || Array.isArray(v)) continue;
        const cur = marks[c];
        if (!cur || typeof cur !== "object") continue;             // 只改已发布的
        const ncs = { l: safeKey(v.l, 40) || "", v: isFinite(+v.v) ? +v.v : null };
        if (JSON.stringify(cur.cs || {}) !== JSON.stringify(ncs)) { cur.cs = ncs; await markMetaUpsert(env, who, c, cur); chC = true; }
      }
    }
    if (b.bn && typeof b.bn === "object" && !Array.isArray(b.bn)) {
      for (const [c0, v] of Object.entries(b.bn)) {
        const c = safeKey(c0, 100);
        if (!c || !v || typeof v !== "object" || Array.isArray(v)) continue;
        const cur = marks[c];
        if (!cur || typeof cur !== "object") continue;
        const nb = { lb: isFinite(+v.lb) ? +v.lb : 0, sb: isFinite(+v.sb) ? +v.sb : 0 };
        if (JSON.stringify(cur.bn || {}) !== JSON.stringify(nb)) { cur.bn = nb; await markMetaUpsert(env, who, c, cur); chC = true; }
      }
    }
    if (b.nat && typeof b.nat === "object" && !Array.isArray(b.nat)) {
      for (const [c0, v] of Object.entries(b.nat)) {
        const c = safeKey(c0, 100);
        if (!c || v == null) continue;
        const cur = marks[c];
        if (!cur || typeof cur !== "object") continue;
        const nv = +v === 1 ? 1 : 0;
        if (cur.nat !== nv) { cur.nat = nv; await markMetaUpsert(env, who, c, cur); chC = true; }
      }
    }
    // xyp 增量（2026-10-12 多闲鱼号）：改某号某型的价，只对已存在的标记改，不造新标记
    let chPP = false;   // pubp_ 镜像有变更（2026-10-14 体检 P1-1：xyp 改价也要跟镜像）
    if (b.xyp && typeof b.xyp === "object" && !Array.isArray(b.xyp)) {
      const xypC = {};   // 有价变更的型号 → 镜像要重算
      for (const [c0, xs] of Object.entries(b.xyp)) {
        const c = safeKey(c0, 100);
        if (!c || !xs || typeof xs !== "object" || Array.isArray(xs)) continue;
        const cur = marks[c];
        if (!cur || typeof cur !== "object") continue;
        for (const [x0, p] of Object.entries(xs)) {
          const x = safeKey(x0, 24);
          if (!x || !cur.xys[x] || !isFinite(+p) || cur.xys[x].p === +p) continue;
          cur.xys[x].p = +p;
          await markRowUpsert(env, who, c, x, cur.xys[x]);   // 行级：只动这一行的价
          xypC[c] = true;
        }
      }
      // 2026-10-14 修「手机端价格漂移」：镜像 = 该型号最新一条记录的价
      for (const c of Object.keys(xypC)) {
        const lt = Object.values(marks[c].xys || {}).sort((a, z) => (+z.t || 0) - (+a.t || 0))[0];
        if (lt && isFinite(+lt.p) && pp0[c] !== +lt.p) { pp0[c] = +lt.p; pendP[c] = +lt.p; chPP = true; }
      }
    }
    if (b.prices && typeof b.prices === "object" && !Array.isArray(b.prices)) {
      for (const [c0, p] of Object.entries(b.prices)) {
        const c = safeKey(c0, 100);
        if (!c) continue;
        // 2026-10-08：全量收价 —— 没点「标记发布」的型号定价也要存（用户要求）
        // 2026-10-16 连根修（B）：已发布型号**记录价优先**——定价表跟最新一条发布记录走，
        // 客户端旧定价表不再把改过的闲鱼价盖回去（LC-172/CWY16 亏钱误报案的根因）。
        // 没发布记录（或记录没价）才收客户端的价，「草稿价也要落库」老规矩不变
        let rp = null;
        const mrc = marks[c];
        if (mrc && mrc.xys) {
          const lt = Object.values(mrc.xys).sort((a, z) => (+z.t || 0) - (+a.t || 0))[0];
          if (lt && isFinite(+lt.p)) rp = +lt.p;
        }
        const fin = rp != null ? rp : (isFinite(+p) ? +p : null);
        if (fin != null && pp0[c] !== fin) { pp0[c] = fin; pendP[c] = fin; chPP = true; }
      }
    }
    // 2026-10-16 连根修（B）：全量对账——已发布且有价的型号，定价表一律对齐最新记录价。
    // 客户端 prices 没带的键、或历史 drift（记录 6999 / 定价表 2999），这次同步全部治愈。
    // 记录没价的不动（留给客户端草稿价走上面的通道）
    for (const [c, mrc] of Object.entries(marks)) {
      if (!mrc || !mrc.xys) continue;
      const lt = Object.values(mrc.xys).sort((a, z) => (+z.t || 0) - (+a.t || 0))[0];
      if (lt && isFinite(+lt.p) && pp0[c] !== +lt.p) { pp0[c] = +lt.p; pendP[c] = +lt.p; chPP = true; }
    }
    // 2026-11-02：上面三处收集的单价一次性写（原来逐条 await，170 条 = 170 个往返）
    const _pendList = Object.keys(pendP).map((c) => [c, pendP[c]]);
    if (_pendList.length) await pubpSetMany(env, who, _pendList);
    // 2026-10-14 体检 P1-4：返回直接用内存组装（marks/pp0 都在手上），
    // 省掉结尾 getPubN+getPubP 的 2 次重复读——免费版 KV 读额度的大头之一
    const outM = {};
    for (const [c, v] of Object.entries(marks)) outM[c] = normMark(v, pp0[c]);
    return J({ ok: true, marks: outM, prices: pp0 });
  }
  // 管理号看所有**子账号**各发布了什么（带各自的闲鱼定价；管理号自己不在这份名单里）
  if (path === "/puball" && request.method === "GET") {
    const users = await getUsers(env);
    const me = users[who];
    // 2026-11-26 用户令：号价对比从「写死管理号」改成权限键 hjdb——勾给谁谁能看
    if (!me || (me.role !== "admin" && !(me.perm && me.perm.hjdb))) return jerr("只有管理号能看", 403);
    const out = {}, prices = {};
    // 2026-11-01 用户令「已发布每次打开都要好久」：原来子账号之间串行、每个账号内部
    // getPubN 又把 pub/pubp 串着读 → 3 个号 = 9 次 D1 串行，晚高峰实测 6-9s（最坏 61s）。
    // 改成账号间 Promise.all + 账号内两读并发，一次往返全部拿回。
    const subs = Object.keys(users).filter((u) => users[u].role !== "admin");
    await Promise.all(subs.map(async (u) => {
      const [m, pp] = await Promise.all([getPub(u), getPubP(u)]);
      const o = {};
      for (const [c, v] of Object.entries(m || {})) o[c] = normMark(v, (pp || {})[c]);
      out[u] = o;
      prices[u] = pp || {};
    }));
    return J({ ok: true, all: out, prices });
  }

  // ---------- 闲鱼号配置（2026-10-13 用户定稿）----------
  // KV: xy_<u> 旧= ["默认","小号A",...]；2026-12-01 起= { list:[...], fees:{号名:平台费%} }
  // （用户令「平台费每个闲鱼号都不一样」）。旧裸数组照读，写回统一新格式。
  // 自己 GET/POST 自己的；?u= 别人的管理号可看可改（账号管理面板代设）。
  async function getXy(u) {
    const v = await getJSON(env, "xy_" + u, []);
    if (Array.isArray(v)) return { list: v, fees: {} };
    if (v && typeof v === "object" && Array.isArray(v.list))
      return { list: v.list, fees: (v.fees && typeof v.fees === "object" && !Array.isArray(v.fees)) ? v.fees : {} };
    return { list: [], fees: {} };
  }
  if (path === "/xy" && request.method === "GET") {
    const u = url.searchParams.get("u") || who;
    if (u !== who) {
      const me = (await getUsers(env))[who];
      if (!me || me.role !== "admin") return jerr("只有管理号能看别人的闲鱼号", 403);
    }
    const xy = await getXy(u);
    return J({ ok: true, u, list: xy.list, fees: xy.fees });
  }
  if (path === "/xy" && request.method === "POST") {
    const b = await request.json().catch(() => ({}));
    let u = who;
    if (b.u && b.u !== who) {
      const me = (await getUsers(env))[who];
      if (!me || me.role !== "admin") return jerr("只有管理号能改别人的闲鱼号", 403);
      u = safeKey(b.u, 40);
      if (!u) return jerr("账号名不合法");
    }
    if (!Array.isArray(b.list)) return jerr("list 格式错误");
    const list = b.list.map((x) => String(x || "").trim().slice(0, 24)).filter(Boolean).slice(0, 20);
    const old = await getXy(u);
    let fees = old.fees;
    if (b.fees && typeof b.fees === "object" && !Array.isArray(b.fees)) {
      fees = {};
      for (const k of Object.keys(b.fees)) {
        const v = parseFloat(b.fees[k]);
        const nm = String(k || "").trim().slice(0, 24);
        if (nm && isFinite(v) && v > 0 && v < 100) fees[nm] = v;
      }
    }
    await env.KV.put("xy_" + u, JSON.stringify({ list, fees }));
    return J({ ok: true, u, list, fees });
  }

  // 定点清理定价表（2026-10-10）：管理号删掉指定账号 pubp_ 里的指定键。
  // /pubsync 的合并只增不删——泄漏/串号写进去的脏价永远灌得回来，必须有个能删的口子。
  if (path === "/pubclean" && request.method === "POST") {
    const users = await getUsers(env);
    const me = users[who];
    if (!me || me.role !== "admin") return jerr("只有管理号能清理", 403);
    const b = await request.json().catch(() => ({}));
    const u = String(b.u || who);
    if (!users[u]) return jerr("没有这个账号", 404);
    const keys = Array.isArray(b.keys) ? b.keys.map((k) => safeKey(k, 100)).filter(Boolean) : [];
    const pp = await getPubP(u);
    const removed = [];
    for (const k of keys) {
      if (k in pp) { delete pp[k]; removed.push(k); await pubpSet(env, u, k, null); }
    }
    return J({ ok: true, u, removed, prices: pp });
  }

  // ---------- 补图上云（所有人共享：谁补的大家都能看到） ----------
  // 2026-10-24 D1 行级化：myimgsGet/myimgsPut 搬到顶层（一图一行 myimg_*，见文件头部 D1 区）。
  // 格式与原 KV 键完全一致（{卡片key: {b, by}}），客户端协议零改动。
  // KV 键 "myimgs" 只作惰性迁移源，迁移完成后可手动清掉。
  // KV 时代注释：myimgs = { 卡片key: {b: dataURL, by: 补图人|'sys'(整库灌入)|'__legacy__'(旧数据)} }
  // 2026-10-12 加归属：公共池合并拉下来后人人本地都有，原来 × 谁都能点、谁都能删别人的图。
  async function getMyImgs(env) {
    const raw = await myimgsGet(env);
    const out = {};
    for (const [k, v] of Object.entries(raw)) {
      if (typeof v === "string") out[k] = { b: v, by: "__legacy__" };   // 旧格式兜一层
      else if (v && typeof v === "object" && v.b) out[k] = { b: v.b, by: v.by || "__legacy__", t: v.t || 0 };
    }
    return out;
  }
  if (path === "/myimgs" && request.method === "GET") {
    return J({ ok: true, imgs: await getMyImgs(env) });
  }
  if (path === "/myimg" && request.method === "POST") {
    const b = await request.json().catch(() => ({}));
    const c = safeKey(b.c, 100);                       // 审计（S4）：键名黑名单
    if (!c || !b.b64) return jerr("参数不全");
    // 2026-10-24 管理号隐藏标记：b64==='hide' → 存 {b:'hide',by:'hide'}，全端 syncImgs 收敛压图
    const isHide = b.b64 === "hide";
    if (isHide) {
      const users = await getUsers(env);
      const me = users[who];
      if (!me || me.role !== "admin") return jerr("只有管理号能隐藏图", 403);
    } else if (String(b.b64).length > 400000) return jerr("图太大，压一压再传");
    const imgs = await getMyImgs(env);
    // 2026-11-14 封面打架根治：条目带服务端时间戳 t，前端 syncImgs 按「新者胜」收敛，
    // 老设备残留的旧图不再把新图顶回去。老客户端只读 b/by，多出的 t 字段无影响。
    imgs[c] = isHide ? { b: "hide", by: "hide", t: Date.now() } : { b: String(b.b64), by: who, t: Date.now() };  // 归属 = 上传人（服务端定，不信客户端）
    const total = JSON.stringify(imgs).length;
    if (total > 24000000) return jerr("云端补图库满了（" + Math.round(total/1048576) + "MB），清理后再传");
    await myimgsPut(env, imgs);
    return J({ ok: true, total });
  }
  if (path === "/myimg" && request.method === "DELETE") {
    const b = await request.json().catch(() => ({}));
    const c = safeKey(b.c, 100);
    if (!c) return jerr("型号不能为空");
    const imgs = await getMyImgs(env);
    const e = imgs[c];
    if (e) {
      // 2026-10-12 权限：子账号只能删自己补的；管理号除 sys 整库图外都能删
      const users = await getUsers(env);
      const isAdmin = !!(users[who] && users[who].role === "admin");
      if (e.by !== who && !(isAdmin && e.by !== "sys")) return jerr("只能删自己补的图", 403);
      delete imgs[c];
      await myimgsPut(env, imgs);
    }
    return J({ ok: true });
  }
  // ---------- 不建议上架标记（2026-12-21）：管理号标注型号 + 原因，全员可见 ----------
  // KV "nomark" = {c: {r: 原因(60字), t, by}}。r 传空 = 取消标记。
  if (path === "/nomark" && request.method === "GET") {
    return J({ ok: true, nomark: await getJSON(env, "nomark", {}) });
  }
  if (path === "/nomark" && request.method === "POST") {
    const users = await getUsers(env);
    if (!users[who] || users[who].role !== "admin") return jerr("只有管理号能标", 403);
    const b = await request.json().catch(() => ({}));
    const c = safeKey(b.c, 100);
    if (!c) return jerr("型号不能为空");
    const nm = await getJSON(env, "nomark", {});
    const r = String(b.r || "").trim().slice(0, 60);
    if (!r) delete nm[c]; else nm[c] = { r, t: Date.now(), by: who };
    await env.KV.put("nomark", JSON.stringify(nm));
    return J({ ok: true, n: Object.keys(nm).length });
  }
  // ---------- 样机实物图（2026-12-21）：管理号上传、全员可见可放大 ----------
  // KV "uimgs" = {c: {b: dataURL(≤500KB), t, by}}，独立于官方封面/补图，不顶图。
  if (path === "/uimgs" && request.method === "GET") {
    return J({ ok: true, imgs: await getJSON(env, "uimgs", {}) });
  }
  if (path === "/uimg" && request.method === "POST") {
    const users = await getUsers(env);
    if (!users[who] || users[who].role !== "admin") return jerr("只有管理号能传样机图", 403);
    const b = await request.json().catch(() => ({}));
    const c = safeKey(b.c, 100);
    if (!c || !b.b64) return jerr("参数不全");
    if (String(b.b64).length > 500000) return jerr("图太大，压一压再传");
    const imgs = await getJSON(env, "uimgs", {});
    imgs[c] = { b: String(b.b64), t: Date.now(), by: who };
    await env.KV.put("uimgs", JSON.stringify(imgs));
    return J({ ok: true, total: Object.keys(imgs).length });
  }
  if (path === "/uimg" && request.method === "DELETE") {
    const users = await getUsers(env);
    if (!users[who] || users[who].role !== "admin") return jerr("只有管理号能删样机图", 403);
    const b = await request.json().catch(() => ({}));
    const c = safeKey(b.c, 100);
    if (!c) return jerr("型号不能为空");
    const imgs = await getJSON(env, "uimgs", {});
    if (imgs[c]) { delete imgs[c]; await env.KV.put("uimgs", JSON.stringify(imgs)); }
    return J({ ok: true });
  }
  // 整库一次性上云（2026-10-12）：管理号把本地 payload 图库全量灌进 myimgs。
  // 一次 KV.put = 1 写额度（逐图 POST 会烧上千写/天）；单值上限 25MB，超了拒收。
  if (path === "/myimgsbulk" && request.method === "POST") {
    const users = await getUsers(env);
    const me = users[who];
    if (!me || me.role !== "admin") return jerr("只有管理号能整库上云", 403);
    const b = await request.json().catch(() => ({}));
    const inc = b.imgs && typeof b.imgs === "object" && !Array.isArray(b.imgs) ? b.imgs : null;
    if (!inc) return jerr("imgs 字段不对");
    const imgs = await getMyImgs(env);
    let n = 0;
    for (const c0 of Object.keys(inc)) {
      const c = safeKey(c0, 100);
      const v = inc[c0];
      if (!c || typeof v !== "string" || !v.startsWith("data:image/")) continue;
      if (v.length > 400000) continue;
      imgs[c] = { b: v, by: "sys" }; n++;              // 整库灌入的标 sys，谁都不能在前端删
    }
    const total = JSON.stringify(imgs).length;
    if (total > 24000000) return jerr("整库太大（" + Math.round(total / 1048576) + "MB），超 KV 单值上限");
    await myimgsPut(env, imgs);
    return J({ ok: true, added: n, total: Object.keys(imgs).length, bytes: total });
  }

  // ---------- 手机版数据 /mpayload（2026-10-12）----------
  // GET：登录用户读手机端 payload（{meta,rows,imgs}，CI 每轮金山任务重建上传）。
  // POST：管理号/C-I 上传；内容没变不写 KV（省写额度）；单值上限 24MB。
  if (path === "/mpayload" && request.method === "GET") {
    const v = await kvGetc(env, "mpayload");
    if (!v) return jerr("手机端数据还没上云", 404);
    return new Response(v, { headers: { "Content-Type": "application/json; charset=utf-8", ...CORS } });
  }
  if (path === "/mpayload" && request.method === "POST") {
    const users0 = await getUsers(env);
    if ((users0[who] || {}).role !== "admin") return jerr("只有管理号能上传手机端数据", 403);
    const raw = await request.text();
    if (raw.length > 24000000) return jerr("手机端数据太大（" + Math.round(raw.length / 1048576) + "MB），超 KV 单值上限", 413);
    let obj; try { obj = JSON.parse(raw); } catch (e) { return jerr("不是合法 JSON"); }
    if (!obj || !Array.isArray(obj.rows)) return jerr("缺 rows，拒收");
    const mb = Math.round(raw.length / 1048576 * 10) / 10;
    if ((await kvGetc(env, "mpayload")) === raw) return J({ ok: true, changed: false, mb });
    await env.KV.put("mpayload", raw);
    kvInval("mpayload");
    return J({ ok: true, changed: true, rows: obj.rows.length, mb });
  }

  // ---------- 手机版页面 /mhtml（2026-10-12）：管理号更新 KV 里的 m.html ----------
  if (path === "/mhtml" && request.method === "POST") {
    const users0 = await getUsers(env);
    if ((users0[who] || {}).role !== "admin") return jerr("只有管理号能更新手机版页面", 403);
    const b = await request.json().catch(() => ({}));
    if (!b || typeof b.html !== "string" || !b.html) return jerr("html 字段不对");
    if (b.html.length > 1000000) return jerr("html 太大（" + Math.round(b.html.length / 1024) + "KB）");
    /* 2026-11-18 17:10 守卫：旧客户端（Mac 旧版软件定时任务等）还带着 2026-10-29 的 28KB 老 SPA
       往这推，把新版 /m 盖回解放前。新页面必含 recNetM + MBUILD 版本戳 → 缺哪个一律拒收。
       ⚠ 以后给 /mhtml 发版必须保留 recNetM 标记和 MBUILD = '20xxxxxx' 戳，否则会被自己拒收。 */
    if (b.html.indexOf("recNetM") === -1 || !/MBUILD = '\d{8}/.test(b.html))
      return jerr("页面版本过旧已拒收（防旧客户端盖回 /m，缺 recNetM/MBUILD 标记）", 400);
    await env.KV.put("mhtml", b.html);
    kvInval("mhtml");
    return J({ ok: true, kb: Math.round(b.html.length / 1024) });
  }

  // ---------- 官网参数云库（2026-11-10）：抓一次全端共享 ----------
  // 动机（用户问「写文案是不是不需要再抓取数据就能写」+「搜索就能看到是直驱还是变频」）：
  // 官网参数（电机类型/容量/能效/尺寸…）现在只散在各机器本机 kitset/<型号>/info.json，
  // 谁抓过谁有；文案每次现场爬官网慢且易被反爬。现在按型号一行 par_<norm型号> 存 D1：
  //   POST /admin/par {pars:{型号:{参数名:值}}}  → 逐行 UPSERT 增量合并（admin，ci 抓取链上传）
  //   GET  /par                                   → 全量 {pars:{...}, up, by}（所有登录者可读）
  // 行级存储理由同 myimgs：无写放大、无原子读改写问题；全量读走前缀分页。
  // 客户端合并进 payload 的 motor 字段（卡片胶囊 + 搜索「直驱/变频」）+ 文案参数复用。
  if (path === "/par" && request.method === "GET") {
    const pars = await parAll(env);
    const meta = await d1Get(env, "parmeta", null) || {};
    return J({ ok: true, n: Object.keys(pars).length, pars: pars, up: meta.up || 0, by: meta.by || "" });
  }
  if (path === "/par" && request.method === "POST") {
    const users = await getUsers(env);
    if ((users[who] || {}).role !== "admin") return jerr("只有管理号能上传参数", 403);
    const b = await request.json().catch(() => ({}));
    if (!b || typeof b.pars !== "object" || !b.pars || !Object.keys(b.pars).length)
      return jerr("参数数据为空，拒收");
    let n = 0;
    for (const m of Object.keys(b.pars)) {
      const v = b.pars[m];
      if (!v || typeof v !== "object" || Array.isArray(v) || !Object.keys(v).length) continue;
      await d1Put(env, PAR_PFX + String(m), v);
      n++;
    }
    const meta = { up: Date.now(), by: who };
    await d1Put(env, "parmeta", meta);   // 键名故意避开 par_ 前缀，否则 parAll 会把它扫进参数集
    return J({ ok: true, n: n });
  }

  // ---------- 定死发全国名单（2026-11-21 管理号令：全局共享，子用户机器也能拉到） ----------
  // GET  /natf   Header: X-Token → {ok, natf:{卡片键:1}}   全员可读（子用户要跟着显示）
  // POST /natf   {c, on}   Header: X-Token → 仅管理号可写；存 D1 store 键 natf_global
  if (path === "/natf" && request.method === "GET") {
    return J({ ok: true, natf: await d1Get(env, "natf_global", {}) });
  }
  if (path === "/natf" && request.method === "POST") {
    if (!who || !usersGate[who] || usersGate[who].role !== "admin")
      return jerr("只有管理号能改定死发全国名单", 403);
    const b = await request.json().catch(() => ({}));
    const c = safeKey(b.c, 100);
    if (!c) return jerr("型号不能为空");
    const natf = await d1Get(env, "natf_global", {});
    if (b.on === false) delete natf[c]; else natf[c] = 1;
    await d1Put(env, "natf_global", natf);
    return J({ ok: true, natf: natf });
  }

  // ---------- 聚水潭共享会话（2026-12-10 用户令「像用友一样云上登录」） ----------
  // 管理号登一次聚水潭，会话 cookie 上云；其他机器抓取时先拉云端会话，不再各自
  // 冒短信验证。GET 全员可读（子机器拉会话用）；POST 仅管理号（登录成功即上云）。
  if (path === "/jshck" && request.method === "GET") {
    return J({ ok: true, ck: await d1Get(env, "jsh_ck", null) });
  }
  if (path === "/jshck" && request.method === "POST") {
    if (!who || !usersGate[who] || usersGate[who].role !== "admin")
      return jerr("只有管理号能共享聚水潭会话", 403);
    const b = await request.json().catch(() => ({}));
    const ck = b && b.ck;
    if (!ck || typeof ck !== "object" || Array.isArray(ck)
        || !Object.keys(ck).length)
      return jerr("ck 不能为空");
    await d1Put(env, "jsh_ck", ck);
    return J({ ok: true, n: Object.keys(ck).length });
  }

  // ---------- 官网代抓中转（2026-11-11：统帅站 leader.com.cn 挂 WAF，本机非浏览器 TLS 指纹全 403） ----------
  // GET /osfetch?u=<完整URL>  Header: X-Token  → 用 Cloudflare 出口代抓，原样透传响应。
  // 防滥用三锁：只 GET、只放行海尔系官网域名（haier/casarte/leader）、必须持有效登录令牌。
  if (path === "/osfetch" && request.method === "GET") {
    const u0 = url.searchParams.get("u") || "";
    let t;
    try { t = new URL(u0); } catch (e) { return jerr("URL 不合法", 400); }
    if (!/^https?:$/.test(t.protocol)
        || !/(^|\.)haier\.com$|(^|\.)casarte\.com$|(^|\.)leader\.com\.cn$|(^|\.)shuomingshu88\.com$/.test(t.hostname))
      return jerr("只许代抓海尔系官网（haier/casarte/leader）", 403);
    const home = t.protocol + "//" + t.hostname + "/";
    let r;
    try {
      r = await fetch(u0, {
        headers: {
          // 2026-11-20：支持 ?ua= 覆盖（leader 把非搜索引擎 IP 全部回退列表壳页，
          // 伪装 bingbot UA 换真详情内容）；长度限 300 防滥用。
          "User-Agent": (url.searchParams.get("ua") || "").slice(0, 300)
            || "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
          "Accept": "*/*", "Accept-Language": "zh-CN,zh;q=0.9",
          "Accept-Encoding": "identity",
          "Referer": home,
        },
        redirect: "follow",
      });
    } catch (e) { return jerr("代抓失败：" + e.message, 502); }
    const body = await r.arrayBuffer();
    return new Response(body, {
      status: r.status,
      headers: {
        "Content-Type": r.headers.get("Content-Type") || "application/octet-stream",
        "Cache-Control": "no-store",
        ...CORS,
      },
    });
  }

  // ---------- 官网图库上传（2026-11-10 任务25：R2，管理号/有补图权限者） ----------
  // POST /kitexists {keys:["型号/官网/x.jpg", ...]} → {ok, missing:[...]} 批量探测
  // （客户端「全部更新」末尾的图库同步只传缺图，省流量省请求数）。
  if (path === "/kitexists" && request.method === "POST") {
    if (!env.IMG) return jerr("图库未启用（worker 缺 IMG binding）", 503);
    const b = await request.json().catch(() => ({}));
    const keys = Array.isArray(b.keys) ? b.keys.slice(0, 2000) : [];
    if (!keys.length) return jerr("keys 为空");
    const missing = [];
    for (const k0 of keys) {
      const segs = String(k0).split("/").map(s => s.trim());
      if (segs.length < 2 || segs.some(s => !s || s === "." || s === ".."
          || /[\\:*?"<>|\x00-\x1f]/.test(s) || s.length > 80)) continue;
      try {
        if (!(await env.IMG.head(segs.join("/")))) missing.push(segs.join("/"));
      } catch (e) {}
    }
    return J({ ok: true, missing: missing, checked: keys.length });
  }
  // POST /kitup?k=<型号>/<子目录/文件名>  body = 图片原始字节
  // 存 R2 桶 modelookup-img 的 gw/<型号>/... ；读走免登录的 /kitimg2/。
  // 权限：管理号，或勾了 addimg（补图）的子账号 —— 跟「谁会产官网图」同口径。
  // GET /kitup?k=... → {ok, has} 单键存在性探测（批量场景用 /kitexists）。
  if (path === "/kitup" && (request.method === "POST" || request.method === "GET")) {
    if (!env.IMG) return jerr("图库未启用（worker 缺 IMG binding）", 503);
    const k0 = url.searchParams.get("k") || "";
    const segs = k0.split("/").map(s => s.trim());
    if (segs.length < 2 || segs.some(s => !s || s === "." || s === ".."
        || /[\\:*?"<>|\x00-\x1f]/.test(s) || s.length > 80))
      return jerr("键名不合法（应为 型号/子目录/文件名）", 400);
    const key = segs.join("/");
    if (request.method === "GET") {
      const head = await env.IMG.head(key);
      return J({ ok: true, has: !!head, bytes: head ? head.size : 0 });
    }
    const usersUp = await getUsers(env);
    const me = usersUp[who];
    const can = me && (me.role === "admin" || (me.perm && me.perm.addimg));
    if (!can) return jerr("没有图库上传权限", 403);
    const buf = await request.arrayBuffer();
    if (!buf || buf.byteLength < 64 || buf.byteLength > 20 * 1048576)
      return jerr("图片字节数异常（64B~20MB）", 413);
    await env.IMG.put(key, buf, {
      httpMetadata: { contentType: request.headers.get("Content-Type") || "application/octet-stream" },
    });
    return J({ ok: true, key: key, bytes: buf.byteLength });
  }

  // POST /kitdel?k=<型号>/<子目录/文件名> 删单键；?prefix=<型号>/ 删前缀下全部（上限 1000）。
  // 2026-11-20：串型号脏图清库用（335WLLFDEDBXU1 R2 46 张脏官网图）。仅管理号。
  // 2026-11-27 用户令「把 R2 上面的全部删除掉」：?all=1 清空整个桶（宝链已砍 R2 层，桶里全是旧缓存）。
  if (path === "/kitdel" && (request.method === "POST" || request.method === "GET")) {
    if (!env.IMG) return jerr("图库未启用（worker 缺 IMG binding）", 503);
    const usersDel = await getUsers(env);
    if ((usersDel[who] || {}).role !== "admin") return jerr("只有管理号能删图", 403);
    const all = url.searchParams.get("all") === "1";
    const prefix = url.searchParams.get("prefix") || "";
    const k1 = url.searchParams.get("k") || "";
    if (!all && !prefix && !k1) return jerr("缺 k 或 prefix 参数", 400);
    let n = 0;
    if (k1 && !all) {
      await env.IMG.delete(k1);
      n = 1;
    } else {
      let cursor;
      const _pre = all ? undefined : prefix;
      do {
        const lst = await env.IMG.list({ prefix: _pre, limit: 1000, cursor });
        // R2 delete 支持一次最多 1000 键的批量删除，比逐键快一个量级
        const keys = (lst.objects || []).map(o => o.key);
        if (keys.length) await env.IMG.delete(keys);
        n += keys.length;
        cursor = lst.truncated ? lst.cursor : undefined;
      } while (cursor && n < 100000);
    }
    return J({ ok: true, deleted: n });
  }

  // ---------- 用友库存云中转（2026-10-08）：管理号更新 → 全员共享 ----------
  // KV: stocklive = { ts, rows, stock }（约 1.5MB）。管理号 POST 上传，所有登录者 GET 读取。
  // 子账号软件从此不碰用友、不用登用友，库存跟管理号的更新走。
  if (path === "/stockcloud" && request.method === "POST") {
    const users = await getUsers(env);
    if ((users[who] || {}).role !== "admin") return jerr("只有管理号能上传库存", 403);
    const b = await request.json().catch(() => ({}));
    if (!b || typeof b.stock !== "object" || !b.stock || !Object.keys(b.stock).length)
      return jerr("库存数据为空，拒收");
    // sbc = 按物料编码聚合的库存桶（2026-10-10「编码优先」）：编码是 SKU 唯一码，
    // 前端有编码的卡片走它做一对一硬核对。可选字段，旧客户端不带也能传。
    const sbc = (b.sbc && typeof b.sbc === "object" && !Array.isArray(b.sbc)) ? b.sbc : null;
    // mo2meta = 型号→{code,n} 对码（2026-11-06「物料编码没读取到，读取到再加上去」）：
    // 金山清理明细 YS物料编码 可能是 #N/A，用友行里有真编码 —— 随库存一起共享，可选字段。
    const mo2meta = (b.mo2meta && typeof b.mo2meta === "object" && !Array.isArray(b.mo2meta)) ? b.mo2meta : null;
    const obj = { ts: String(b.ts || "").slice(0, 64), rows: +b.rows || 0, stock: b.stock,
                  sbc: sbc || undefined, mo2meta: mo2meta || undefined, by: who, up: Date.now() };
    const payload = JSON.stringify(obj);
    if (payload.length > 3000000) return jerr("库存数据过大（" + (payload.length / 1048576).toFixed(1) + "MB），拒收", 413);
    await env.KV.put("stocklive", payload);
    kvInval("stocklive");
    return J({ ok: true, mb: Math.round(payload.length / 1048576 * 10) / 10,
               n: Object.keys(b.stock).length });
  }
  if (path === "/stockcloud" && request.method === "GET") {
    const obj = await getJSONc(env, "stocklive", null);
    if (!obj) return jerr("云端还没有共享库存（管理号更新一次后这里就有了）", 404);
    // 拿货价加价（2026-11-26 用户令「子用户看不到我的任何加价」）：按请求者的 mk
    // 在云端就把拿货价六档改掉——子用户机器落盘的就已经是加过的价，原价不下发。
    const users = await getUsers(env);
    const _me = users[who];
    const _mk = (_me && _me.role !== "admin") ? Math.max(0, +_me.mk || 0) : 0;
    let _stock = obj.stock, _sbc = obj.sbc || null;
    if (_mk > 0) {
      _stock = mkPrices(obj.stock, _mk);
      if (_sbc) _sbc = mkPrices(_sbc, _mk);
    }
    return J({ ok: true, ts: obj.ts, rows: obj.rows, stock: _stock, sbc: _sbc,
               mo2meta: obj.mo2meta || null, by: obj.by });
  }
  // 轻量探测：只回时间戳/行数/谁更新的（子账号后台轮询用，不用每次拉 ~0.4MB 全量）
  // 数据过期自动触发（2026-10-10）：软件开着时每 60~90 秒探一次 meta，
  // 发现数据超过 30 分钟没更新就自动让 GitHub 拉一轮（30 分钟节流，凌晨 0-8 点不跑）。
  // 没人开软件就永远不会触发——定时 cron 每小时一次照旧兜底。
  async function autoKick(kind, ageMs) {
    // 检查+登记（在 withLock 串行区里跑，两个客户端同时探测也只会登记一次）。
    // 返回 true = 本轮由我触发，调用方拿 waitUntil 去真正 dispatch。
    // 阈值 90 分钟（2026-10-10 深夜，KV 省额度整改）：cron 每小时一跑，
    // 阈值 30 分钟时每轮都抢在 cron 前面白触发一遍（ci_auto put + 多余 CI 跑 ≈ 64 写/天）。
    // 改成 90 分钟 = 只在 cron 真的断更（漏 1-2 轮）时才兜底触发，平时零写入。
    try {
      const bjHour = new Date(Date.now() + 8 * 3600 * 1000).getUTCHours();
      if (bjHour < 8) return false;                  // 0-8 点不拉（用户口径）
      if (ageMs < 90 * 60000) return false;          // cron 每小时刷新，90 分钟内都是新鲜的
      const key = "ci_auto_" + kind;
      const la = +(await env.KV.get(key)) || 0;
      if (Date.now() - la < 30 * 60000) return false; // 刚自动触发过，节流
      await env.KV.put(key, String(Date.now()));
      return true;
    } catch (e) { return false; }
  }
  if (path === "/stockmeta" && request.method === "GET") {
    const obj = await getJSONc(env, "stocklive", null);
    if (!obj) return J({ ok: true, ts: "", rows: 0 });
    if (ctx && ctx.waitUntil && await autoKick("yy", Date.now() - (+obj.up || 0)))
      ctx.waitUntil(ghDispatch("yonyou-cloud-stock.yml"));
    return J({ ok: true, ts: obj.ts || "", rows: obj.rows || 0, by: obj.by || "", up: +obj.up || 0 });   // up=最近成功跑批（本机哨兵用，2026-10-24）
  }

  // 客户端诊断上送（2026-10-25）：Mac 空数据排查——客户端把本机文件清单/状态/日志尾部传上来，
  // 管理号 GET 读回。KV key clog_<u>，每用户一份，覆盖写（省额度）。
  if (path === "/clientlog" && request.method === "POST") {
    if (!who) return jerr("没有权限", 403);
    const b = await request.json().catch(() => ({}));
    const rep = {
      ts: Date.now(),
      ua: request.headers.get("User-Agent") || "",
      reason: String(b.reason || "").slice(0, 120),
      files: b.files || {},
      state: b.state || {},
      log: String(b.log || "").slice(-7000),
    };
    await env.KV.put("clog_" + who, JSON.stringify(rep));
    return J({ ok: true });
  }
  if (path === "/clientlog" && request.method === "GET") {
    const ck = env.CLOUD_KEY;
    const byKey = ck && (request.headers.get("X-Cloud-Key") || "") === ck;
    const users = await getUsers(env);
    const isAdmin = who && users[who] && users[who].role === "admin";
    if (!byKey && !who) return jerr("没有权限", 403);
    const out = [];
    const list = await env.KV.list({ prefix: "clog_" });
    for (const k of (list.keys || [])) {
      const u = k.name.slice(5);
      if (!isAdmin && u !== who) continue;      // 非管理号只能读自己的上报
      const o = await getJSON(env, k.name, null);
      if (o) out.push({ u: u, rep: o });
    }
    out.sort((a, b) => (b.rep.ts || 0) - (a.rep.ts || 0));
    return J({ ok: true, reports: out.slice(0, 20) });
  }

  // 跑批报到（2026-10-24）：kdocs CI 内容没变时跳过文件上传 → up 不动，本机哨兵会误报停摆。
  // 每轮跑完都打一下这个口子只刷 up（KV 写 ~15 次/天，额度无压力）。
  // 2026-10-25 实锤：仓库 secrets 没配 KX_SECRET，CI 只带 CLOUD_TOKEN → 只认 X-Cloud-Key 必 403，
  // up 永远不刷。改为 X-Cloud-Key **或**有效登录态（能走到这里的 who 已过全局 token 门）均可。
  if (path === "/xlsxping" && request.method === "POST") {
    const ck = env.CLOUD_KEY;
    const byKey = ck && (request.headers.get("X-Cloud-Key") || "") === ck;
    if (!byKey && !who) return jerr("没有权限", 403);
    const obj = await getJSON(env, "xlsxlive", null);
    if (!obj) return J({ ok: true });          // 云端还没有过上传，无需报到
    obj.up = Date.now();
    await env.KV.put("xlsxlive", JSON.stringify(obj));
    try { await env.KV.put("xlsxm", JSON.stringify({ ts: obj.ts || "", by: obj.by || "", up: obj.up })); } catch (e) {}
    return J({ ok: true });
  }

  // ---------- 金山表格云端中转（2026-10-09 跟库存同款）----------
  // GitHub Actions 定时（云端浏览器）匿名拉「公布版 + 价格表」→ 这里中转；
  // 每台机器的软件每 60 秒轻探 /xlsxmeta，内容有变（ts=两个文件内容的哈希）就拉全量重建。
  // ts 是内容哈希：表格没改就不会变，机器不会被无谓打扰。
  if (path === "/xlsxcloud" && request.method === "POST") {
    const users = await getUsers(env);
    // 审计（优化2）：X-Cloud-Key 建议配独立 CLOUD_KEY；没配时兼容沿用 SECRET（CI 在用，不弄断）
    const ck = env.CLOUD_KEY;
    const isCloud = !!ck && (request.headers.get("X-Cloud-Key") || "") === ck;
    if ((users[who] || {}).role !== "admin" && !isCloud) return jerr("没有上传权限", 403);
    const b = await request.json().catch(() => ({}));
    if (!b || !b.ts || !b.files || !b.files["data.xlsx"]) return jerr("表格数据为空，拒收");
    // 2026-11-05 增量：给每个文件打内容指纹，客户端只拉变了的那个。
    // （原来任一文件变就整包 21MB 重拉，价格表每小时变一次 → 每台机器每小时白拉 21MB）
    const fts = {};
    for (const name of Object.keys(b.files || {})) {
      try { fts[name] = cheapHash(b.files[name]); } catch (e) { }
    }
    const obj = { ts: String(b.ts).slice(0, 64), fts: fts, files: b.files, by: isCloud ? "云端定时" : who, up: Date.now() };
    await env.KV.put("xlsxlive", JSON.stringify(obj));
    // 2026-11-01：顺手落一份「只有元信息」的小键。xlsxlive 里装着 3 个 xlsx 的 base64
    // （整包十几 MB），原来每台机器每 60 秒轻探 /xlsxmeta 都要把整包读一遍 → 单次 3s。
    try { await env.KV.put("xlsxm", JSON.stringify({ ts: obj.ts, fts: fts, by: obj.by, up: obj.up })); } catch (e) {}
    return J({ ok: true, mb: Math.round(JSON.stringify(obj).length / 1048576 * 10) / 10, fts: fts });
  }
  if (path === "/xlsxcloud" && request.method === "GET") {
    const obj = await getJSON(env, "xlsxlive", null);
    if (!obj) return jerr("云端还没有共享表格（等云端定时任务跑一次）", 404);
    // 2026-11-05 增量拉取：?f=data,price（或 data.xlsx,price.xlsx）= 只要这几件；
    // 不带参数 = 整包（老客户端/排障用，行为不变）。
    let files = obj.files || {};
    const wantRaw = (url.searchParams.get("f") || "").split(",").map(s => s.trim()).filter(Boolean);
    if (wantRaw.length) {
      const out = {};
      for (const k of wantRaw) {
        const name = k.slice(-5) === ".xlsx" ? k : k + ".xlsx";
        if (files[name]) out[name] = files[name];
      }
      if (!Object.keys(out).length) return jerr("要的表格云端没有：" + wantRaw.join(","), 404);
      files = out;
    }
    return J({ ok: true, ts: obj.ts, fts: obj.fts || null, files: files, by: obj.by });
  }
  if (path === "/xlsxmeta" && request.method === "GET") {
    // 2026-11-01：先读小元信息键（几十字节），读不到才回退读整包并顺手补一份，
    // 免得每台机器每 60 秒都把十几 MB 的 xlsxlive 拉一遍。
    // 2026-11-05：小键里带 fts（每个文件的内容指纹），客户端据此只拉变了的文件。
    let obj = await getJSONc(env, "xlsxm", null);
    if (!obj) {
      const big = await getJSON(env, "xlsxlive", null);
      if (!big) return J({ ok: true, ts: "" });
      obj = { ts: big.ts || "", fts: big.fts || null, by: big.by || "", up: +big.up || 0 };
      if (ctx && ctx.waitUntil) ctx.waitUntil(env.KV.put("xlsxm", JSON.stringify(obj)).catch(() => {}));
    }
    if (ctx && ctx.waitUntil && await autoKick("kd", Date.now() - (+obj.up || 0)))
      ctx.waitUntil(ghDispatch("kdocs-cloud-data.yml"));
    // 2026-11-05 懒补指纹：部署这一版之前上传的整包没有 fts（而内容没变时 CI 不会重传），
    // 不补的话增量永远起不来。只在缺 fts 时补一次，写小键不重写整包（省一次 20MB KV 写）。
    if (ctx && ctx.waitUntil && !obj.fts) {
      ctx.waitUntil((async () => {
        try {
          const big = await getJSON(env, "xlsxlive", null);
          if (!big || !big.files) return;
          const f = big.fts || {};
          if (!big.fts) for (const n of Object.keys(big.files)) f[n] = cheapHash(big.files[n]);
          await env.KV.put("xlsxm", JSON.stringify({ ts: big.ts || "", fts: f, by: big.by || "", up: +big.up || 0 }));
        } catch (e) { }
      })());
    }
    return J({ ok: true, ts: obj.ts || "", fts: obj.fts || null, by: obj.by || "", up: +obj.up || 0 });   // up=最近成功跑批时间戳（本机哨兵用，2026-10-24）
  }

  // ---------- 金山登录态中转（2026-10-09）----------
  // 云端浏览器没有金山会话，匿名拉表会被拒（实测 userNotLogin）。
  // 管理号机器把自己 WebView2 里的 kdocs cookies 提取出来存这里（CDP 抓取），
  // 云端定时任务每次跑之前取走注入浏览器。仅管理号可读写。
  if (path === "/kdauth" && request.method === "POST") {
    const users = await getUsers(env);
    if ((users[who] || {}).role !== "admin") return jerr("只有管理号能存金山登录态", 403);
    const b = await request.json().catch(() => ({}));
    if (!b || !Array.isArray(b.cookies) || !b.cookies.length) return jerr("cookies 为空，拒收");
    await env.KV.put("kdauth", JSON.stringify({ cookies: b.cookies, by: who, up: Date.now() }));
    return J({ ok: true, n: b.cookies.length });
  }
  if (path === "/kdauth" && request.method === "GET") {
    // 审计（S1）严重越权修复：GET 原来只验 token 不验角色，子账号能拿到金山完整 cookies。
    // 云端定时任务（GitHub Actions）也走这个口——它用管理号 token，401 时退 X-Cloud-Key，
    // 所以两条通道都要放行，否则云端拉表会断。
    const users = await getUsers(env);
    const ck = env.CLOUD_KEY;
    const isCloud = !!ck && (request.headers.get("X-Cloud-Key") || "") === ck;
    if ((users[who] || {}).role !== "admin" && !isCloud) return jerr("只有管理号能读金山登录态", 403);
    const obj = await getJSON(env, "kdauth", null);
    if (!obj) return jerr("云端还没有金山登录态（管理号机器上传一次）", 404);
    return J({ ok: true, cookies: obj.cookies || [], up: obj.up || 0 });
  }

  // ---------- 用友账密（云端存，跟管理号走）----------
  // 2026-10-08 用户口径：不管在哪台电脑登录管理号，都要能自动担起用友更新 →
  // 账密存 KV（yyauth），任何一台登着管理号的机器都能取到并自动登录用友。
  // 仅 admin 可读写；子账号机器走库存云中转，永远不需要这个。
  if (path === "/yyauth" && request.method === "GET") {
    const users = await getUsers(env);
    if ((users[who] || {}).role !== "admin") return jerr("只有管理号能读", 403);
    const d = await getJSON(env, "yyauth", null);
    return J({ ok: true, u: (d && d.u) || "", p: (d && d.p) || "" });
  }
  if (path === "/yyauth" && request.method === "POST") {
    const users = await getUsers(env);
    if ((users[who] || {}).role !== "admin") return jerr("只有管理号能设置", 403);
    const b = await request.json().catch(() => ({}));
    if (!b.u || !b.p) return jerr("账号和密码都要填");
    await env.KV.put("yyauth", JSON.stringify({
      u: String(b.u).slice(0, 40), p: String(b.p).slice(0, 60), up: Date.now() }));
    return J({ ok: true });
  }

  // ---------- 用友登录失败告警（2026-10-08）----------
  // 自动登录失败 → 上报云端告警；管理号软件每分钟轮询 GET，有新告警就亮横幅。
  // KV: yyalert = { ts, msg, by }。2026-10-26 收紧为仅管理号可 POST：
  // 用友账密（/yyauth）本就只有管理号能取，子账号机器永远不会跑用友登录，
  // 放开"任意登录者"只会给伪造告警留口子。
  if (path === "/yyalert" && request.method === "POST") {
    const usersGate = await getUsers(env);
    if ((usersGate[who] || {}).role !== "admin") return jerr("只有管理号能上报用友告警", 403);
    const b = await request.json().catch(() => ({}));
    const msg = String(b.msg || "").trim().slice(0, 200);
    if (!msg) return jerr("告警内容为空");
    const obj = { ts: Date.now(), msg, by: who };
    await env.KV.put("yyalert", JSON.stringify(obj));
    return J({ ok: true });
  }
  if (path === "/yyalert" && request.method === "GET") {
    const d = await getJSON(env, "yyalert", null);
    return J({ ok: true, ts: (d && d.ts) || 0, msg: (d && d.msg) || "", by: (d && d.by) || "" });
  }

  // ---------- 软件自更新中转（2026-10-08）：软件内一键升级，客户端不碰 GitHub ----------
  // 私有仓库 → worker 拿 GH_TOKEN 代查/代下。KV 不用；GH_TOKEN 是 secret_text binding。
  const GH_API = "https://api.github.com/repos/BAO-Ww/modelookup/releases/latest";
  // 审计（G4/优化）：GH 429 单独提示；200 但坏 JSON 不再裸抛 500
  async function ghLatest() {
    let r;
    try {
      r = await fetch(GH_API, { headers: {
        "Authorization": "Bearer " + (env.GH_TOKEN || ""),
        "User-Agent": "modelookup-worker", "Accept": "application/vnd.github+json" } });
    } catch (e) { return { __fail: "GitHub 网络不通（" + e.message + "）" }; }
    if (r.status === 429) return { __fail: "GitHub 限流中，稍后再试" };
    if (!r.ok) return { __fail: "GitHub 查询失败 HTTP " + r.status + "（检查 GH_TOKEN 配置）" };
    try { return await r.json(); } catch (e) { return { __fail: "GitHub 返回了异常数据（坏 JSON）" }; }
  }
  // 边缘缓存键（2026-10-29 用户令「下载提速」）：按 tag+plat 存，发新版自动换键，
  // 绝无旧包残留。.invalid 顶级域永远不解析，纯当 key 用。
  function appdlCacheKey(tag, plat) {
    return new Request("https://ml-appdl-cache.modelookup.invalid/" +
      String(tag || "") + "/" + String(plat || "").toLowerCase());
  }
  function setupAsset(rel, plat) {
    // 2026-10-11 Mac 端：?plat=mac 匹配 ModelLookup-mac-*.zip；不带 plat 仍走 exe（老客户端零影响）
    if (plat === "mac") {
      return (rel.assets || []).find((x) => /^ModelLookup-mac-[\w.]*\.zip$/i.test(x.name))
          || (rel.assets || []).find((x) => /^ModelLookup-mac.*\.zip$/i.test(x.name)) || null;
    }
    // 2026-10-13 手机 APP「检查更新」：?plat=apk 匹配 ModelLookup-Mobile-*.apk
    if (plat === "apk" || plat === "android") {
      return (rel.assets || []).find((x) => /^ModelLookup-Mobile-[\w.]*\.apk$/i.test(x.name))
          || (rel.assets || []).find((x) => /\.apk$/i.test(x.name)) || null;
    }
    const a = (rel.assets || []).find((x) => /^ModelLookup-Setup-\d[\w.]*\.exe$/i.test(x.name))
           || (rel.assets || []).find((x) => /\.exe$/i.test(x.name));
    return a || null;
  }
  if (path === "/appcheck" && request.method === "GET") {
    const rel = await ghLatest();
    if (rel.__fail) return jerr(rel.__fail, 502);
    if (!rel.tag_name) return jerr("GitHub 上没有 Release（检查 GH_TOKEN 配置）", 502);
    const a = setupAsset(rel, url.searchParams.get("plat") || "");
    // 2026-10-14 体检 P0-3：透传 GitHub 资产的 SHA-256（GitHub 自动算），客户端下载后
    // 流式校验——更新链上任一环被篡改，装包前就能拦下。旧资产没有 digest 字段时不带。
    const dg = (a && typeof a.digest === "string" && a.digest.indexOf("sha256:") === 0)
      ? a.digest.slice(7) : "";
    // 边缘缓存预热（2026-10-29）：发新版后第一个 /appcheck 就后台拉全量包回填 CF 边缘，
    // 用户下载时直接吃热缓存——CF→GitHub 这条腿快（几十秒），慢的是用户→CF 跨境腿。
    // 预热失败静默（缓存冷着走透传，零影响）；每个 tag+plat 只暖一次（KV 记账）。
    try {
      if (a && ctx && ctx.waitUntil && env.KV) {
        const wt = rel.tag_name + "/" + String(url.searchParams.get("plat") || "").toLowerCase();
        if ((await env.KV.get("appdl_warm")) !== wt) {
          const _warmKey = appdlCacheKey(rel.tag_name, url.searchParams.get("plat"));
          ctx.waitUntil((async () => {
            try {
              const wr = await fetch(a.url, { headers: {
                "Authorization": "Bearer " + (env.GH_TOKEN || ""),
                "User-Agent": "modelookup-worker", "Accept": "application/octet-stream" } });
              if (wr.ok && wr.body && wr.headers.get("content-length")) {
                await caches.default.put(_warmKey, new Response(wr.body, { status: 200, headers: {
                  "Content-Type": "application/octet-stream",
                  "Content-Length": wr.headers.get("content-length"),
                  "Cache-Control": "public, max-age=2592000" } }));
                await env.KV.put("appdl_warm", wt);
              }
            } catch (e) {}
          })());
        }
      }
    } catch (e) {}
    return J({ ok: true, tag: rel.tag_name, ver: String(rel.tag_name).replace(/^v/i, ""),
               name: a ? a.name : "", size: a ? a.size : 0, sha256: dg || undefined });
  }
  if (path === "/appdl" && request.method === "GET") {
    const rel = await ghLatest();
    if (rel.__fail) return jerr(rel.__fail, 502);
    if (!rel.tag_name) return jerr("GitHub 查询失败", 502);
    const a = setupAsset(rel, url.searchParams.get("plat") || "");
    if (!a) return jerr("Release 里没有安装包", 404);
    // 边缘缓存（2026-10-29 用户令「下载提速」）：预热见 /appcheck，全量请求顺手回填见下。
    // 命中 → 直接从 CF 边缘机房出流量，GitHub 跨境慢腿消失；未命中 → 照旧透传。
    // 安全细节：客户端并发分块要求 Range 必回 206——Cache API match 带 Range 会切片回 206，
    // 但万一缓存侧没切片（回 200），绝不能拿去糊 Range 客户端（会写错块），这种情况走透传。
    const _rng = request.headers.get("range");
    try {
      const _ck = appdlCacheKey(rel.tag_name, url.searchParams.get("plat"));
      if (_rng) _ck.headers.set("range", _rng);
      const hit = await caches.default.match(_ck);
      if (hit && (hit.status === 206 || !_rng)) {
        const h = new Headers(hit.headers);
        h.set("Content-Type", "application/octet-stream");
        h.set("Content-Disposition", 'attachment; filename="' + a.name + '"');
        h.set("Accept-Ranges", "bytes");
        h.set("X-Cache", "HIT");
        return new Response(hit.body, { status: hit.status, headers: h });
      }
    } catch (e) {}
    const dh = {          // API asset URL + octet-stream = 原始下载
      "Authorization": "Bearer " + (env.GH_TOKEN || ""),
      "User-Agent": "modelookup-worker", "Accept": "application/octet-stream" };
    if (_rng) dh["Range"] = _rng;
    const dr = await fetch(a.url, { headers: dh });
    if (!dr.ok || !dr.body) return jerr("安装包下载失败（GitHub 侧）", 502);
    let _body = dr.body, _st = dr.status;
    // 全量 200 顺手回填缓存（206 不能进 Cache API；老客户端单流全量下载也能焐热缓存）。
    // tee 双分支：一支给用户下，一支 waitUntil 灌缓存，互不拖慢。
    if (dr.status === 200 && !_rng) {
      try {
        const _cl = dr.headers.get("content-length");
        if (_cl) {
          const [b1, b2] = dr.body.tee();
          const _put = caches.default.put(appdlCacheKey(rel.tag_name, url.searchParams.get("plat")),
            new Response(b1, { status: 200, headers: {
              "Content-Type": "application/octet-stream", "Content-Length": _cl,
              "Cache-Control": "public, max-age=2592000" } }));
          if (ctx && ctx.waitUntil) ctx.waitUntil(_put.catch(() => {}));
          _body = b2;
        }
      } catch (e) {}
    }
    const h = { "Content-Type": "application/octet-stream",
                "Content-Disposition": 'attachment; filename="' + a.name + '"',
                "Accept-Ranges": "bytes" };
    if (dr.headers.get("content-length")) h["Content-Length"] = dr.headers.get("content-length");
    if (dr.headers.get("content-range")) h["Content-Range"] = dr.headers.get("content-range");
    return new Response(_body, { status: _st, headers: h });  // 206 分段/200 全量都按源状态回
  }

  // ---------- 云端更新中转（2026-10-09 v2.8 全云端口径）----------
  // 「全部更新」= 软件让 worker 拿 GH_TOKEN 触发 GitHub Actions（金山拉表 / 用友拉库存），
  // 跑完各机器软件从 /xlsxcloud /stockcloud 自动同步。GH_TOKEN 需带 workflow 权限。
  const CI_WF = { yy: "yonyou-cloud-stock.yml", kd: "kdocs-cloud-data.yml" };
  async function ghDispatch(wf) {
    const r = await fetch(
      "https://api.github.com/repos/BAO-Ww/modelookup/actions/workflows/" + wf + "/dispatches",
      { method: "POST",
        headers: { "Authorization": "Bearer " + (env.GH_TOKEN || ""),
                   "User-Agent": "modelookup-worker", "Accept": "application/vnd.github+json",
                   "Content-Type": "application/json" },
        body: JSON.stringify({ ref: "main", inputs: { mode: "cloud" } }) });   // 2026-12-20 断更兜底恒派云班（本机没干活才走到这，别再排死队）
    return r.status === 204;
  }
  async function ghLastRun(wf) {
    const r = await fetch(
      "https://api.github.com/repos/BAO-Ww/modelookup/actions/workflows/" + wf + "/runs?per_page=1",
      { headers: { "Authorization": "Bearer " + (env.GH_TOKEN || ""),
                   "User-Agent": "modelookup-worker", "Accept": "application/vnd.github+json" } });
    if (!r.ok) return null;
    const d = await r.json();
    const run = (d.workflow_runs || [])[0];
    return run ? { id: run.id, num: run.run_number, status: run.status,
                   con: run.conclusion, at: run.created_at } : null;
  }
  // 云端体检（2026-11-01）：最近 N 次 run 明细（带触发方式 event，分清本机哨兵/CF 兜底/手动）
  async function ghRuns(wf, n) {
    const r = await fetch(
      "https://api.github.com/repos/BAO-Ww/modelookup/actions/workflows/" + wf + "/runs?per_page=" + (n || 6),
      { headers: { "Authorization": "Bearer " + (env.GH_TOKEN || ""),
                   "User-Agent": "modelookup-worker", "Accept": "application/vnd.github+json" } });
    if (!r.ok) return null;
    const d = await r.json();
    return (d.workflow_runs || []).map(x => ({ id: x.id, num: x.run_number, status: x.status,
      con: x.conclusion, at: x.created_at, ev: x.event || "" }));
  }
  if (path === "/citrigger" && request.method === "POST") {
    // 审计（S2）：原来任何登录者都能触发 GitHub Actions。现在限管理号，
    // 或被明确勾了「更新面板」权限的子账号（面板上有更新按钮的人）；外加 60 秒节流。
    const users = await getUsers(env);
    const me = users[who] || {};
    if (me.role !== "admin" && !(me.perm && me.perm.updpanel))
      return jerr("没有触发云端更新的权限（要管理号，或勾了更新面板权限）", 403);
    const lt = +(await env.KV.get("ci_last")) || 0;
    if (Date.now() - lt < 60000)
      return jerr("刚触发过，1 分钟内不用重复点（云端任务跑完各机器会自动同步）", 429);
    const b = await request.json().catch(() => ({}));
    const want = String((b && b.wf) || "all");            // all | yy | kd
    if (want !== "all" && want !== "yy" && want !== "kd") return jerr("wf 参数不合法（all / yy / kd）", 400);
    const prev = {};
    for (const k of Object.keys(CI_WF)) prev[k] = (await ghLastRun(CI_WF[k]) || {}).id || 0;
    const out = {};
    if (want === "all" || want === "yy") out.yy = await ghDispatch(CI_WF.yy);
    if (want === "all" || want === "kd") out.kd = await ghDispatch(CI_WF.kd);
    if (!Object.keys(out).length || !Object.values(out).every(Boolean))
      return jerr("触发云端任务失败（检查 GH_TOKEN 是否有 workflow 权限）", 502);
    // 节流时间戳尽力而为：KV 额度爆的当天写不进去也别把整个触发搞失败（2026-10-10）
    try { await env.KV.put("ci_last", String(Date.now())); } catch (e) {}   // 触发成功才计时，失败可立即重试
    return J({ ok: true, triggered: out, at: new Date().toISOString(), prev });
  }
  if (path === "/cistatus" && request.method === "GET") {
    const yy = await ghLastRun(CI_WF.yy);
    const kd = await ghLastRun(CI_WF.kd);
    if (!yy || !kd) return jerr("GitHub 查询失败（检查 GH_TOKEN）", 502);
    let _cronlg = [];
    try { _cronlg = JSON.parse((await kvGetc(env, "cronlog")) || "[]"); } catch (e) {}
    return J({ ok: true, yy, kd, cron: _cronlg });   // cron：CF 派班日志（最近40条，方案B）
  }

  if (path === "/diag" && request.method === "GET") {
    // 云端体检（2026-11-01 用户令「看看云端的流程和到底干活还是没干活」）：只有管理号。
    // 聚合四路原料，一次带回：①数据新鲜度（xlsxm 小键）②CF 派班流水（cronlog）
    // ③两个抓取 workflow 最近 6 次 run ④本机 runner 在线状态。健康分/诊断结论前端算。
    const users = await getUsers(env);
    const me = users[who] || {};
    if (me.role !== "admin") return jerr("云端体检只有管理号能看", 403);
    const meta = (await getJSONc(env, "xlsxm", null)) || {};
    let cronLg = [];
    try { cronLg = JSON.parse((await kvGetc(env, "cronlog")) || "[]"); } catch (e) {}
    let yy = null, kd = null, runner = null;
    try { [yy, kd, runner] = await Promise.all([
      ghRuns(CI_WF.yy, 6), ghRuns(CI_WF.kd, 6), cronRunnerOnline(env)]); } catch (e) {}
    return J({ ok: true, xlsx: { ts: meta.ts || "", by: meta.by || "", up: +meta.up || 0 },
               cron: cronLg, yy, kd, runner, now: Date.now() });
  }

  return jerr("接口不存在", 404);
}
