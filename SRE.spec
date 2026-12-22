# PyInstaller: un solo SRE.exe, finestra propria, icona S.R.E.
# Build SOLO su Windows (Vapex o GitHub Actions windows-latest).
a = Analysis(
    ["sara_agente.py"],
    pathex=[],
    binaries=[],
    datas=[("interfaccia.html", "."), ("sfondo-sre.jpg", "."), ("SRE.ico", ".")],
    hiddenimports=["webview", "clr"],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="SRE",
    debug=False,
    strip=False,
    upx=False,
    console=False,          # niente finestra nera
    icon="SRE.ico",
)
