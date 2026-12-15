# -*- mode: python ; coding: utf-8 -*-
import os
import sys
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
    ("game_state.py", "."),
    ("data_store.py", "."),
    ("planner.py", "."),
    ("memory.py", "."),
    ("reliability.py", "."),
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
    "zoneinfo",
    "http.client",
    "flatbuffers",
    "packaging",
    "packaging.version",
    "six",
    "sqlite3",
    "_sqlite3",
]

datas += collect_data_files("rapidocr_onnxruntime")
binaries += collect_dynamic_libs("onnxruntime")
for _dll_dir in (os.path.dirname(sys.executable), os.path.join(os.path.dirname(sys.executable), "DLLs")):
    for _dll_name in ("sqlite3.dll", "_sqlite3.pyd"):
        _cand = os.path.join(_dll_dir, _dll_name)
        if os.path.exists(_cand):
            binaries.append((_cand, "."))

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
