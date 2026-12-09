# -*- mode: python ; coding: utf-8 -*-
# pyinstaller HomewindDysonCheck.spec --clean -y

a = Analysis(
    ['src/homewind_dysoncheck/app.py'],
    pathex=['src'],
    datas=[('src/homewind_tokenextractor/assets', 'homewind_dysoncheck/assets')],
    hiddenimports=[
        'PySide6.QtCore', 'PySide6.QtGui', 'PySide6.QtWidgets', 'PySide6.QtSvg',
        'zeroconf', 'Crypto', 'Crypto.Cipher', 'Crypto.Cipher.AES',
    ],
    excludes=['PySide6.QtWebEngineCore', 'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.Qt3DCore'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='HomewindDysonCheck',
    console=False,
    upx=True,
    icon=['src/homewind_tokenextractor/assets/icon.ico'],
)
coll = COLLECT(exe, a.binaries, a.datas, upx=True, name='HomewindDysonCheck')
app = BUNDLE(
    coll,
    name='HomewindDysonCheck.app',
    icon='src/homewind_tokenextractor/assets/icon.icns',
    bundle_identifier='io.homewind.dysoncheck',
    info_plist={
        'NSLocalNetworkUsageDescription': 'Finds your Dyson fan on the local network to test Homewind commands.',
        'NSBonjourServices': ['_dyson_mqtt._tcp'],
    },
)
