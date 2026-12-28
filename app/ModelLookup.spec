# -*- mode: python ; coding: utf-8 -*-
"""型号查询 exe 打包配置（PyInstaller）。

构建：
  python -m PyInstaller --noconfirm --distpath dist_v1 --workpath build_v1 ModelLookup.spec

要点：
  · openpyxl / webview 必须是顶层 import，否则 PyInstaller 判为「延迟可选」不打包
  · webview 的 WebView2 DLL 由 hooks-contrib 的 hook-webview 自动收进去
  · 绝不把 cookies.json 打进包里（那是本机登录态，装到别人电脑上没意义还泄露）
"""
import os

from PyInstaller.utils.hooks import collect_data_files

HERE = os.path.abspath(os.path.dirname(SPEC))          # noqa: F821
A = os.path.join(HERE, "assets")

datas = [
    (os.path.join(A, "template.html"), "assets"),
    # 2026-10-15 用户拍板：不再内嵌出厂 payload.json（老数据倒退 10-07 实锤）——
    # 首装/缓存缺失时空载荷占位，60 秒同步循环拉云端重建
    (os.path.join(A, "images_cache.json"), "assets"),
    (os.path.join(A, "midea_prices.json"), "assets"),
    (os.path.join(A, "ronshen_prices.json"), "assets"),
    (os.path.join(A, "stock_rules.json"), "assets"),     # 库存口径单源（2026-10-24）
    (os.path.join(A, "icon.ico"), "assets"),
    # 发布图工厂（2026-10-17 闲鱼配文 Pro 并入）：官网索引 + URL 种子（pei_core.res_path 读 assets/pei/）
    (os.path.join(A, "pei", "haier_index.json"), "assets/pei"),
    (os.path.join(A, "pei", "casarte_index.json"), "assets/pei"),
    (os.path.join(A, "pei", "leader_index.json"), "assets/pei"),
    (os.path.join(A, "pei", "xdjdy_index.json"), "assets/pei"),
    (os.path.join(A, "pei", "site_urls_haier.txt"), "assets/pei"),
    (os.path.join(A, "pei", "site_urls_casarte.txt"), "assets/pei"),
    (os.path.join(A, "pei", "site_urls_leader.txt"), "assets/pei"),
    (os.path.join(A, "pei", "site_urls_xdjdy.txt"), "assets/pei"),
    # 白字套图品牌 logo（2026-11-03）：海尔/卡萨帝/统帅，dark=白底图用 white=深蓝横幅用
    (os.path.join(A, "logos", "haier_dark.png"), "assets/logos"),
    (os.path.join(A, "logos", "haier_white.png"), "assets/logos"),
    (os.path.join(A, "logos", "casarte_dark.png"), "assets/logos"),
    (os.path.join(A, "logos", "casarte_white.png"), "assets/logos"),
    (os.path.join(A, "logos", "leader_dark.png"), "assets/logos"),
    (os.path.join(A, "logos", "leader_white.png"), "assets/logos"),
]

a = Analysis(
    ["main.py"],
    pathex=[HERE],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "openpyxl", "et_xmlfile",
        "webview", "webview.menu", "webview.platforms.winforms",
        # 品类档案（2026-11-14）：蓝底卖点模板 + 聚光 PROMPT 必讲维度共用，必须打进包
        "copy_cats",
        "clr", "pythonnet", "clr_loader",
        # 促销首图合成（copywriter.make_featured）：主图 + 价格角标 PIL 拼图
        "PIL", "PIL.Image", "PIL.ImageDraw", "PIL.ImageFont",
        # 图像处理（蓝底渲染）：滤镜/统计/通道混合/增强
        "PIL.ImageFilter", "PIL.ImageStat", "PIL.ImageChops", "PIL.ImageEnhance",
        # goofish 内嵌自动化（xy_cdp，2026-10-17）：CDP 自动点「快速进入」+ 菜单路由探测
        "websocket",
        # 扫描版说明书 OCR 栈已砍（2026-12-25 用户令，省 ~90MB）：懒加载引用有兜底
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 图像数据是预先烤好的 dataURL；PIL 只给文案生成器拼促销首图用（2026-10-13 起要带）
    # numpy 已随 OCR 栈砍掉（2026-12-25），不再打进包
    excludes=["scipy", "pandas", "matplotlib",
              "numpy", "cv2", "shapely", "pyclipper",
              # v3.0.180 瘦身实补刀：12-25 砍 OCR 栈只停了依赖安装，懒加载 import 仍被
              # 字节码扫描跟进包（onnxruntime 75MB + rapidocr 全家）；layout 是 pymupdf
              # 自带的 AI 版面 ONNX 模型（49MB），代码只用 core 转图，本机实测 excludes 拦得住
              "rapidocr_onnxruntime", "onnxruntime", "pymupdf.layout",
              "PyQt5", "PyQt6", "PySide2", "PySide6", "IPython", "pytest",
              "setuptools", "pkg_resources", "wheel",
              "tkinter", "unittest", "pydoc_data",
              # 其它 pywebview 后端一律不要（Windows 只用 edgechromium/winforms）
              # ⚠ 千万别排除 webview.platforms.win32：winforms 顶层就 `from webview.platforms import win32`，
              #   排掉它会让 import winforms 直接失败，pywebview 会报成「You must have pythonnet installed」
              "webview.platforms.cef", "webview.platforms.gtk",
              "webview.platforms.qt", "webview.platforms.android",
              "webview.platforms.cocoa", "webview.platforms.mshtml"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ModelLookup",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,                 # 独立窗口应用，不要黑框
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(A, "icon.ico"),
)
