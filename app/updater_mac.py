# -*- coding: utf-8 -*-
"""Mac 自更新（2026-10-11 Mac 端新增，与 updater.py 的 Windows 链平行，Windows 代码零改动）。

链路：worker /appcheck?plat=mac → /appdl?tag=X&plat=mac 下 ModelLookup-mac-*.zip →
ditto 解压到 staging → App 退出前在本进程内完成替换安装（2026-12-01 三改）：
    xattr 清隔离（对新包）→ 原子换名（旧→.old 备份，新→到位）→ 结构校验
    → open -n 起新版（launchd 独立拉起）→ 清备份 → 本进程退出让位

2026-11-30 / 12-01 排障结论（macOS 27.2 特有，两轮实测实锤）：
「杀掉自己→靠别的进程收尾」这条路在 27.2 上必死——GUI App 退出时 loginwindow
按 coalition 清算它名下全部派生服务（"force quit (caller responsible for
termination)" → "Queried N attributed services"）：Popen 子进程、setsid 脱离
的进程、甚至运行时 launchctl bootstrap 的 LaunchAgent 都被 SIGTERM（apply.log
永远停在 pkill rc=1）。因此唯一活路是退出前一切就绪；新实例由 launchd 独立
拉起（application.* 域，自己的 coalition），清算杀不到。
另：2026-10-12 的「先挪后装」回滚逻辑保留（rename 版）。

为什么无签名也能无感更新：Gatekeeper 只拦带 quarantine 隔离属性的文件（浏览器下载
才打）。本更新器程序内 HTTP 下载 + ditto 解压，落盘文件不带 quarantine → 替换后
直接能跑，不弹任何拦截。首次安装（DMG 拖拽）才有 Gatekeeper 提示。
"""
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

import state
from net import urlopen_ssl
import winref
from cloud import _cloud_token, cloud_req
from config import APP_ID, CLOUD_HOST, _CLOUD_UA
from paths import is_frozen, wp


def _dl_direct_fallback(tag, ver, zipf, log, proxy, _dlp, _pg):
    """worker /appdl 通道挂了（502/下载不全）→ 直连 GitHub release 资产兜底。
    （2026-12-09 根治：GH_TOKEN 失效连带 worker 代下 401→502，一键自更新卡死实锤。
    本机 gh_token.txt 管理号已持久化；没有令牌自动跳过。）"""
    try:
        gt = ""
        try:
            with io.open(wp("gh_token.txt"), encoding="utf-8") as f:
                gt = f.read().strip()
        except Exception:
            gt = ""
        if not gt:
            log("直连兜底跳过：本机没有 gh_token.txt")
            return 0
        asset = "ModelLookup-mac-%s.zip" % (ver or "")
        url = ("https://github.com/BAO-Ww/modelookup/releases/download/"
               + urllib.parse.quote(tag) + "/" + urllib.parse.quote(asset))
        log("自更新兜底：worker 通道没下到，直连 GitHub release 试一次…")
        hdrs = {"User-Agent": _CLOUD_UA, "Authorization": "token " + gt,
                "Accept": "application/octet-stream"}
        got, _total = _dlp(url, hdrs, zipf, proxy=proxy, progress=_pg, log=log)
        return got
    except Exception as e:
        try:
            os.remove(zipf)
        except Exception:
            pass
        log("直连兜底失败：%s" % e)
        return 0


def app_bundle_path():
    """当前运行的 .app 包路径（frozen 时）；开发模式返回 None。"""
    if not is_frozen():
        return None
    exe = os.path.abspath(sys.executable)
    marker = os.path.sep + "Contents" + os.path.sep + "MacOS" + os.path.sep
    if marker in exe:
        return exe.split(marker)[0]
    return None


def _ulog(msg):
    """自更新专用逐行落盘（2026-12-01 新增）。

    app.log 是缓冲写，os._exit 会把尾巴丢掉——前两次排障时「新包就绪」
    等关键日志全被吞就是这个原因。自更新全程的关键步骤另落一份 update_mac.log
    （~/Library/Application Support/ModelLookup/），每行即写即刷，排障有据可查。
    """
    try:
        p = os.path.join(os.path.expanduser("~"), "Library", "Application Support",
                         APP_ID, "update_mac.log")
        with io.open(p, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _app_install_bg(log):
    """软件自更新（Mac 版）：从云端下 zip → 解压校验 → 退出并替换 .app。"""
    try:
        dst_app = app_bundle_path()
        if not dst_app or not os.path.isdir(dst_app):
            state.set_state("error", "开发模式不支持自更新（找不到 .app 包）")
            return
        j, err = cloud_req("/appcheck?plat=mac", timeout=30)
        if err or not j or not j.get("ok"):
            state.set_state("error", "查询新版本失败：%s" % (err or (j or {}).get("msg")))
            return
        tag = str(j.get("tag") or "")
        ver = str(j.get("ver") or "")
        log("自更新(Mac)：开始下载 %s（%.1f MB）…"
            % (j.get("name") or tag, (j.get("size") or 0) / 1048576.0))
        state.set_state("running", "正在下载 Mac 新版 v%s（几十 MB，视网速 1-5 分钟）…" % ver)
        tok = _cloud_token()
        req = urllib.request.Request(CLOUD_HOST + "/appdl?tag="
                                     + urllib.parse.quote(tag) + "&plat=mac")
        req.add_header("X-Token", tok)
        req.add_header("User-Agent", _CLOUD_UA)
        # 更新下载挂节点（2026-10-29 用户令）：settings.json 配了 update_proxy 就走它。
        try:
            from paths import update_proxy as _upd_proxy
            _upx = _upd_proxy()
        except Exception:
            _upx = None
        if _upx:
            log("自更新(Mac)：下载走代理 %s" % _upx)
        work = os.path.join(tempfile.gettempdir(), "modelookup_update")
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(work, exist_ok=True)
        zipf = os.path.join(work, "ModelLookup-mac.zip")
        # 并发分块下载（2026-10-29 用户令，与 Windows 端同款）：8 路并发约 5 倍速，
        # 源不支持分段自动退单流，SHA-256 校验兜底完整性。
        from net import dl_parallel as _dlp

        def _pg(got, total):
            if total:
                state.set_state("running",
                                "正在下载新版本 v%s… %d%%" % (ver, got * 100 // total))

        got, total = _dlp(req.get_full_url(), dict(req.headers), zipf,
                          proxy=_upx, progress=_pg, log=log)
        if got < 1048576:
            got = _dl_direct_fallback(tag, ver, zipf, log, _upx, _dlp, _pg)
        if got < 1048576:
            state.set_state("error", "更新包下载不完整（%d 字节），重试一次" % got)
            return
        # 2026-10-12：appcheck 返回的是 Release 资产真实大小，对账防半截包（64KB 容差）
        exp = int(j.get("size") or 0)
        if exp and abs(got - exp) > 65536:
            state.set_state("error", "更新包不完整（收到 %.1f MB / 应为 %.1f MB），重试一次"
                            % (got / 1048576.0, exp / 1048576.0))
            return
        # 2026-10-14 体检 P0-3：SHA-256 完整性校验（与 Windows 端同款，worker 透传 GitHub digest）
        want_sha = str(j.get("sha256") or "")
        if want_sha:
            h = hashlib.sha256()
            with io.open(zipf, "rb") as f:
                for chunk in iter(lambda: f.read(1048576), b""):
                    h.update(chunk)
            if h.hexdigest() != want_sha:
                shutil.rmtree(work, ignore_errors=True)
                state.set_state("error", "更新包校验失败（SHA-256 不匹配，已丢弃），未安装")
                return
            log("自更新(Mac)：SHA-256 校验通过")
        log("自更新(Mac)：下载完成（%.1f MB），解压校验…" % (got / 1048576.0))
        state.set_state("running", "正在解压新版本…")
        rc = subprocess.run(["/usr/bin/ditto", "-x", "-k", zipf, work],
                            capture_output=True, timeout=300)
        new_app = os.path.join(work, "ModelLookup.app")
        if rc.returncode != 0 or not os.path.isdir(new_app):
            state.set_state("error", "更新包解压失败（zip 里应有 ModelLookup.app）")
            return
        log("自更新(Mac)：新包就绪，本机内直接替换安装…")
        _ulog("新包解压就绪：%s" % new_app)
        state.set_state("running", "正在替换安装新版，几秒后自动重开…")

        # ---- 2026-12-01 三次修复（帮助进程路线彻底废弃，改为 App 退出前本进程内完成）----
        # 27.2 的清算机制（00:34 现场实锤）：App 退出时 loginwindow 按 coalition
        # 清算它名下全部派生服务——"force quit (caller responsible for termination)"
        # → "Queried N attributed services" → Popen 子进程 / setsid 进程 / 运行时
        # bootstrap 的 launchd agent 全被 SIGTERM（11-30 15:50、12-01 00:34 两次实锤，
        # apply.log 永远停在 pkill rc=1）。因此任何「杀掉自己→靠别人收尾」的链路都活不了。
        # 新链路（全程本进程内，退出前一切就绪）：
        #   ① xattr 清隔离（对 staging 新包，先做——换名后本进程随时可能退出）
        #   ② 原子换名：旧包→.old 备份，staging 新包→到位（两次 rename，窗口毫秒级）
        #   ③ 结构校验，失败回滚 .old
        #   ④ open -n 起新版（launchd 独立拉起、自己的 coalition，杀不到）
        #   ⑤ 本进程 os._exit 让位（此刻名下已无任何派生服务，清算空转）
        _ulog("开始本机内替换安装")
        xrc = subprocess.run(["/usr/bin/xattr", "-cr", new_app],
                             capture_output=True, timeout=120)
        if xrc.returncode != 0:
            _ulog("xattr 清隔离失败 rc=%s，旧版未动" % xrc.returncode)
            state.set_state("error", "更新包清隔离失败（xattr），未安装。点「重新派发」重试")
            return
        old_app = dst_app + ".old"
        shutil.rmtree(old_app, ignore_errors=True)   # 清上次失败残留的备份
        # 原子换名（同卷 rename，瞬时完成；staging 是 ditto -x 解出来的完整包，
        # 权限/结构已带齐，直接改名即位，比 ditto 复制快且无半截窗口）
        try:
            os.rename(dst_app, old_app)
        except OSError as e:
            _ulog("旧包改名失败：%s" % e)
            state.set_state("error", "自更新失败（旧包改名 %s）：%s" % (dst_app, e))
            return
        try:
            try:
                os.rename(new_app, dst_app)          # 同卷 rename，瞬时
            except OSError:
                # 跨卷（EXDEV 等）降级：ditto 复制（保结构/权限），完成后删 staging 源
                _ulog("rename 跨卷失败，降级 ditto 复制")
                drc = subprocess.run(["/usr/bin/ditto", new_app, dst_app],
                                     capture_output=True, timeout=600)
                if drc.returncode != 0:
                    raise OSError("ditto 复制失败 rc=%s" % drc.returncode)
                shutil.rmtree(new_app, ignore_errors=True)
        except OSError as e:
            try:
                os.rename(old_app, dst_app)          # 回滚，旧版原样恢复
                _ulog("新包改名失败已回滚：%s" % e)
            except OSError:
                _ulog("新包改名失败且回滚也失败！请手动把 %s 改回 %s" % (old_app, dst_app))
            state.set_state("error", "自更新失败（新包改名 %s）：%s" % (dst_app, e))
            return
        if not os.path.isdir(dst_app + os.sep + "Contents" + os.sep + "MacOS"):
            # 换上去了但结构不对 → 回滚
            shutil.rmtree(dst_app, ignore_errors=True)
            try:
                os.rename(old_app, dst_app)
                _ulog("新包结构异常，已回滚旧版")
            except OSError:
                _ulog("新包结构异常且回滚失败！请手动把 %s 改回 %s" % (old_app, dst_app))
            state.set_state("error", "新包结构异常，已回滚旧版，未升级")
            return
        _ulog("替换完成：新版已就位 %s，备份在 %s" % (dst_app, old_app))
        log("自更新(Mac)：替换完成，拉起新版…")
        state.set_state("running", "新版已就位，软件马上自动换成新版本…")
        # open -n：本实例还活着，普通 open 只会激活旧窗口；-n 强制从新包新开实例。
        # 新实例由 launchd 独立拉起（application.* 域，自己的 coalition），
        # 与本进程脱钩；旧实例的互斥端口在 os._exit 后自动释放，
        # 新实例按「僵尸实例」路径绕过互斥量正常起（main.py 已有该兜底）。
        orc = subprocess.run(["/usr/bin/open", "-n", dst_app],
                             capture_output=True, timeout=30)
        if orc.returncode != 0:
            _ulog("open -n 失败 rc=%s，回滚旧版" % orc.returncode)
            shutil.rmtree(dst_app, ignore_errors=True)
            try:
                os.rename(old_app, dst_app)
            except OSError:
                pass
            state.set_state("error", "新版拉起失败已回滚旧版：%s"
                            % (orc.stderr.decode("utf-8", "ignore")[:120] or "open 报错"))
            return
        _ulog("新版已由 launchd 拉起，备份清理后本进程退出")
        shutil.rmtree(old_app, ignore_errors=True)   # 备份清理（装好判据已过）
        try:
            if winref.MAIN_WIN is not None:
                winref.MAIN_WIN.hide()
        except Exception:
            pass
        time.sleep(1.5)                      # 给新版 spawn 留半拍，再退出
        _ulog("done：本进程 os._exit 让位")
        os._exit(0)
    except Exception as e:
        state.set_state("error", "自更新失败：%s" % e)
