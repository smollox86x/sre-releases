# PyInstaller ONEDIR (0.7.5): SRE.exe + cartella _internal stabile.
# Niente estrazione temporanea _MEI: era la causa di
# "Failed to remove temporary directory" con WebView2.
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
    [],
    exclude_binaries=True,
    name="SRE",
    debug=False,
    strip=False,
    upx=False,
    console=False,          # niente finestra nera
    icon="SRE.ico",
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SRE",
)
