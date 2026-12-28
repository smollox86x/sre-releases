# PyInstaller ONEDIR (0.9.17): SRE.exe + cartella _internal stabile.
# Niente estrazione temporanea _MEI: era la causa di
# "Failed to remove temporary directory" con WebView2.
# Build SOLO su Windows (Vapex o GitHub Actions windows-latest).
import os
from PyInstaller.utils.hooks import collect_all
_vosk_datas, _vosk_binaries, _vosk_hidden = collect_all("vosk")
_datas = [("interfaccia.html", "."), ("skill_index.json", "."), ("graphify_index.json", "."), ("SRE.ico", ".")] + _vosk_datas
# Modello Vosk italiano piccolo scaricato dal workflow in modello-voce-it/.
if os.path.isdir("modello-voce-it"):
    _datas.append(("modello-voce-it", "modello-voce-it"))
a = Analysis(
    ["sara_agente.py"],
    pathex=[],
    binaries=_vosk_binaries,
    datas=_datas,
    hiddenimports=["webview", "clr", "squadra_locale"] + _vosk_hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=["mini_sara", "mini_sara_fotogrammi", "dialogo_aiutante"],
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
