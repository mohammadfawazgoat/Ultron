# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Ultron (--windowed --onedir --name Ultron)."""

import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VSVersionInfo,
    VarFileInfo,
    VarStruct,
)

# `collect_submodules` resolves packages through sys.path; PyInstaller does not
# always put the checkout on it, so add the spec directory explicitly.
if SPECPATH not in sys.path:
    sys.path.insert(0, SPECPATH)

from core.version import APP_VERSION, parse_semver

_ver_tuple = parse_semver(APP_VERSION) or (1, 4, 0)
_ver_quad = (*_ver_tuple, 0)
_version_str = f"{_ver_tuple[0]}.{_ver_tuple[1]}.{_ver_tuple[2]}.0"

_version_info = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=_ver_quad,
        prodvers=_ver_quad,
        mask=0x3F,
        flags=0x0,
        OS=0x40004,
        fileType=0x1,
        subtype=0x0,
        date=(0, 0),
    ),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "040904B0",
                    [
                        StringStruct("CompanyName", "Ultron Desktop AI"),
                        StringStruct("FileDescription", "Ultron Desktop AI Voice Assistant"),
                        StringStruct("FileVersion", _version_str),
                        StringStruct("InternalName", "Ultron"),
                        StringStruct("OriginalFilename", "Ultron.exe"),
                        StringStruct("ProductName", "Ultron"),
                        StringStruct("ProductVersion", APP_VERSION),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
    ],
)

block_cipher = None

datas = [
    ("ui/*.qml", "ui"),
    ("ui/shaders/*.qsb", "ui/shaders"),
    ("themes/*.json", "themes"),
    ("assets/*", "assets"),
    ("tools/*.py", "tools"),
    ("core/*.py", "core"),
    ("voice/*.py", "voice"),
    ("main.py", "."),
    ("requirements.txt", "."),
    ("GEMINI.md", "."),
    ("ultron.spec", "."),
]

for pkg in (
    "openwakeword",
    "faster_whisper",
    "ctranslate2",
    "onnxruntime",
    "kokoro_onnx",
    "espeakng_loader",
    "piper",
    "docx",
    "pypdf",
    "certifi",
):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass

hiddenimports = [
    "pythoncom",
    "win32com.client",
    "pyttsx3.drivers",
    "pyttsx3.drivers.sapi5",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickControls2",
]
hiddenimports += collect_submodules("tools")
# Tools are shipped as hot-reloadable data files, so their core/voice/document imports
# are not discovered by static analysis. Bundle every module & runtime package explicitly.
hiddenimports += collect_submodules("core")
hiddenimports += collect_submodules("voice")
hiddenimports += collect_submodules("pypdf")
hiddenimports += collect_submodules("docx")
hiddenimports += [
    "core.orchestrator",
    "core.autonomy",
    "core.task_runs",
    "core.coding_providers",
    "core.capabilities",
    "core.codebase",
    "core.architecture",
    "core.research",
    "core.execution_ledger",
    "core.engineering",
    "core.dev_changelog",
    "core.improvement",
    "core.selfdev",
    "core.updater",
    "core.version",
    "cryptography",
    "cryptography.hazmat.primitives.asymmetric.ed25519",
]

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "torch",
        "torchvision",
        "torchaudio",
        "tensorflow",
        "matplotlib",
        "tkinter",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.Qt3DInput",
        "PySide6.Qt3DExtras",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Ultron",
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
    icon="assets/ultron.ico",
    version=_version_info,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="Ultron",
)
