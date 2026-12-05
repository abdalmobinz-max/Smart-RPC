# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for SmartRPC Windows Desktop Application."""

from PyInstaller.utils.hooks import collect_submodules

hiddenimports = [
    "win32timezone",
    "win32com.client",
    "pythoncom",
    "pywintypes",
    "winsdk",
    "winsdk.windows.media.control",
    "winsdk.windows.foundation",
    "uiautomation",
]
hiddenimports += collect_submodules("winsdk")

excludes = [
    "torch",
    "torchvision",
    "torchaudio",
    "scipy",
    "numpy",
    "pandas",
    "matplotlib",
    "astropy",
    "astroquery",
    "lightkurve",
    "bokeh",
    "sklearn",
    "scikit-learn",
    "sympy",
    "pyarrow",
    "networkx",
    "Jinja2",
    "tkinter",
    "unittest",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DExtras",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQml",
    "PySide6.QtMultimedia",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
]

a = Analysis(
    ["source_code.py"],
    pathex=["."],
    binaries=[],
    datas=[
        ("smartrpc/assets/smartrpc.ico", "smartrpc/assets"),
        ("smartrpc/assets/smartrpc.png", "smartrpc/assets"),
    ],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SmartRPC",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="smartrpc/assets/smartrpc.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SmartRPC",
)
