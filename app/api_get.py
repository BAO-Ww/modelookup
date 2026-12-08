# -*- coding: utf-8 -*-
"""本地服务 GET 路由（2026-10-11 拆分一期二级细拆：从 main.py 原样搬出，纯搬运零行为变化）。
ApiGetMixin.do_GET + _send——Handler(ApiGetMixin, ApiPostMixin, BaseHTTPRequestHandler)。
依赖方向：server 在依赖图顶层（Handler 触碰 7 个域，只能放这）。"""
import io
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request

import state
import winref
from cloud import _ver_gt, cloud_req
from config import APP_ID, APP_VERSION
from paths import wp
from payload import api_data_bytes, get_payload, img_bytes
from state import _tick, read_state, set_state
from updater import _suball_bg, _updateall_bg
from net import urlopen_ssl   # 2026-12-03 说明书接口：Mac 打包环境无根证书，走 SSL 兜底


class ApiGetMixin:
    """GET 路由（self 共享：_send 由本类提供，ApiPostMixin 经 MRO 复用）。"""

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path

        # ---------- 文案生成（2026-10-12，纯追加） ----------
        # ---------- 剪贴板读文本（2026-12-01 Mac 修复）：搜索框「点击=粘贴」原来走
        # navigator.clipboard.readText()，WKWebView 里没有授权提示 UI、永远被拒且静默
        # 失败 → Mac 上点了没反应。改走后端读系统剪贴板：Mac pbpaste / Win pywin32。 ----------
        if path == "/api/jshstatus":
            # 聚水潭绑定状态（2026-12-08）：cookie 是否存活
            try:
                import jsh as _jsh
                ok = _jsh.logged_in()
                has = bool(_jsh.cookies_load())
                self._send(200, json.dumps({"ok": True, "bound": ok, "hasCookie": has},
                                           ensure_ascii=False))
            except Exception as e:
                self._send(200, json.dumps({"ok": True, "bound": False, "err": str(e)},
                                           ensure_ascii=False))
            return

        if path == "/api/clipread":
            try:
                txt = ""
                if sys.platform == "darwin":
                    import subprocess as _sp
                    _r = _sp.run(["/usr/bin/pbpaste"], capture_output=True, timeout=5)
                    txt = _r.stdout.decode("utf-8", "ignore")
                elif os.name == "nt":
                    import win32clipboard
                    import win32con
                    win32clipboard.OpenClipboard()
                    try:
                        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                            txt = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT) or ""
                    finally:
                        win32clipboard.CloseClipboard()
                self._send(200, json.dumps({"ok": True, "text": txt}, ensure_ascii=False))
            except Exception as e:
                self._send(200, json.dumps({"ok": False, "msg": str(e), "text": ""},
                                           ensure_ascii=False))
            return

        if path == "/api/copy":
            q = urllib.parse.parse_qs(u.query)
            model = (q.get("model") or [""])[0].strip()
            kind = (q.get("kind") or ["l"])[0]
            force = (q.get("force") or ["0"])[0] in ("1", "true")
            openfolder = (q.get("open") or ["0"])[0] in ("1", "true")
            style = (q.get("style") or [""])[0]   # v2=文案新口径（2026-10-21 显示开关）
            if not model:
                self._send(400, json.dumps({"ok": False, "msg": "缺 model"}, ensure_ascii=False))
                return
            import copywriter
            if openfolder:
                # 打开图片文件夹（跨平台 reveal：Win 资源管理器 / Mac Finder）
                d = os.path.join(copywriter.copy_root(),
                                 copywriter.norm_model(model) or model)
                try:
                    from paths import reveal
                    reveal(d)
                    self._send(200, json.dumps({"ok": True}, ensure_ascii=False))
                except Exception as e:
                    self._send(500, json.dumps({"ok": False, "msg": str(e)}, ensure_ascii=False))
                return
            bg = (q.get("bg") or ["0"])[0] in ("1", "true")
            if bg:
                # Mac WKWebView fetch ~60s 超时（"Load failed" 实锤）→ 文案生成走后台，前端轮询 /api/jobget
                import jobman
                _ck = "copy:%s:%s" % (model, kind)

                def _do():
                    def _log(s):
                        state.LOG.append("[文案] " + str(s))
                        jobman.prog(_ck, str(s))
                        # 2026-11-14 取消闸：每个日志打点自查，点了取消立刻收工
                        if jobman.is_cancelled(_ck):
                            raise jobman.CancelledError("已取消")
                    return copywriter.enrich(model, kind, force, style, log=_log)
                if not jobman.submit(_ck, _do):
                    self._send(200, json.dumps({"ok": False, "msg": "该型号文案已在生成中，等一下"},
                                               ensure_ascii=False))
                    return
                self._send(200, json.dumps({"ok": True, "started": True}, ensure_ascii=False))
                return
            try:
                res = copywriter.enrich(model, kind, force, style,
                                        log=lambda s: state.LOG.append("[文案] " + s))
                self._send(200, json.dumps(res, ensure_ascii=False))
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "msg": "文案生成失败：%s" % e,
                                            "titles": [], "points": [], "desc": "", "xhs": [],
                                            "images": []}, ensure_ascii=False))
            return

        # ---------- 蓝底套图（2026-10-21，独立第三工具，与 /copy 写文案/婷宝配图零关系） ----------
        if path == "/api/kitset":
            q = urllib.parse.parse_qs(u.query)
            model = (q.get("model") or [""])[0].strip()
            force = (q.get("force") or ["0"])[0] in ("1", "true")
            openfolder = (q.get("open") or ["0"])[0] in ("1", "true")
            # 2026-11-25 用户令「重新生成只对文案有用」：copyonly=1 只重文案不渲染图
            copyonly = (q.get("copyonly") or ["0"])[0] in ("1", "true")
            if not model:
                self._send(400, json.dumps({"ok": False, "msg": "缺 model"}, ensure_ascii=False))
                return
            import kitset
            if openfolder:
                # 打开蓝底套图的图片文件夹（跨平台 reveal：Win 资源管理器 / Mac Finder）
                # 2026-10-31 重组后四张成片在 蓝底\ 子文件夹——打开要开到它，不能停型号根
                d = kitset.model_dir(model)
                bd = os.path.join(d, kitset.BLUE_SUB)
                try:
                    from paths import reveal
                    reveal(bd if os.path.isdir(bd) else d)
                    self._send(200, json.dumps({"ok": True}, ensure_ascii=False))
                except Exception as e:
                    self._send(500, json.dumps({"ok": False, "msg": str(e)}, ensure_ascii=False))
                return
            if (q.get("read") or ["0"])[0] in ("1", "true"):
                # 只读文案（白字窗 2026-11-03）：绝不触发生成，有 set.json 就回文案，没有就回空
                import kitset
                _j, _md = kitset._cfg_of(model)
                if _j and _j.get("cfg"):
                    # 2026-11-11 售后 4 版：read 也得带 aftersales（老 set.json 没有 → 单版兜底）
                    _afs = _j.get("aftersales") or ([_j["aftersale"]] if _j.get("aftersale") else [])
                    self._send(200, json.dumps({"ok": True, "model": _j.get("model") or model,
                                                "brand": (_j.get("cfg") or {}).get("brand") or "",
                                                "titles": _j.get("titles") or [],
                                                "points": _j.get("points") or [],
                                                "aftersale": _j.get("aftersale") or "",
                                                "aftersales": _afs,
                                                "url": (_j.get("cfg") or {}).get("url") or _j.get("src") or ""},
                                               ensure_ascii=False))
                else:
                    self._send(200, json.dumps({"ok": False, "empty": True}, ensure_ascii=False))
                return
            if (q.get("bg") or ["0"])[0] in ("1", "true"):
                # Mac WKWebView fetch ~60s 超时（"Load failed" 实锤）→ 生成走后台，前端轮询 /api/jobget
                import jobman
                _kk = "kitset:" + model

                def _do():
                    def _log(s):
                        state.LOG.append("[蓝底] " + str(s))
                        jobman.prog(_kk, str(s))
                        # 2026-11-14 取消闸：每步打点自查，点了取消立刻收工
                        if jobman.is_cancelled(_kk):
                            raise jobman.CancelledError("已取消")
                    try:
                        res = kitset.generate(model, force, log=_log,
                                              copyonly=1 if copyonly else 0,
                                              pickdone=(q.get("pickdone") or ["0"])[0] in ("1", "true"),
                                              skipsize=(q.get("skipsize") or ["0"])[0] in ("1", "true"))
                        res["dir"] = kitset.model_dir(model)
                        return res
                    except Exception as e:
                        # 2026-10-29 Mac 实锤：job 里炸了 app.log 啥都没有，远程没法查——
                        # 失败必记日志 + 上报诊断，再把异常抛回给 jobman 记进 job 状态
                        # 2026-11-26 TB 实锤 app.log 不存在上报恒空 → extra 带版本+traceback+
                        # kitset 目录文件头（KDX1 与否/手选图在不在），云端直接能看到死因
                        if isinstance(e, jobman.CancelledError):
                            raise
                        try:
                            import traceback as _tbf
                            state.LOG.append("[蓝底] 生成失败：%r" % e)
                            _kd = {}
                            try:
                                _kroot = kitset.model_dir(model)
                                for _dp, _dn, _fl in os.walk(_kroot):
                                    for _f in _fl[:60]:
                                        _fp = os.path.join(_dp, _f)
                                        try:
                                            with io.open(_fp, "rb") as _fh:
                                                _head = _fh.read(4).hex()
                                            _kd[os.path.relpath(_fp, _kroot)] = "%dB %s" % (
                                                os.path.getsize(_fp), _head)
                                        except OSError:
                                            pass
                            except Exception:
                                pass
                            _extra = {"ver": APP_VERSION, "err": repr(e)[:400],
                                      "tb": "".join(_tbf.format_exception(e))[-1800:],
                                      "kitdir": _kd}
                            import cloud
                            threading.Thread(target=cloud.client_log_upload,
                                             args=("kitset:fail %s" % model, _extra),
                                             daemon=True).start()
                        except Exception:
                            pass
                        raise
                if not jobman.submit(_kk, _do,
                                     _log=lambda s: state.LOG.append("[蓝底] " + s)):
                    # 2026-11-04 修「关窗重开不显示结果」：busy=true 让前端接管轮询，
                    # 不再当失败抛掉（旧窗口触发的 job 还在跑，重开窗必须能接上）
                    self._send(200, json.dumps({"ok": False, "busy": True, "msg": "该型号已在生成中，等一下"},
                                               ensure_ascii=False))
                    return
                self._send(200, json.dumps({"ok": True, "started": True}, ensure_ascii=False))
                return
            try:
                import kitset
                res = kitset.generate(model, force,
                                      log=lambda s: state.LOG.append("[蓝底] " + s),
                                      copyonly=1 if copyonly else 0,
                                      pickdone=(q.get("pickdone") or ["0"])[0] in ("1", "true"),
                                      skipsize=(q.get("skipsize") or ["0"])[0] in ("1", "true"))
                res["dir"] = kitset.model_dir(model)
                self._send(200, json.dumps(res, ensure_ascii=False))
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "msg": "蓝底套图生成失败：%s" % e},
                                           ensure_ascii=False))
            return

        # ---------- 选图面板：候选清单（2026-11-26 用户令「下载完了就全部铺出来我来选」） ----------
        if path == "/api/kitcands":
            q = urllib.parse.parse_qs(u.query)
            model = (q.get("model") or [""])[0].strip()
            if not model:
                self._send(400, json.dumps({"ok": False, "msg": "缺 model"}, ensure_ascii=False))
                return
            import kitset
            mdir = kitset.model_dir(model)
            items = []
            cj = os.path.join(mdir, "cand.json")
            if os.path.isfile(cj):
                try:
                    with io.open(cj, encoding="utf-8") as f:
                        items = (json.load(f) or {}).get("items") or []
                except Exception:
                    items = []
            if not items:
                # 清单缺失（老型号/清单落盘失败）→ 现扫兜底
                try:
                    items = kitset._write_cand_manifest(model, mdir) or []
                except Exception:
                    items = []
            prod = "product.png" if os.path.isfile(os.path.join(mdir, "product.png")) else ""
            size = "sizeimg.jpg" if os.path.isfile(os.path.join(mdir, "sizeimg.jpg")) else ""
            # 尺寸图2（2026-11-27 用户令：双机型号选两张合并）——手选文件存在就报相对路径
            size2 = ""
            for _d in (os.path.join(mdir, "官网"), mdir):
                if size2 or not os.path.isdir(_d):
                    continue
                for _f in sorted(os.listdir(_d)):
                    _st, _ex = os.path.splitext(_f)
                    if _ex.lower() in (".jpg", ".jpeg", ".png", ".webp") and \
                            (_st.startswith("尺寸图2") or _st.startswith("尺寸2")):
                        size2 = os.path.relpath(os.path.join(_d, _f), mdir).replace("\\", "/")
                        break
            self._send(200, json.dumps({"ok": True, "model": model, "items": items,
                                        "cur": {"main": prod, "size": size, "size2": size2}},
                                       ensure_ascii=False))
            return

        # ---------- 官网按钮：型号对应的官网产品详情页（2026-11-03 用户令「不要搜索页」） ----------
        if path == "/api/pagelink":
            q = urllib.parse.parse_qs(u.query)
            model = (q.get("model") or [""])[0].strip()
            if not model:
                self._send(400, json.dumps({"ok": False, "msg": "缺 model"}, ensure_ascii=False))
                return
            try:
                import kitset
                link, brand = kitset.page_link(model)
                self._send(200, json.dumps({"ok": bool(link), "url": link or "", "brand": brand or ""},
                                           ensure_ascii=False))
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "msg": str(e)}, ensure_ascii=False))
            return

        # ---------- 说明书按钮：海尔电子说明书 H5 直链（2026-12-02 用户令） ----------
        # 海尔官方电子说明书服务（hzy.haier.com/vipCode，与 eleInstruction H5 页同一后端，
        # 两步轻量 POST，非爬虫）：① 型号→内部物料码（getProductBrandNameByProductCode，
        # 取有 PDF 说明书的第一条）② 物料码→说明书 H5 地址（getProDescription）。
        # 任意一步失败 → 退回 eleInstruction 通用页（用户手输型号），按钮永不空手。
        if path == "/api/manual":
            q = urllib.parse.parse_qs(u.query)
            model = (q.get("model") or [""])[0].strip()
            if not model:
                self._send(400, json.dumps({"ok": False, "msg": "缺 model"}, ensure_ascii=False))
                return
            fallback = "https://hzy.haier.com/cn/vipcode/eleInstruction"
            try:
                # 2026-12-02 修正：import 必须在模块级——写在 handler 函数内会让
                # urllib 被编译期标记为局部变量，全部 GET 接口 UnboundLocalError 500
                # （CI 自检 run 281「本地服务 ❌」实锤）
                _B = "https://hzy.haier.com/vipCode/product/"

                def _post(op, data):
                    _req = urllib.request.Request(
                        _B + op, data=urllib.parse.urlencode(data).encode("utf-8"),
                        headers={"Content-Type": "application/x-www-form-urlencoded",
                                 "User-Agent": "Mozilla/5.0"})
                    # 2026-12-03 实锤：Mac 打包环境缺根证书，裸 urlopen 必报
                    # CERTIFICATE_VERIFY_FAILED（软件内实测 CWC10-B29BKU1）——说明书
                    # 两步接口永远失败退通用页，这就是「说明书没有」的真根因。
                    # 换 urlopen_ssl（同 app 全部 HTTPS 的兜底：默认上下文→SSL 错→不校验重试）。
                    return json.loads(urlopen_ssl(_req, timeout=15).read().decode("utf-8"))

                link = ""
                _r1 = _post("getProductBrandNameByProductCode", {"productCode": model})
                _rows = [x for x in (_r1.get("data") or [])
                         if isinstance(x, dict) and x.get("productCode")]
                # 2026-12-03 错配修复（用户实锤「说明书怎么不是对应的型号」——打开的是
                # 洗衣机 washerh5/FA08JM001）：接口模糊匹配会带回同码位其他产品，直接
                # 取 data[0] 可能不是这台。挑选口径四级：① productModel 与型号归一
                # （去空格+大写）全等且带 PDF 说明书 → ② 型号全等（没 PDF 也认，页面
                # 本身就是说明书）→ ③ 带 PDF 的第一条 → ④ 兜底第一条。
                def _norm_m(_s):
                    return str(_s or "").replace(" ", "").replace("　", "").upper()
                _nm0 = _norm_m(model)
                _pick = None
                for _ok in (
                    lambda x: _norm_m(x.get("productModel")) == _nm0
                    and str(x.get("pdfManualExist")) == "1",
                    lambda x: _norm_m(x.get("productModel")) == _nm0,
                    lambda x: str(x.get("pdfManualExist")) == "1",
                ):
                    _hit = [x for x in _rows if _ok(x)]
                    if _hit:
                        _pick = _hit[0]
                        break
                if _pick is None:
                    _pick = _rows[0]
                if _pick is not None:
                    _r2 = _post("getProDescription", {"code": _pick["productCode"]})
                    link = str(_r2.get("resultMsg") or "").strip()
                    if link and not link.lower().startswith("http"):
                        link = ""
                # 2026-12-03 用户令「不要在浏览器打开，直接在软件打开说明书」：
                # 软件内开一个说明书窗（pywebview 运行中建窗，server 线程直调，
                # 失败自动退系统浏览器不挡用）。标题带销售型号——H5 页面里显示的
                # 是海尔内部物料码（如 CWC10-B29BKU1→FA08JM001，抽屉式洗碗机走
                # washerh5 域），看着像「错型号」其实是本机物料码，窗口标题钉死
                # 销售型号治误判。
                _tgt = link or fallback
                _inapp = False
                try:
                    import webview
                    import threading as _th
                    # 2026-12-03 用户令「每次自适应每个型号的说明书大小」：说明书 H5
                    # 是手机版式（内容一列居中），固定 1100 宽两边全是空白。开窗后
                    # 后台量内容的实际 scrollWidth/Height，稳定了就把窗口收放到
                    # 刚好包住内容（不同型号说明书宽窄高矮各不同，每台量每台准）。
                    _win = webview.create_window("说明书 · " + model, _tgt,
                                                 width=560, height=860, hidden=True)

                    def _fit(_w):
                        def _job():
                            last = None
                            for _ in range(16):        # SPA 异步渲染，宽稳定才定窗
                                try:
                                    _wv = _w.evaluate_js(
                                        "(function(){var b=document.body,d=document.documentElement;"
                                        "return Math.max(b.scrollWidth||0,d.scrollWidth||0);})()")
                                    _hv = _w.evaluate_js(
                                        "(function(){var b=document.body,d=document.documentElement;"
                                        "return Math.max(b.scrollHeight||0,d.scrollHeight||0);})()")
                                    if _wv:
                                        last = (int(_wv), int(_hv))
                                except Exception:
                                    pass
                                time.sleep(0.5)
                            if last:
                                _fw = max(390, min(last[0] + 28, 1280))
                                _fh = max(520, min(last[1] + 60, 940))
                                # 2026-12-03 用户令「不够大的能不能放大到跟窗口那么大」：
                                # 有的说明书内容列比窗口窄（XQG100-H28E 实锤，四周灰边），
                                # 按窗口宽÷内容宽把页面 zoom 放大铺满（只放大不缩小，
                                # 上限 3 倍防糊），放大后重measure高度再定窗。
                                try:
                                    # 2026-12-03 用户令「不够大的能不能放大到跟窗口那么大」：
                                    # 页面流式（scrollWidth=视口宽），灰边来自页面自己居中的
                                    # 固定内容列（XQG100-H28E 实锤 ~376px）。探「可见内容列」
                                    # =比视口窄的最宽可见块，按（窗口宽-边距）÷列宽 zoom 放大
                                    # 铺满（只放大不缩小，上限 3 倍防糊），zoom 后重measure
                                    # 高度再定窗。ZoomLab 实测：zoom 在 WKWebView 生效
                                    # （列宽 376→526 精确 1.4 倍）。
                                    _col = _w.evaluate_js(
                                        "(function(){var w=0,"
                                        "cw=document.documentElement.clientWidth;"
                                        "document.querySelectorAll('body *')"
                                        ".forEach(function(e){"
                                        "var r=e.getBoundingClientRect();"
                                        "if(r.width>cw*0.95||r.width<200"
                                        "||r.height<80)return;"
                                        "if(r.width>w)w=r.width;});"
                                        "return w||0;})()")
                                    _col = int(_col or 0)
                                    _z = 1.0
                                    if _col and _col < _fw - 40:
                                        _z = min(max((_fw - 28) / float(_col),
                                                     1.0), 3.0)
                                    if _z > 1.001:
                                        _w.evaluate_js(
                                            "document.body.style.zoom=%.3f;" % _z)
                                        time.sleep(0.6)
                                        _hv2 = _w.evaluate_js(
                                            "(function(){var b=document.body,"
                                            "d=document.documentElement;"
                                            "return Math.max(b.scrollHeight||0,"
                                            "d.scrollHeight||0);})()")
                                        if _hv2:
                                            _fh = max(520, min(int(_hv2) + 60, 940))
                                except Exception:
                                    pass
                                try:
                                    _w.resize(_fw, _fh)
                                except Exception:
                                    pass
                        _th.Thread(target=_job, daemon=True).start()

                    def _on_loaded():
                        try:
                            _fit(_win)
                            _win.show()
                        except Exception:
                            try:
                                _win.show()
                            except Exception:
                                pass

                    try:
                        _win.events.loaded += _on_loaded
                    except Exception:
                        _on_loaded()
                    _inapp = True
                except Exception:
                    _inapp = False
                if not _inapp:
                    try:
                        from paths import open_url
                        open_url(_tgt)
                    except Exception:
                        pass
                self._send(200, json.dumps({"ok": True, "url": _tgt,
                                            "direct": bool(link), "inapp": _inapp},
                                           ensure_ascii=False))
            except Exception as e:
                # 网络抖动/接口变更：给通用页，前端照样能打开让用户手输
                self._send(200, json.dumps({"ok": True, "url": fallback, "direct": False,
                                            "msg": str(e)}, ensure_ascii=False))
            return

        # ---------- 官网按钮：开该型号对应的官网产品页（2026-11-03 用户令「不是对应图」） ----------
        if path == "/api/openweb":
            q = urllib.parse.parse_qs(u.query)
            tgt = (q.get("u") or [""])[0].strip()
            try:
                from paths import open_url
                open_url(tgt)
                self._send(200, json.dumps({"ok": True}, ensure_ascii=False))
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "msg": str(e)}, ensure_ascii=False))
            return

        if path.startswith("/api/kitimg/"):
            # 蓝底套图产物（kitset/<型号>/蓝底/img_N.jpg / set.json / product.jpg），只许读 kitset 目录
            import kitset
            core = urllib.parse.unquote(path[len("/api/kitimg/"):])
            # 2026-10-31 目录重组：老数据（根目录 img_N / AI6张_聚光）先整一次再读
            _m = core.split("/", 1)[0]
            if _m:
                try:
                    kitset.model_dir(_m)
                except Exception:
                    pass
            root = os.path.abspath(kitset.kit_root())
            fp = os.path.abspath(os.path.join(kitset.kit_root(), core))
            if not fp.startswith(root) or not os.path.isfile(fp):
                # 本地缺图 → 云端 R2 图库兜底（2026-11-10 任务25）：官网/ 子目录与根级
                # src_*.jpg 抓取图都在云端 gw/<型号>/...；命中就落盘缓存再回给前端，
                # 下次走本地。其他路径（蓝底/聚光等本机生成图）不进云端，直接 404。
                _hit = False
                try:
                    _parts = core.replace("\\", "/").split("/")
                    _base = _parts[-1].lower() if _parts else ""
                    if (len(_parts) >= 2 and _parts[1] in ("官网", "欣盛")) or _base.startswith("src_"):
                        import cloud as _cl
                        _raw, _err = _cl.kit_fetch_cloud(core)
                        if _raw:
                            os.makedirs(os.path.dirname(fp), exist_ok=True)
                            with open(fp, "wb") as _f:
                                _f.write(_raw)
                            _hit = True
                except Exception:
                    _hit = False
                if not _hit:
                    self._send(404, json.dumps({"ok": False, "msg": "no such kit file"}, ensure_ascii=False))
                    return
            ctype = "image/jpeg" if fp.lower().endswith((".jpg", ".jpeg")) else (
                "image/png" if fp.lower().endswith(".png") else "application/json")
            with open(fp, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return

        if path.startswith("/copyimg/"):
            # 文案配图（copy/<型号>/img_NN.jpg）：路径穿越防护，只许读 copy 目录
            import copywriter
            core = urllib.parse.unquote(path[len("/copyimg/"):])
            parts = core.split("/")
            if (len(parts) != 2 or not all(parts)
                    or ".." in parts[0] or ".." in parts[1] or "/" in parts[0] or "\\" in parts[0]
                    or "/" in parts[1] or "\\" in parts[1]):
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            fp = os.path.join(copywriter.copy_root(), parts[0], parts[1])
            root = os.path.abspath(copywriter.copy_root())
            if not os.path.abspath(fp).startswith(root) or not os.path.isfile(fp):
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            ext = os.path.splitext(fp)[1].lower()
            ctype = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                     ".webp": "image/webp"}.get(ext, "application/octet-stream")
            with io.open(fp, "rb") as f:
                raw = f.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            try:
                self.wfile.write(raw)
            except Exception:
                pass
            return
        # ---------- 文案路由结束 ----------

        if path in ("/", "/index.html"):
            _tick("WebView 来取页面了")
            p = wp("index.html")
            if not os.path.isfile(p):
                self._send(503, "页面还没生成", "text/plain; charset=utf-8")
                return
            with io.open(p, "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
            return

        if path == "/api/ping":
            self._send(200, json.dumps({"app": APP_ID, "ver": APP_VERSION}, ensure_ascii=False))
            return

        if path == "/api/data":
            _tick("WebView 来取数据了")
            try:
                self._send(200, api_data_bytes())
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "msg": str(e)}, ensure_ascii=False))
            return

        if path.startswith("/img/"):
            core = urllib.parse.unquote(path[5:])
            raw, ctype = img_bytes(core)
            if not raw:
                self._send(404, b"", "text/plain; charset=utf-8")
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            try:
                self.wfile.write(raw)
            except Exception:
                pass
            return

        if path == "/api/focus":
            try:
                winref.MAIN_WIN.restore()
                winref.MAIN_WIN.show()
            except Exception:
                pass
            self._send(200, json.dumps({"ok": True}, ensure_ascii=False))
            return

        if path == "/api/state":
            s = read_state()
            if not s.get("built"):
                try:
                    s["built"] = (get_payload().get("meta") or {}).get("built")
                except Exception:
                    pass
            # 开机自启状态（2026-10-25）：设置面板显示用（Mac 没有原生菜单，页面是唯一入口）
            try:
                from appwin import autostart_state
                s["autostart_on"] = bool(autostart_state())
            except Exception:
                s["autostart_on"] = True
            # 告警只给管理号看（子账号 machines 不轮询，字段清空省事）
            if state.PERM_STATE.get("role") != "admin":
                s["alert_ts"] = 0
                s["alert_msg"] = ""
            self._send(200, json.dumps(s, ensure_ascii=False))
            return

        if path == "/api/updateall":
            # 全部更新（云端版，2026-10-09）：触发 GitHub Actions → 云端跑完自动同步
            # GET = 查进度（页面轮询用）；带 ok=true 的 GET?start=1 或 POST = 启动
            if u.query.startswith("start=1") or self.command == "POST":
                wf = "all"
                if self.command == "POST":
                    try:
                        n = int(self.headers.get("Content-Length") or 0)
                        b = json.loads(self.rfile.read(n).decode("utf-8", "ignore") or "{}")
                        wf = b.get("wf") if b.get("wf") in ("all", "kd", "yy") else "all"
                    except Exception:
                        pass
                if state.PERM_STATE.get("role") not in (None, "admin"):
                    # 2026-11-05 用户令：子账号只从云端拉现成数据，不触发云端一条龙
                    if not state.allrun_try_start(lambda: read_state()["status"] in ("running", "login")):
                        self._send(200, json.dumps({"ok": False, "running": True,
                                                    "msg": "已有更新在进行中"}, ensure_ascii=False))
                        return
                    set_state("running", "正在从云端同步数据…")
                    threading.Thread(target=_suball_bg, args=(state.LOG.append, wf), daemon=True).start()
                    self._send(200, json.dumps({"ok": True, "running": True}, ensure_ascii=False))
                    return
                if not state.allrun_try_start(lambda: read_state()["status"] in ("running", "login")):
                    self._send(200, json.dumps({"ok": False, "running": True,
                                                "msg": "已有更新在进行中"}, ensure_ascii=False))
                    return
                set_state("running", "正在触发云端更新（GitHub Actions）…")
                threading.Thread(target=_updateall_bg, args=(state.LOG.append, wf), daemon=True).start()
                self._send(200, json.dumps({"ok": True, "running": True}, ensure_ascii=False))
                return
            self._send(200, json.dumps({"ok": True, "running": state._ALLRUN[0],
                                        "had_err": bool(state._ALLRUN[1]), "msg": state._ALLRUN[1],
                                        "summary": state._ALLRUN[2],
                                        "stage": state._ALLRUN[3], "pct": state._ALLRUN[4],
                                        "elapsed": int(time.time() - state._ALLRUN[5]) if state._ALLRUN[0] else 0},
                                       ensure_ascii=False))
            return

        if path == "/api/update":
            # 2026-10-10 全云端：本机直拉金山已退役 → 触发云端任务（同「全部更新」的 kd 分支）
            if state.PERM_STATE.get("role") not in (None, "admin"):
                # 2026-11-05 用户令：子账号只从云端拉现成表格，不触发云端一条龙
                if not state.allrun_try_start(lambda: read_state()["status"] in ("running", "login")):
                    self._send(200, json.dumps({"ok": False, "running": state._ALLRUN[0],
                                                "msg": "已有更新在进行中"}, ensure_ascii=False))
                    return
                set_state("running", "正在从云端同步数据…")
                threading.Thread(target=_suball_bg, args=(state.LOG.append, "kd"), daemon=True).start()
                self._send(200, json.dumps({"ok": True, "running": True}, ensure_ascii=False))
                return
            if not state.allrun_try_start(lambda: read_state()["status"] in ("running", "login")):
                self._send(200, json.dumps({"ok": False, "running": state._ALLRUN[0],
                                            "msg": "已有更新在进行中"}, ensure_ascii=False))
                return
            set_state("running", "正在触发云端更新（GitHub Actions）…")
            threading.Thread(target=_updateall_bg, args=(state.LOG.append, "kd"), daemon=True).start()
            self._send(200, json.dumps({"ok": True, "running": True}, ensure_ascii=False))
            return

        if path == "/api/stock":
            with state.STOCK_LOCK:
                self._send(200, json.dumps(state.STOCK, ensure_ascii=False))
            return

        if path == "/api/cancel":
            set_state("error", "已取消")
            self._send(200, json.dumps({"ok": True}, ensure_ascii=False))
            return

        if path == "/api/appcheck":
            # 软件自更新：查云端（worker 转发 GitHub 最新 Release），跟本机版本比
            # 2026-10-11 Mac 端：worker 加了 ?plat=mac 匹配 ModelLookup-mac-*.zip 资产
            _ac = "/appcheck?plat=mac" if sys.platform == "darwin" else "/appcheck"
            j, err = cloud_req(_ac, timeout=30)
            if err or not j or not j.get("ok"):
                self._send(200, json.dumps({"ok": False,
                                            "msg": err or (j or {}).get("msg") or "查询失败"},
                                           ensure_ascii=False))
                return
            latest = str(j.get("ver") or "")
            self._send(200, json.dumps({
                "ok": True, "cur": APP_VERSION, "latest": latest, "tag": j.get("tag"),
                "name": j.get("name"), "size": j.get("size"),
                "newer": _ver_gt(latest, APP_VERSION)}, ensure_ascii=False))
            return

        if path == "/api/pubcache":
            # /puball 整包的落盘镜像（读）：WebView2 被托盘硬杀时 localStorage 偶发没落盘，
            # 「已发布/子用户发布」就回退成干等 9s 的 /puball。页面启动时没缓存就先从这里兜底。
            f = wp("pubcache.json")
            try:
                if os.path.isfile(f):
                    with open(f, encoding="utf-8") as fh:
                        self._send(200, fh.read())
                else:
                    self._send(200, '{"ok":false}')
            except Exception:
                self._send(200, '{"ok":false}')
            return

        if path == "/api/token":
            # 登录态镜像（读）：页面启动时 localStorage 没有 token 就从这里兜底恢复。
            # 背景：托盘「退出」会硬杀进程，WebView2 的 localStorage 偶发没落盘 → 每次都要重登。
            f = wp("auth_token.json")
            tok = None
            try:
                if os.path.isfile(f):
                    with open(f, encoding="utf-8") as fh:
                        tok = fh.read().strip() or None
            except Exception:
                tok = None
            self._send(200, json.dumps({"token": tok}, ensure_ascii=False))
            return

        # ---------- 发布图工厂（2026-10-17，闲鱼配文 Pro 并入） ----------
        if path == "/api/pubwork":
            # 抓素材：本地已有 info.json 直接返回；没有则起后台线程走抓取链，前端轮询 /api/pubjob
            q = urllib.parse.parse_qs(u.query)
            model = (q.get("model") or [""])[0].strip()
            if not model:
                self._send(400, json.dumps({"ok": False, "msg": "缺 model"}, ensure_ascii=False))
                return
            import pubwork
            info = pubwork.load_info(model)
            if info and not (q.get("force") or ["0"])[0] in ("1", "true"):
                self._send(200, json.dumps({"ok": True, "cached": True, "info": {
                    "brand": info.get("brand"), "model": info.get("model"),
                    "title": info.get("title") or info.get("pname"), "price": info.get("price"),
                    "props": info.get("props") or [], "n_imgs": len(pubwork._img_files(info["dir"]))},
                    "job": pubwork.job_state()}, ensure_ascii=False))
                return
            if pubwork.job_state()["running"]:
                # 2026-11-04：busy=true（前端排队接管用）
                self._send(200, json.dumps({"ok": False, "busy": True, "msg": "已有任务在跑：" + pubwork.busy_msg()}, ensure_ascii=False))
                return
            pubwork._job_begin(model, "抓素材")
            def _w():
                try:
                    inf = pubwork.work(model, prog=pubwork._job_prog)
                    pubwork._save_info(inf)
                    pubwork._job_prog(100, "素材就绪")
                    pubwork._job_end(True)
                except Exception as e:
                    pubwork._job_end(False, str(e))
            threading.Thread(target=_w, daemon=True).start()
            self._send(200, json.dumps({"ok": True, "started": True}, ensure_ascii=False))
            return

        if path == "/api/publib":
            q = urllib.parse.parse_qs(u.query)
            model = (q.get("model") or [""])[0].strip()
            if not model:
                self._send(400, json.dumps({"ok": False, "msg": "缺 model"}, ensure_ascii=False))
                return
            import pubwork
            self._send(200, json.dumps(pubwork.lib(model), ensure_ascii=False))
            return

        if path == "/api/pubai":
            # AI 连接状态：ping=1 时真调一次 GLM（对齐闲鱼配文pro「AI 连接测试」按钮）
            import copywriter
            q = urllib.parse.parse_qs(u.query)
            if (q.get("ping") or ["0"])[0] in ("1", "true"):
                try:
                    r = copywriter._chat("只输出两个字符：OK")
                    ok = bool(r) and "OK" in str(r).upper()
                    self._send(200, json.dumps({"ok": True, "ai": bool(copywriter._load_glm_key()),
                                                "ping": "ok" if ok else "fail",
                                                "raw": str(r)[:60]}, ensure_ascii=False))
                except Exception as e:
                    self._send(200, json.dumps({"ok": True, "ai": bool(copywriter._load_glm_key()),
                                                "ping": "fail", "msg": str(e)[:120]}, ensure_ascii=False))
                return
            self._send(200, json.dumps({"ok": True, "ai": bool(copywriter._load_glm_key())},
                                       ensure_ascii=False))
            return

        if path == "/api/pubjob":
            import pubwork
            self._send(200, json.dumps(pubwork.job_state(), ensure_ascii=False))
            return

        # ---------- 增强层 GET（2026-10-31 用户令「剩下的全改」） ----------
        if path == "/api/ex" or path.startswith("/api/ex/"):
            import extras
            q = urllib.parse.parse_qs(u.query)
            sub = path[len("/api/ex"):].strip("/")
            try:
                if sub == "":
                    r = extras.get_all()
                elif sub == "chg":
                    r = {"ok": True, "list": extras._load()["chg"][:600]}
                elif sub == "wall":
                    r = extras.wall()
                elif sub == "params":
                    r = extras.params_of((q.get("model") or [""])[0].strip())
                elif sub == "precheck":
                    r = extras.precheck((q.get("model") or [""])[0].strip(),
                                        (q.get("price") or [None])[0])
                elif sub == "jobs":
                    r = extras.jobs()
                elif sub == "changelog":
                    r = extras.changelog()
                elif sub == "hist":
                    r = extras.hist_of((q.get("model") or [""])[0].strip())
                elif sub == "copylist":
                    r = extras.list_copy((q.get("model") or [""])[0].strip())
                elif sub == "quota":
                    r = extras.quota_info()
                elif sub == "cands":
                    r = extras.candidates((q.get("model") or [""])[0].strip())
                else:
                    r = {"ok": False, "msg": "unknown"}
            except Exception as e:
                r = {"ok": False, "msg": extras.rep(e)}
            self._send(200, json.dumps(r, ensure_ascii=False))
            return

        if path == "/api/kitone":
            # 只重出单张（2026-10-31「只重出单张」）：n=1..4，走后台 + jobman 轮询
            q = urllib.parse.parse_qs(u.query)
            model = (q.get("model") or [""])[0].strip()
            try:
                n = int((q.get("n") or ["1"])[0])
            except Exception:
                n = 1
            if not model:
                self._send(400, json.dumps({"ok": False, "msg": "缺 model"}, ensure_ascii=False))
                return
            import jobman
            import kitset
            key = "kitone:%s:%d" % (model, n)

            def _do():
                return kitset.regen_one(model, n, log=lambda s: (
                    state.LOG.append("[蓝底·单张] " + s), jobman.prog(key, s)))
            if not jobman.submit(key, _do, _log=lambda s: state.LOG.append("[蓝底·单张] " + s)):
                self._send(200, json.dumps({"ok": False, "msg": "这张正在重出中，等一下"},
                                           ensure_ascii=False))
                return
            self._send(200, json.dumps({"ok": True, "started": True, "key": key}, ensure_ascii=False))
            return

        if path == "/api/kitfetch":
            # 只抓不渲染（2026-11-03 用户令「官网按键看我的机型图」）：
            # 卡片「官网」按钮的图库为空时，后台跑一遍抓取链补候选图
            q = urllib.parse.parse_qs(u.query)
            model = (q.get("model") or [""])[0].strip()
            if not model:
                self._send(400, json.dumps({"ok": False, "msg": "缺 model"}, ensure_ascii=False))
                return
            import jobman
            import kitset
            key = "kitfetch:%s" % model

            def _do():
                ok = kitset.fetch_candidates(model, log=lambda s: (
                    state.LOG.append("[官网图库] " + s), jobman.prog(key, s)))
                return {"ok": bool(ok), "msg": "" if ok else "官网/欣盛/中关村都没抓到这台的图"}
            if not jobman.submit(key, _do, _log=lambda s: state.LOG.append("[官网图库] " + s)):
                self._send(200, json.dumps({"ok": True, "key": key, "busy": True},
                                           ensure_ascii=False))
                return
            self._send(200, json.dumps({"ok": True, "key": key}, ensure_ascii=False))
            return

        if path == "/api/jobget":
            # 通用后台任务状态（2026-10-25，配合 jobman）：?key=kitset:<型号> / copy:<型号>:<kind> / pubqa:<型号>
            q = urllib.parse.parse_qs(u.query)
            jk = (q.get("key") or [""])[0].strip()
            if not jk:
                self._send(400, json.dumps({"ok": False, "msg": "缺 key"}, ensure_ascii=False))
                return
            import jobman
            j = jobman.state(jk)
            if j.get("running"):
                j.update(ok=True, phase="running")
            elif j.get("done"):
                if j.get("cancelled"):
                    j["phase"] = "cancelled"      # 2026-11-14：用户主动取消
                elif j.get("ok"):
                    j["phase"] = "done"
                else:
                    j["phase"] = "failed"
                    j["res"] = {"ok": False, "msg": j.get("err") or "任务失败"}
            else:
                j.update(ok=True, phase="idle")
            self._send(200, json.dumps(j, ensure_ascii=False))
            return

        if path == "/api/jobcancel":
            # 取消后台任务（2026-11-14 用户令「我连取消的按键都没有」）：立旗子，
            # 任务线程在下一个打点自查收工。GET 同 /api/jobget 风格。
            q = urllib.parse.parse_qs(u.query)
            jk = (q.get("key") or [""])[0].strip()
            if not jk:
                self._send(400, json.dumps({"ok": False, "msg": "缺 key"}, ensure_ascii=False))
                return
            import jobman
            hit = jobman.cancel(jk)
            self._send(200, json.dumps({"ok": True, "cancelled": bool(hit),
                                        "msg": "已请求取消" if hit else "任务已结束，无需取消"},
                                       ensure_ascii=False))
            return

        if path.startswith("/pubimg/"):
            # 发布图工厂静态图：/pubimg/<型号>/<文件> 或 /pubimg/<型号>/<子目录>/<文件>
            import pubwork
            core = urllib.parse.unquote(path[len("/pubimg/"):])
            parts = core.split("/")
            # 2026-11-03 白字分文件夹后最深 4 段：<型号>/白字/<蓝底|紫底>/img_N.jpg
            if not (2 <= len(parts) <= 4) or not all(parts) or any(
                    (".." in p) or ("/" in p) or ("\\" in p) for p in parts):
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            if len(parts) >= 2 and parts[1] in (pubwork.SPOT_SUB, "AI6张_聚光"):
                # 聚光四件套成品在 kitset/<型号>/聚光（2026-10-31 改名，旧请求名自动映射）
                if parts[1] != pubwork.SPOT_SUB:
                    parts[1] = pubwork.SPOT_SUB
                import kitset
                base = kitset.model_dir(parts[0])
                parts = parts[1:]
            elif len(parts) >= 2 and parts[1] == "白字":
                # 2026-11-26 用户令「婷的文件存储跟宝的一样」：白字产物在 kitset/<型号>/白字/，
                # 旧 peiwork/<型号>/白字/ 历史图回退兼容（读侧统一，前端零改动）
                import kitset as _ks
                _rel = parts[1:]
                _cands = [os.path.join(_ks.model_dir(parts[0]), *_rel),
                          os.path.join(pubwork.mdir(parts[0]), *_rel)]
                fp = next((c for c in _cands if os.path.isfile(c)), None)
                if not fp:
                    self._send(404, b"not found", "text/plain; charset=utf-8")
                    return
                ext = os.path.splitext(fp)[1].lower()
                ctype = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                         ".webp": "image/webp", ".bmp": "image/bmp"}.get(ext, "application/octet-stream")
                with io.open(fp, "rb") as f:
                    raw = f.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except Exception:
                    pass
                return
            else:
                base = pubwork.sroot()
            fp = os.path.join(base, *parts)
            root = os.path.abspath(base)
            if not os.path.abspath(fp).startswith(root) or not os.path.isfile(fp):
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            ext = os.path.splitext(fp)[1].lower()
            ctype = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                     ".webp": "image/webp", ".bmp": "image/bmp"}.get(ext, "application/octet-stream")
            with io.open(fp, "rb") as f:
                raw = f.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(raw)
            except Exception:
                pass
            return

        self._send(404, json.dumps({"ok": False, "msg": "not found"}, ensure_ascii=False))
