# -*- coding: utf-8 -*-
"""Mac（macOS / Apple Silicon）窗口域 — pywebview + WKWebView（cocoa 后端）。
2026-10-11 Mac 端新增。与 appwin.py（Windows/winforms）平行，Windows 代码零改动；
跨平台部分（原生菜单 / 云端跟随线程 / 用友告警轮询 / xlsx 跟随）直接复用 appwin。

与 Windows 版的行为差异（有意为之，Mac 惯例）：
  · 点红点/⌘W/⌘Q = 藏后台继续跑（2026-12-28 用户令，跟 Windows 托盘同款行为）；
    真退出走原生菜单「退出」（request_quit）；唤回 = 点 Dock 图标（单实例 activate_existing）
  · 开机自启走 LaunchAgent（~/Library/LaunchAgents），不是注册表
  · WKWebView 不支持 REMOTE_DEBUGGING_PORT，调试口子省略
依赖方向：appwin_mac 在 updater/cloud 之上（被 main 按平台分发调用）。
"""
import os
import plistlib
import subprocess
import sys
import threading
import time

import webview  # ⚠ 顶层 import（PyInstaller 规矩）

import state
import winref
from appwin import auto_updater, build_menu, yy_alert_loop    # 跨平台复用
from config import APP_NAME, HOST
try:                                      # 2026-11-02 用户令：窗口标题带版本号
    from config import APP_TITLE
except ImportError:
    APP_TITLE = APP_NAME
from paths import is_frozen, wp
from state import _tick, set_state
from updater import do_update, xinsheng_follower, xlsx_follower

_PLIST_LABEL = "cn.baozang.modelookup"


# ------------------------------------------------------------------ 真·退出（2026-12-28 用户令「点关闭=藏后台」配套）

_QUIT = {"v": False}        # 真·退出标志：原生菜单「退出」才置 True，closing 拦截器见标放行
_HIDDEN = {"v": False}      # 主窗口是否处于藏后台状态（closing 拦截置位，唤回清零）

def request_quit():
    """真退出入口（原生菜单「退出」，Windows 托盘退出对位）：置放行标后走 cocoa
    标准退出——closing 拦截器见标不再藏窗口，应用正常终止。
    更新器 os._exit(0) 硬退不经此路，自动更新重启不受拦截影响。"""
    _QUIT["v"] = True
    try:
        from AppKit import NSApp
        from PyObjCTools import AppHelper
        AppHelper.callAfter(NSApp.terminate_, None)
    except Exception:
        try:
            import AppKit
            AppKit.NSApp().terminate_(None)
        except Exception:
            os._exit(0)


# ------------------------------------------------------------------ Dock 图标/⌘Tab 唤回（v3.0.183）

def _install_dock_reopen():
    """修 v3.0.182「点红点藏后台后，点 Dock 图标叫不回窗口」：
    App 已在跑时点 Dock 图标，macOS 不会起新进程（单实例 activate_existing 的
    「再启动」链路根本触发不到），而是给 AppDelegate 发
    applicationShouldHandleReopen:hasVisibleWindows: —— pywebview 6.2.1 的
    AppDelegate 只实现了 terminate/SecureRestorableState，reopen 没人接；
    窗口又是 orderOut 藏的（非最小化，Dock 无缩略窗），结果点 Dock 毫无反应。
    这里用 objc.classAddMethod 给 pywebview 共享 AppDelegate 类补两个方法
    （类级生效，对已建实例同样有效；不动 pywebview 本体，零新依赖）：
      · applicationShouldHandleReopen:hasVisibleWindows: —— 点 Dock 图标；
      · applicationDidBecomeActive: —— ⌘Tab 等其他激活路径兜底（不发 reopen）。
    都只在「窗口确实藏了且非真退出」时 show()；装不上只落日志不影响使用，
    应急可用浏览器开 http://127.0.0.1:端口/api/focus 唤回。"""
    try:
        import objc
        from webview.platforms import cocoa as _cocoa

        def _maybe_show():
            if _QUIT["v"] or not _HIDDEN["v"]:
                return
            try:
                winref.MAIN_WIN.show()
                _HIDDEN["v"] = False
                _tick("Dock/激活唤回：主窗口已恢复显示")
            except Exception as e:
                _tick("Dock 唤回 show 失败：%r" % e)

        def _on_reopen(_self, _app, _has_visible):
            _maybe_show()
            return True

        def _on_active(_self, _note):
            _maybe_show()

        cls = _cocoa.BrowserView.AppDelegate
        # ⚠ pyobjc classAddMethod 的选择器必须是 bytes（传 str 会 TypeError）
        objc.classAddMethod(cls, b"applicationShouldHandleReopen:hasVisibleWindows:", _on_reopen)
        objc.classAddMethod(cls, b"applicationDidBecomeActive:", _on_active)
        _tick("Dock 唤回钩子已装（reopen + didBecomeActive）")
    except Exception as e:
        _tick("Dock 唤回钩子装不上（点 Dock 叫不回时应急：浏览器开 http://127.0.0.1:端口/api/focus）：%r" % e)


def _install_quit_fix():
    """修 v3.0.183「后台退不出去」（2026-12-30 用户令）：183 只把真退出留在应用内
    菜单「退出」一项——⌘Q / Dock 右键「退出」走的 applicationShouldTerminate_ 里
    pywebview 逐窗 should_close，被 closing 拦截器拦成藏后台，窗口看不见时
    系统级退出全死锁，只能强杀。这里给共享 AppDelegate 换上子类委托：
    任何系统级退出请求（⌘Q / Dock 右键退出 / 菜单退出）先置 _QUIT 放行标
    再走 pywebview 原判定 → 全部真退出；点红点仍是藏后台（windowShouldClose
    路径不经 terminate，不受影响）。换不上就落日志，行为同 183。"""
    try:
        import objc
        from AppKit import NSApp
        from webview.platforms import cocoa as _cocoa
        _Base = _cocoa.BrowserView.AppDelegate

        class _MLAppDelegate(_Base):
            def applicationShouldTerminate_(self, app):
                _QUIT["v"] = True        # 系统级退出请求 = 用户要真退，放行
                return objc.super(_MLAppDelegate, self).applicationShouldTerminate_(app)

        app = NSApp()
        if app is not None and app.delegate() is not None:
            app.setDelegate_(_MLAppDelegate.alloc().init())
            _tick("退出钩子已装（⌘Q/Dock右键退出/菜单退出=真退，红点=藏后台）")
    except Exception as e:
        _tick("退出钩子装不上（真退出仍只有菜单「退出」一项）：%r" % e)


# ------------------------------------------------------------------ 屏幕/窗口

def work_area():
    """主显示器可用区域 (x, y, w, h)（AppKit；拿不到就给个保守默认）。"""
    try:
        from AppKit import NSScreen
        f = NSScreen.mainScreen().visibleFrame()
        x, y = int(f.origin.x), int(f.origin.y)
        w, h = int(f.size.width), int(f.size.height)
        if w > 200 and h > 200:
            return x, y, w, h
    except Exception:
        pass
    return 0, 0, 1440, 900


def fit_window(want_w, want_h):
    """窗口别比屏幕还大（同 Windows 版算法）。"""
    x, y, W, H = work_area()
    w = min(want_w, max(900, int(W * 0.94)))
    h = min(want_h, max(620, int(H * 0.94)))
    return w, h, x + (W - w) // 2, y + (H - h) // 2


def _load_geo():
    """2026-12-03 用户令「窗口打开固定成那么大的」：主窗口记住上一次拖的大小/位置。
    读 win_geo.json，尺寸太小或整窗跑出屏幕等坏数据一律退回 fit_window 默认居中。"""
    try:
        import json as _json
        d = _json.load(open(wp("win_geo.json"), encoding="utf-8"))
        w, h = int(d["w"]), int(d["h"])
        x, y = int(d["x"]), int(d["y"])
        ax, ay, AW, AH = work_area()
        if w >= 900 and h >= 600 and AW > 200 and AH > 200:
            w = min(w, AW)
            h = min(h, AH)
            # 至少留 120×80 在可见区内，别让窗口藏到屏外找不回
            x = min(max(x, ax - w + 120), ax + AW - 120)
            y = min(max(y, ay - h + 80), ay + AH - 80)
            return w, h, x, y
    except Exception:
        pass
    return None


def _geo_saver():
    """每 2 秒把主窗口当前 geometry 落盘 win_geo.json。
    拖完/隐藏/正常退出/甚至崩溃，都保得住最后已知尺寸；窗口没起就静默跳过。"""
    while True:
        time.sleep(2)
        try:
            m = winref.MAIN_WIN
            if m is None:
                continue
            import json as _json
            _json.dump({"w": int(m.width), "h": int(m.height),
                        "x": int(m.x), "y": int(m.y)},
                       open(wp("win_geo.json"), "w", encoding="utf-8"))
        except Exception:
            pass


def _safe_menu():
    """原生菜单（cocoa 出现在系统菜单栏）。万一 pywebview 版本不支持也不挡启动。"""
    try:
        return build_menu()
    except Exception as e:
        state.LOG.append("Mac 原生菜单创建失败（页面按钮仍可用）：%s" % e)
        return None


# ------------------------------------------------------------------ 开机自启（LaunchAgent）

def _bundle_path():
    """当前运行的 .app 包路径；开发模式返回 None。"""
    if not is_frozen():
        return None
    exe = os.path.abspath(sys.executable)
    marker = os.path.sep + "Contents" + os.path.sep + "MacOS" + os.path.sep
    if marker in exe:
        return exe.split(marker)[0]
    return None


def _plist_path():
    d = os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents")
    return os.path.join(d, _PLIST_LABEL + ".plist")


def _launchagent_conf(bundle):
    return {"Label": _PLIST_LABEL,
            "ProgramArguments": ["/usr/bin/open", "-a", bundle],
            "RunAtLoad": True}


def autostart_enabled():
    """LaunchAgent 存在且指向当前包 = 已开启。"""
    try:
        with open(_plist_path(), "rb") as f:
            old = plistlib.load(f)
        bundle = _bundle_path()
        return old.get("Label") == _PLIST_LABEL and (not bundle or
            old.get("ProgramArguments") == ["/usr/bin/open", "-a", bundle])
    except Exception:
        return False


def _make_file_log():
    """Mac 落盘日志（2026-10-25）：.app 双击启动 stdout 全丢，排查只能靠截图猜。
    state.LOG 是「字符串直接 append 进列表」的机制（没人回调观察者），所以用泵：
    3 秒一轮把 LOG 里新出现的字符串镜像到 ~/Library/Application Support/ModelLookup/app.log
    （超 2MB 自动重开）。返回线程 target。"""
    import io
    from paths import wp

    def _pump():
        seen = 0
        while True:
            try:
                items = list(state.LOG)
                if len(items) > seen:
                    p = wp("app.log")
                    try:
                        if os.path.getsize(p) > 2 * 1024 * 1024:
                            os.remove(p)
                    except OSError:
                        pass
                    with io.open(p, "a", encoding="utf-8") as f:
                        for it in items[seen:]:
                            if isinstance(it, str):
                                f.write(time.strftime("[%m-%d %H:%M:%S] ") + it + "\n")
                    seen = len(items)
            except Exception:
                pass
            time.sleep(3)
    return _pump


def autostart_enable(log=None):
    """开机自启：写 LaunchAgent plist（open -a 拉起，Dock/菜单栏表现与手动打开一致）。"""
    try:
        if not is_frozen():
            return False
        if os.path.isfile(wp("autostart_off.txt")):
            return True          # 2026-10-25：用户关过自启，别再自动开回来
        bundle = _bundle_path()
        if not bundle or not os.path.isdir(bundle):
            if log:
                log("开机自启跳过：没找到 .app 包路径")
            return False
        os.makedirs(os.path.dirname(_plist_path()), exist_ok=True)
        conf = _launchagent_conf(bundle)
        if autostart_enabled():
            return True                      # 已配置好
        with open(_plist_path(), "wb") as f:
            plistlib.dump(conf, f)
        try:                                 # 让 launchd 立刻认识（失败下次登录生效）
            subprocess.Popen(["/bin/launchctl", "load", _plist_path()],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
        if log:
            log("已设置开机自启（LaunchAgent）：%s" % _plist_path())
        return True
    except Exception as e:
        if log:
            log("开机自启设置失败（不影响使用）：%s" % e)
        return False


def autostart_remove(log=None):
    try:
        try:
            subprocess.Popen(["/bin/launchctl", "unload", _plist_path()],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
        if os.path.isfile(_plist_path()):
            os.remove(_plist_path())
        if log:
            log("已取消开机自启")
        return True
    except Exception as e:
        if log:
            log("取消开机自启失败：%s" % e)
        return False


# ------------------------------------------------------------------ 主流程

def run_app(httpd, port, startup_xlsx=None):
    url = "http://%s:%d/" % (HOST, port)

    class _JsBridge:
        """页面 → Python 桥（同 Windows 版接口）。Mac 上 Ctrl+W = 藏进 Dock，
        点 Dock 图标或再次启动（单实例 activate_existing）唤回。"""
        def hide_main(self):
            try:
                winref.MAIN_WIN.hide()
            except Exception:
                pass

        def pick_folder(self):
            """系统选文件夹对话框（2026-10-24：素材存储路径设置用，同 Windows 版）。取消返回空串。"""
            try:
                res = winref.MAIN_WIN.create_file_dialog(webview.FOLDER_DIALOG)
                return str(res[0]) if res else ""
            except Exception:
                return ""

    _g = _load_geo()                        # 2026-12-03：有记忆用记忆，没记忆走默认
    w, h, x, y = _g if _g else fit_window(1480, 940)
    lw, lh, lx, ly = fit_window(1180, 860)

    winref.MAIN_WIN = webview.create_window(
        APP_TITLE,                             # 2026-11-02 用户令：标题带版本号
        url=url,
        width=w, height=h, x=x, y=y,
        min_size=(900, 600),
        background_color="#f5f7fb",
        text_select=True,
        menu=_safe_menu(),
        js_api=_JsBridge(),
    )
    _tick("主窗口对象建好（cocoa/WKWebView）")
    # 2026-12-28 用户令「点关闭时隐藏窗口，在后台运行而不是整个关闭」：
    # 红点 / ⌘W / ⌘Q 一律拦下 → 藏后台（跟 Windows 托盘同款行为），后台线程照跑；
    # 真退出走原生菜单「退出」（request_quit 置放行标后标准 terminate；
    # 更新器 os._exit(0) 硬退不经窗口关闭，自动更新重启不受影响）。
    # 唤回：点 Dock 图标再次启动 → 单实例 activate_existing → /api/focus（restore+show）。
    def _on_closing():
        if _QUIT["v"]:
            return True                       # 真退出：放行
        try:
            winref.MAIN_WIN.hide()
            _HIDDEN["v"] = True                # v3.0.183：记藏后台态，Dock/激活唤回用
        except Exception:
            pass
        return False                          # 平时：藏后台，不关

    try:
        winref.MAIN_WIN.events.closing += _on_closing
        _tick("已挂关闭拦截：点红点=藏后台，真退出走菜单「退出」")
    except Exception as e:
        _tick("Mac 关闭拦截装不上（点红点=退出，不影响使用）：%r" % e)
    # 登录窗口：先建好藏着（同 Windows 版，创建必须发生在 start() 之前）
    winref.LOGIN_WIN = webview.create_window(
        "登录金山文档 · 扫码后不用点任何按钮",
        html="<body style='background:#fff;font:14px sans-serif;padding:30px;color:#5b6577'>"
             "正在打开金山文档…</body>",
        width=lw, height=lh, x=lx, y=ly, min_size=(700, 520), hidden=True,
    )
    # 定时跟随线程统一在 after_start 起（2026-10-26 修：此处曾提前起过一份，
    # after_start 又起一份 → Mac 上每条跟随线程双跑、云端请求翻倍、告警双弹）

    def on_login_closed():
        winref.LOGIN_CLOSED.set()

    try:
        winref.LOGIN_WIN.events.closed += on_login_closed
    except Exception:
        pass

    winref.YY_WIN = webview.create_window(
        "用友登录 · 登录一次，之后点更新直接拉实时库存",
        html="<body style='background:#fff;font:14px sans-serif;padding:30px;color:#5b6577'>"
             "正在打开用友 YonSuite…</body>",
        width=520, height=680, hidden=True,
    )
    try:
        winref.YY_WIN.events.closed += lambda: winref.YY_CLOSED.set()
    except Exception:
        pass

    # 2026-12-08 用户令「所有找图/参数/说明书全从聚水潭找」：绑定窗口先建好藏着
    winref.JSH_WIN = webview.create_window(
        "绑定聚水潭 · 登录一次，抓图/参数/说明书全从商品档案拿",
        html="<body style='background:#fff;font:14px sans-serif;padding:30px;color:#5b6577'>"
             "正在打开聚水潭…</body>",
        width=lw, height=lh, x=lx, y=ly, min_size=(700, 520), hidden=True,
    )
    try:
        winref.JSH_WIN.events.closed += lambda: winref.JSH_CLOSED.set()
    except Exception:
        pass

    def on_main_closed():
        # Mac 惯例：关窗 = 退出。子窗口一并销毁、本地服务收摊。
        set_state("error", "窗口已关闭")
        for wref, ev in ((winref.LOGIN_WIN, winref.LOGIN_CLOSED),
                         (winref.YY_WIN, winref.YY_CLOSED),
                         (winref.JSH_WIN, winref.JSH_CLOSED)):
            try:
                if wref is not None and not ev.is_set():
                    wref.destroy()
            except Exception:
                pass
        try:
            httpd.shutdown()
        except Exception:
            pass
        # 2026-12-01 用户令「红叉就是关闭，不是最小化」：以前只收摊不退进程，
        # cocoa GUI 循环还在无窗口空转，窗口没了图标还在，看起来就像最小化。
        # 本机抓取哨兵由出图/同步线程承担，关窗后本机离线，云端 runner 自动
        # 兜底（2026-11-30 用户令），退出无副作用。关窗事件回调里直接
        # os._exit 会卡死 cocoa 主线程，甩延时线程退。
        threading.Timer(0.3, os._exit, args=(0,)).start()
    try:
        winref.MAIN_WIN.events.closed += on_main_closed
    except Exception:
        pass

    def after_start():
        _tick("webview.start() 的 GUI 循环已起来（cocoa）")
        _install_dock_reopen()                # v3.0.183：Dock 图标/⌘Tab 唤回钩子
        _install_quit_fix()                   # v3.0.184：⌘Q/Dock 退出=真退（修后台退不出去）
        state.LOG.append(lambda m: print("[%s] %s" % (APP_NAME, m)))
        threading.Thread(target=_make_file_log(), daemon=True).start()   # 日志泵 → app.log
        threading.Thread(target=_geo_saver, daemon=True).start()         # 窗口尺寸记忆落盘
        # 2026-10-25 实锤修复：Mac 端漏起跟随线程（10-11 建 Mac 端时没搬）——
        # 空载荷永远等不到云端同步（库里 0 个型号）、软件自更新也是死的。
        # 对齐 Windows appwin.after_start 的四条线程。
        threading.Thread(target=auto_updater, daemon=True).start()
        threading.Thread(target=xlsx_follower, daemon=True).start()
        threading.Thread(target=xinsheng_follower, daemon=True).start()
        threading.Thread(target=yy_alert_loop, daemon=True).start()   # 管理号轮询用友告警
        # 开机自启（LaunchAgent）；autostart_enable 内部尊重 autostart_off.txt 标记。
        # 要关：菜单「帮助 → 开机自启」点一下（或系统设置→登录项删除）。
        threading.Thread(target=autostart_enable, args=(state.LOG.append,),
                         daemon=True).start()
        if startup_xlsx:
            time.sleep(1.0)
            do_update(state.LOG.append, xlsx_path=startup_xlsx)

    _tick("准备调 webview.start()")
    # cocoa 不支持 REMOTE_DEBUGGING_PORT；private_mode=False 保住 localStorage
    # （「已发布」「我的定价」全在里面，端口不变的原因同 Windows 版）
    webview.start(after_start, gui="cocoa", debug=False,
                  private_mode=False, storage_path=wp("webview"),
                  http_server=False)
