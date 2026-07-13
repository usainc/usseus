# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller one-file sidecar for the native macOS beta."""


a = Analysis(
    ["native_backend.py"],
    pathex=[],
    binaries=[],
    datas=[
        ("static", "static"),
        ("scripts", "scripts"),
        ("services/hwfit/data", "services/hwfit/data"),
        ("config", "config"),
        ("LICENSE", "."),
        ("ACKNOWLEDGMENTS.md", "."),
    ],
    hiddenimports=[
        "services.youtube.youtube_handler",
        "uvicorn.lifespan.on",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets.auto",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Keep the native beta deterministic without removing core backend features.
    # The rationale for every exclusion group is recorded in docs/native-app.md.
    excludes=[
        "IPython",
        "PyInstaller",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "_tkinter",
        "black",
        "boto3",
        "botocore",
        "dask",
        "diffusers",
        "matplotlib",
        "nbformat",
        "openpyxl",
        "pandas",
        "pyarrow",
        "pytest",
        "qtpy",
        "scipy",
        "sphinx",
        "tables",
        "tensorflow",
        "tkinter",
        "torch",
        "torchaudio",
        "torchvision",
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
    name="UsSeusBackend",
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
    contents_directory="UsSeusBackend._internal",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="UsSeusBackend",
)
