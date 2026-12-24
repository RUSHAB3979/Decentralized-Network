# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller configuration for the live-session stream process.

A folder, not a single file, and separate from GPUProvider.exe. That app unpacks
itself at every start, and GStreamer is more than ten times its size. Owners who
host no live sessions do not need this folder at all.
"""

import ast
import sys
from importlib.util import find_spec
from pathlib import Path


PROJECT_ROOT = Path(SPEC).resolve().parent.parent
PACKAGES = ["gstreamer_ext_runtime", "gstreamer_libs", "gstreamer_plugins", "gstreamer_plugins_libs", "gstreamer_python"]

folders = {}
for package in PACKAGES:
    found = find_spec(package)
    if found is None:
        raise SystemExit(f"{package} is missing. Run: pip install -r agent/requirements-sessions.txt")
    folders[package] = Path(found.submodule_search_locations[0])

# GStreamer's Python bindings are found on disk at runtime, so the analysis does
# not see them, or the parts of the standard library that only they use.
used = set()
for source in (folders["gstreamer_python"] / "Lib" / "site-packages" / "gi").rglob("*.py"):
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            used |= {name.name for name in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            used.add(node.module)
standard = sorted(name for name in used if name.split(".")[0] in sys.stdlib_module_names)

a = Analysis(
    [str(PROJECT_ROOT / "agent" / "sessions" / "stream.py")],
    pathex=[str(PROJECT_ROOT)],
    hiddenimports=[*PACKAGES, *standard],
    excludes=["gi"],
)

exe = EXE(
    PYZ(a.pure),
    a.scripts,
    [],
    exclude_binaries=True,
    name="GPUStream",
    upx=False,  # see GPUProvider.spec
    # It talks to the agent over stdin and stdout, which a windowed program may
    # not have. The agent starts it without a visible window.
    console=True,
)

# Copied as they are. Passed through the analysis, their DLLs would be collected
# a second time, away from the folders GStreamer looks in.
COLLECT(
    exe,
    a.binaries,
    a.datas,
    *(Tree(str(folder), prefix=package, excludes=["__pycache__", "*.pyc"]) for package, folder in folders.items()),
    upx=False,
    name="GPUStream",
)
