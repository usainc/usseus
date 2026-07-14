# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['native_backend.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('static', 'static'),
        ('scripts', 'scripts'),
        ('mcp_servers', 'mcp_servers'),
        ('services/hwfit/data', 'services/hwfit/data'),
        ('config', 'config'),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Keep the sidecar deterministic in broad local Python environments.
    # These optional/dev/GUI/ML packages are not required for core native startup.
    excludes=[
        'IPython',
        'PyInstaller',
        'PyQt5',
        'PyQt6',
        'PySide2',
        'PySide6',
        'black',
        'boto3',
        'botocore',
        'dask',
        'diffusers',
        'matplotlib',
        'nbformat',
        'openpyxl',
        'pandas',
        'pyarrow',
        'pytest',
        'qtpy',
        'scipy',
        'sphinx',
        'tables',
        'tensorflow',
        'torch',
        'torchaudio',
        'torchvision',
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
    name='UsSeusBackend',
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
    icon=['static\\favicon.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='UsSeusBackend',
)
