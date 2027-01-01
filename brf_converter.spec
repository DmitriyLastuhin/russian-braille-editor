# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

pymorphy_datas = collect_data_files("pymorphy3_dicts_ru") + collect_data_files("pymorphy3")
pymorphy_hidden = collect_submodules("pymorphy3")


a = Analysis(
    ['launcher_gui.py'],
    pathex=['src'],
    binaries=[],
    datas=[('tools/liblouis', 'tools/liblouis'), ('tools/llama', 'tools/llama'), ('README.md', '.'), ('THIRD_PARTY_NOTICES.md', '.'), ('LICENSE', '.'), ('samples', 'samples'), ('assets', 'assets')] + pymorphy_datas,
    hiddenimports=pymorphy_hidden,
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
    name='Russian Braille Editor',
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
    icon=['assets/app.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Russian Braille Editor',
)
