# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_dynamic_libs,
)

datas = [
    ("bot.py", "."),
    ("brain_lock.py", "."),
    ("teach_agent.py", "."),
    ("learn_from_video.py", "."),
    ("knowledge_capture.py", "."),
    ("test_agent.py", "."),
    ("agent_brain.default.json", "."),
    ("templates", "templates"),
    ("assets", "assets"),
]
binaries = []
hiddenimports = [
    "argparse",
    "base64",
    "contextlib",
    "copy",
    "difflib",
    "logging",
    "queue",
    "random",
    "shutil",
    "urllib.request",
    "urllib.error",
    "http.client",
    "flatbuffers",
    "packaging",
    "packaging.version",
    "six",
]

datas += collect_data_files("rapidocr_onnxruntime")
binaries += collect_dynamic_libs("onnxruntime")

for pkg in (
    "rapidocr_onnxruntime",
    "onnxruntime",
    "cv2",
    "numpy",
    "ppadb",
    "psutil",
    "PIL",
    "yaml",
    "pyclipper",
    "shapely",
):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

icon_path = os.path.join("assets", "ik_agent.ico")

a = Analysis(
    ["app.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="IK-Agent",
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
    icon=icon_path if os.path.exists(icon_path) else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="IK-Agent",
)
