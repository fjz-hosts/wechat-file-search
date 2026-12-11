# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

datas = [("app/static", "app/static"), ("app/changelog.json", "app"),
         ("app/tools/qqkey", "app/tools/qqkey"),
         ("integration/chatseek_mcp.py", "integration"),
         ("integration/skill/chatseek", "integration/skill/chatseek")]
binaries = []
hiddenimports = ["pymupdf", "PIL", "PIL.Image", "Crypto", "Crypto.Cipher.AES",
                 "pypinyin", "pypinyin.pinyin_dict",
                 "olefile", "xlrd",
                 "numpy", "onnxruntime", "onnxruntime.capi", "tokenizers",
                 "wechatauto", "wechatauto.db", "uiautomation", "comtypes", "comtypes.client",
                 "av", "websocket"]
for pkg in ("winrt", "winrt.windows.media.ocr", "winrt.windows.graphics.imaging",
            "winrt.windows.storage", "winrt.windows.storage.streams",
            "winrt.windows.foundation", "winrt.windows.globalization"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass
try:
    hiddenimports += collect_submodules("websocket")
except Exception:
    pass
try:
    hiddenimports += collect_submodules("xlrd")
except Exception:
    pass

a = Analysis(
    ["desktop/launcher.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "unittest",
        "pydoc",
        "doctest",
        "torch",
        "pygame",
        "matplotlib",
        "pandas",
        "scipy",
        "PyQt5",
        "PySide6",
        "IPython",
        "notebook",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ChatSeek",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=["brand/app.ico"],
    version="desktop/version_info.txt",
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="ChatSeek",
)
