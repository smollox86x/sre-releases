#!/usr/bin/env python3
"""S.R.E. - Sara Radiance Entity, agente locale personale, versione 0.7.7.

Interfaccia HTML/CSS/JS locale sull'immagine calda approvata da Marco,
servita solo su 127.0.0.1 da Python standard library. I valori veri e
i controlli reali sono sovrapposti all'immagine e coprono i valori di
esempio dell'anteprima. Protezioni:
- azioni limitate e approvate: lettura, apertura programmi consentiti, screenshot con doppia approvazione;
- interfaccia solo loopback con token; rete in uscita solo HTTPS verso cimice-cloud per compiti Sara approvati localmente;
- nessun comando shell;
- nessuna cancellazione o modifica dei file dell'utente;
- ogni compito richiede approvazione esplicita;
- pulsante STOP che blocca le azioni;
- voce push-to-talk offline Vosk italiano: microfono solo dopo clic, una frase, nessun audio salvato.
"""

from __future__ import annotations

import base64
import hashlib
import io
import socket
import zipfile
import struct
import zlib
import json
import re
import time
import urllib.error
import urllib.request
import os
import platform
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Iterable, Optional
from urllib.parse import parse_qs, urlparse


VERSIONE = "0.7.7"
NOME_APP = "S.R.E. — Sara Radiance Entity"
FRASE_APP = "Una luce che collega, non comanda."
MAX_ELEMENTI_CARTELLA = 500
HOST_LOCALE = "127.0.0.1"
URL_CLOUD = "https://cimice-cloud.macanitho.workers.dev"  # solo postino compiti Sara
# Aggiornamenti: GitHub Releases, repo pubblico senza segreti, niente Actions.
URL_MANIFEST_GITHUB = "https://github.com/smollox86x/sre-releases/releases/latest/download/manifest.json"
PREFISSO_PACCHETTO_GITHUB = "https://github.com/smollox86x/sre-releases/releases/download/"
TIPI_COMPITO_SARA = {"stato_pc", "elenco_cartella", "apri_programma", "screenshot"}
INTERVALLO_POLL_SECONDI = 15
INTERVALLO_POLL_MAX_SECONDI = 300  # backoff su errore/429 Cloudflare
RINNOVO_PROGRAMMI_SECONDI = 12 * 3600  # ripubblica programmi al massimo ogni 12 ore
FINESTRA_APP = None  # finestra pywebview attiva, per riportarla in primo piano
RIAVVIO_RICHIESTO = threading.Event()  # uscita pulita, niente os._exit (errore cartella temporanea PyInstaller)


def formatta_byte(valore: Optional[int]) -> str:
    if valore is None:
        return "—"
    numero = float(max(0, valore))
    unita = ("B", "KB", "MB", "GB", "TB")
    indice = 0
    while numero >= 1024 and indice < len(unita) - 1:
        numero /= 1024
        indice += 1
    if indice == 0:
        return f"{int(numero)} {unita[indice]}"
    return f"{numero:.1f}".replace(".", ",") + f" {unita[indice]}"


@dataclass(frozen=True)
class ElementoCartella:
    nome: str
    tipo: str
    dimensione: Optional[int]
    modificato: str

    def come_dizionario(self) -> dict:
        return {
            "nome": self.nome,
            "tipo": self.tipo,
            "dimensione": formatta_byte(self.dimensione),
            "modificato": self.modificato,
        }


@dataclass
class Compito:
    titolo: str
    descrizione: str
    azione: Callable[[], str]
    stato: str = "in attesa"
    origine: str = "locale"
    id_remoto: Optional[str] = None
    scade_il: Optional[datetime] = None
    risultato_dati: Optional[Callable[[], dict]] = None


@dataclass
class ControlloSicurezza:
    fermato: bool = False
    compito_in_attesa: Optional[Compito] = None
    registro: list[str] = field(default_factory=list)

    def aggiungi_registro(self, messaggio: str) -> str:
        riga = f"{datetime.now():%Y-%m-%d %H:%M:%S} — {messaggio}"
        self.registro.append(riga)
        return riga

    def proponi(self, compito: Compito) -> None:
        if self.fermato:
            raise RuntimeError("Agente fermato con STOP: compito non accettato.")
        if self.compito_in_attesa is not None:
            raise RuntimeError("C'è già un compito in attesa di approvazione.")
        self.compito_in_attesa = compito
        self.aggiungi_registro(f"Compito proposto: {compito.titolo}")

    def approva(self) -> str:
        if self.fermato:
            raise RuntimeError("Agente fermato con STOP: approvazione bloccata.")
        if self.compito_in_attesa is None:
            raise RuntimeError("Nessun compito in attesa.")
        compito = self.compito_in_attesa
        self.compito_in_attesa = None
        compito.stato = "approvato"
        self.aggiungi_registro(f"Compito approvato: {compito.titolo}")
        risultato = compito.azione()
        compito.stato = "completato"
        self.aggiungi_registro(f"Compito completato: {compito.titolo}")
        return risultato

    def rifiuta(self) -> str:
        if self.compito_in_attesa is None:
            raise RuntimeError("Nessun compito in attesa.")
        titolo = self.compito_in_attesa.titolo
        self.compito_in_attesa.stato = "rifiutato"
        self.compito_in_attesa = None
        self.aggiungi_registro(f"Compito rifiutato: {titolo}")
        return titolo

    def stop(self) -> None:
        self.fermato = True
        if self.compito_in_attesa is not None:
            self.compito_in_attesa.stato = "annullato da STOP"
            self.compito_in_attesa = None
        self.aggiungi_registro("STOP premuto: tutte le azioni sono bloccate.")

    def riattiva(self) -> None:
        self.fermato = False
        self.aggiungi_registro("Agente riattivato manualmente dall'utente.")


def _memoria_windows() -> tuple[Optional[int], Optional[int]]:
    if sys.platform != "win32":
        return None, None
    try:
        import ctypes

        class Memoria(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stato = Memoria()
        stato.dwLength = ctypes.sizeof(Memoria)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stato)):
            return int(stato.ullTotalPhys), int(stato.ullAvailPhys)
    except Exception:
        pass
    return None, None


def stato_sistema() -> dict[str, str]:
    disco = shutil.disk_usage(Path.home().anchor or Path.home())
    memoria_totale, memoria_disponibile = _memoria_windows()
    return {
        "Sistema": f"{platform.system()} {platform.release()}".strip(),
        "Computer": platform.node() or "—",
        "Processore": platform.processor() or platform.machine() or "—",
        "Nuclei logici": str(os.cpu_count() or "—"),
        "Memoria totale": formatta_byte(memoria_totale),
        "Memoria disponibile": formatta_byte(memoria_disponibile),
        "Disco libero": formatta_byte(disco.free),
        "Disco totale": formatta_byte(disco.total),
        "Python": platform.python_version(),
    }


def elenca_cartella(cartella: Path, massimo: int = MAX_ELEMENTI_CARTELLA) -> list[ElementoCartella]:
    """Elenca solo il primo livello; non apre file e non segue collegamenti."""
    cartella = cartella.expanduser()
    if not cartella.exists():
        raise FileNotFoundError("La cartella scelta non esiste più.")
    if not cartella.is_dir():
        raise NotADirectoryError("Il percorso scelto non è una cartella.")
    elementi: list[ElementoCartella] = []
    with os.scandir(cartella) as voci:
        for voce in voci:
            if len(elementi) >= massimo:
                break
            try:
                info = voce.stat(follow_symlinks=False)
                if voce.is_symlink():
                    tipo, dimensione = "Collegamento", None
                elif voce.is_dir(follow_symlinks=False):
                    tipo, dimensione = "Cartella", None
                elif voce.is_file(follow_symlinks=False):
                    tipo, dimensione = "File", info.st_size
                else:
                    tipo, dimensione = "Altro", None
                modificato = datetime.fromtimestamp(info.st_mtime).strftime("%d/%m/%Y %H:%M")
            except OSError:
                tipo, dimensione, modificato = "Non leggibile", None, "—"
            elementi.append(ElementoCartella(voce.name, tipo, dimensione, modificato))
    return sorted(elementi, key=lambda e: (e.tipo != "Cartella", e.nome.casefold()))


def percorso_registro() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "SaraAgenteLocale" / "registro.log"
    return Path.home() / ".local" / "share" / "sara-agente-locale" / "registro.log"


def scrivi_registro(righe: Iterable[str], percorso: Optional[Path] = None) -> Path:
    destinazione = percorso or percorso_registro()
    destinazione.parent.mkdir(parents=True, exist_ok=True)
    with destinazione.open("a", encoding="utf-8") as file:
        for riga in righe:
            file.write(riga + "\n")
    return destinazione



def percorso_collegamento() -> Path:
    return percorso_registro().parent / "collegamento.json"


def _sha256(testo: str) -> str:
    return hashlib.sha256(testo.encode("utf-8")).hexdigest()


def richiesta_cloud(percorso: str, metodo: str = "GET", dati: Optional[dict] = None,
                    device_id: str = "", segreto: str = "") -> dict:
    """Unica rete in uscita: HTTPS verso il Worker fisso cimice-cloud."""
    if not percorso.startswith("/sre/"):
        raise ValueError("Percorso cloud non consentito.")
    corpo = json.dumps(dati or {}).encode("utf-8") if metodo == "POST" else None
    richiesta = urllib.request.Request(URL_CLOUD + percorso, data=corpo, method=metodo)
    richiesta.add_header("Content-Type", "application/json")
    richiesta.add_header("User-Agent", f"SRE/{VERSIONE}")
    if device_id:
        richiesta.add_header("X-SRE-Device", device_id)
    if segreto:
        richiesta.add_header("Authorization", f"Bearer {segreto}")
    with urllib.request.urlopen(richiesta, timeout=30) as risposta:
        grezzo = risposta.read(262144)
    return json.loads(grezzo.decode("utf-8") or "{}")



# --- Programmi consentiti e screenshot (v0.6) ---
def _id_programma(nome: str, percorso: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", nome.lower()).strip("-")[:40] or "programma"
    return f"{base}-{_sha256(percorso.lower())[:8]}"

def valida_programma(percorso_testo: str) -> dict:
    percorso = Path(percorso_testo).expanduser()
    if percorso.suffix.lower() not in {".exe", ".lnk"}:
        raise ValueError("Scegli un programma Windows .exe oppure un collegamento .lnk.")
    if not percorso.is_file():
        raise ValueError("Il programma scelto non esiste più.")
    nome = percorso.stem.strip() or "Programma"
    return {"id": _id_programma(nome, str(percorso)), "nome": nome, "percorso": str(percorso)}

def apri_programma_consentito(programma: dict) -> str:
    """Apre solo un .exe/.lnk già scelto da Marco, senza argomenti né shell libera."""
    if sys.platform != "win32":
        raise RuntimeError("Apertura programmi disponibile solo su Windows.")
    valido = valida_programma(str(programma.get("percorso", "")))
    os.startfile(valido["percorso"])  # Windows ShellExecute, nessun argomento
    return f"Programma aperto: {valido['nome']}."

def _png_rgb(larghezza: int, altezza: int, righe_rgb: list[bytes]) -> bytes:
    def blocco(tipo: bytes, dati: bytes) -> bytes:
        return struct.pack(">I", len(dati)) + tipo + dati + struct.pack(">I", zlib.crc32(tipo+dati) & 0xffffffff)
    grezzo = b"".join(b"\x00" + riga for riga in righe_rgb)
    return (b"\x89PNG\r\n\x1a\n" + blocco(b"IHDR", struct.pack(">IIBBBBB", larghezza, altezza, 8, 2, 0, 0, 0))
            + blocco(b"IDAT", zlib.compress(grezzo, 6)) + blocco(b"IEND", b""))

def cattura_screenshot_png(max_larghezza: int = 1280) -> tuple[bytes, int, int]:
    """Screenshot schermo virtuale Windows via GDI/ctypes, PNG in memoria."""
    if sys.platform != "win32":
        raise RuntimeError("Screenshot disponibile solo sul Vapex Windows.")
    import ctypes
    from ctypes import wintypes
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    try: user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception: pass
    x, y = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    larghezza, altezza = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
    if larghezza <= 0 or altezza <= 0: raise RuntimeError("Schermo non leggibile.")
    schermo = user32.GetDC(None); memoria = gdi32.CreateCompatibleDC(schermo)
    bitmap = gdi32.CreateCompatibleBitmap(schermo, larghezza, altezza)
    vecchio = gdi32.SelectObject(memoria, bitmap)
    try:
        if not gdi32.BitBlt(memoria, 0, 0, larghezza, altezza, schermo, x, y, 0x00CC0020):
            raise RuntimeError("Cattura schermo non riuscita.")
        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_=[("biSize",wintypes.DWORD),("biWidth",wintypes.LONG),("biHeight",wintypes.LONG),
                      ("biPlanes",wintypes.WORD),("biBitCount",wintypes.WORD),("biCompression",wintypes.DWORD),
                      ("biSizeImage",wintypes.DWORD),("biXPelsPerMeter",wintypes.LONG),("biYPelsPerMeter",wintypes.LONG),
                      ("biClrUsed",wintypes.DWORD),("biClrImportant",wintypes.DWORD)]
        info=BITMAPINFOHEADER(); info.biSize=ctypes.sizeof(info); info.biWidth=larghezza
        info.biHeight=-altezza; info.biPlanes=1; info.biBitCount=32; info.biCompression=0
        buffer=ctypes.create_string_buffer(larghezza*altezza*4)
        if not gdi32.GetDIBits(memoria, bitmap, 0, altezza, buffer, ctypes.byref(info), 0):
            raise RuntimeError("Lettura screenshot non riuscita.")
        grezzo=buffer.raw
    finally:
        gdi32.SelectObject(memoria, vecchio); gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memoria); user32.ReleaseDC(None, schermo)
    scala=min(1.0, max_larghezza/larghezza); nw=max(1,int(larghezza*scala)); nh=max(1,int(altezza*scala))
    righe=[]
    for yy in range(nh):
        sy=min(altezza-1,int(yy/scala)); riga=bytearray()
        base=sy*larghezza*4
        for xx in range(nw):
            sx=min(larghezza-1,int(xx/scala)); i=base+sx*4
            riga += bytes((grezzo[i+2], grezzo[i+1], grezzo[i]))
        righe.append(bytes(riga))
    return _png_rgb(nw, nh, righe), nw, nh



# --- Aggiornamenti approvati (v0.6) ---
def _versione_tuple(v: str) -> tuple:
    parti=[]
    for pezzo in re.split(r"[^0-9]+", str(v)):
        if pezzo: parti.append(int(pezzo))
    return tuple(parti or [0])

def cartella_risorse() -> Path:
    """Cartella interfaccia/sfondo: dentro l'.exe (PyInstaller) o accanto al .py."""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) if base else Path(__file__).resolve().parent

# Riserva interfaccia incorporata nel codice (0.7.5): se l'estrazione
# temporanea PyInstaller (_MEI...) perde interfaccia.html, l'app parte
# comunque invece di mostrare "Unhandled exception in script".
_INTERFACCIA_RISERVA_B64 = (
    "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"
)

def _leggi_risorsa(nome: str) -> bytes:
    """Legge interfaccia/sfondo con tentativi; mai eccezione all'avvio."""
    percorso = cartella_risorse() / nome
    for tentativo in range(6):
        try:
            dati = percorso.read_bytes()
            if dati:
                return dati
        except OSError:
            pass
        if tentativo < 5:
            time.sleep(0.4)
    if nome == "interfaccia.html":
        return zlib.decompress(base64.b64decode(_INTERFACCIA_RISERVA_B64))
    return b""  # sfondo assente: interfaccia su fondo scuro, app funzionante


def in_exe() -> bool:
    return bool(getattr(sys, "frozen", False))

def cartella_installazione() -> Path:
    return Path(__file__).resolve().parent.parent.parent if Path(__file__).resolve().parent.parent.name == "versions" else Path(__file__).resolve().parent

def installata() -> bool:
    if in_exe():
        return True
    base=cartella_installazione()
    return (base / "current.txt").exists() and (base / "versions").is_dir()

def controlla_manifest(manifest: dict) -> dict:
    versione=str(manifest.get("versione", "")); sha=str(manifest.get("sha256", ""))
    if not re.fullmatch(r"[0-9]+(\.[0-9]+){1,3}", versione): raise ValueError("Manifest aggiornamento non valido.")
    if not re.fullmatch(r"[a-f0-9]{64}", sha): raise ValueError("Hash aggiornamento non valido.")
    url=str(manifest.get("pacchetto_url", ""))
    if url and not url.startswith(PREFISSO_PACCHETTO_GITHUB):
        raise ValueError("URL pacchetto aggiornamento non consentito.")
    return {"versione":versione,"sha256":sha,"note":str(manifest.get("note", ""))[:500],
            "pacchetto_url":url,
            "disponibile":_versione_tuple(versione) > _versione_tuple(VERSIONE)}

def scarica_manifest_github() -> dict:
    richiesta=urllib.request.Request(URL_MANIFEST_GITHUB)
    richiesta.add_header("User-Agent", f"SRE/{VERSIONE}")
    richiesta.add_header("Accept", "application/json")
    with urllib.request.urlopen(richiesta, timeout=30) as risposta:
        dati=risposta.read(65537)
    if len(dati)>65536: raise ValueError("Manifest troppo grande.")
    manifest=json.loads(dati.decode("utf-8"))
    if not isinstance(manifest, dict): raise ValueError("Manifest non valido.")
    return manifest

def installa_pacchetto_aggiornamento(pacchetto: bytes, manifest: dict, base: Optional[Path]=None) -> Path:
    info=controlla_manifest(manifest)
    if not info["disponibile"]: raise ValueError("Nessun aggiornamento più recente.")
    if hashlib.sha256(pacchetto).hexdigest() != info["sha256"]:
        raise ValueError("Hash SHA-256 non corrisponde: aggiornamento rifiutato.")
    base=base or cartella_installazione()
    if not (base / "versions").is_dir(): raise RuntimeError("Prima installa S.R.E. con Installa-SRE.vbs.")
    destinazione=base / "versions" / info["versione"]
    temporanea=base / "versions" / (info["versione"] + ".tmp")
    consentiti={"sara_agente.py","interfaccia.html","sfondo-sre.jpg","SRE.ico","README.md","Avvia-SRE.vbs","Crea-icona-SRE.vbs","Installa-SRE.vbs","Avvia-SRE.bat"}
    with zipfile.ZipFile(io.BytesIO(pacchetto)) as archivio:
        nomi=[n for n in archivio.namelist() if not n.endswith("/")]
        # Accetta file alla radice o in una singola cartella contenitore.
        prefisso=""
        if nomi and all("/" in n for n in nomi):
            primo=nomi[0].split("/")[0]+"/"
            if all(n.startswith(primo) for n in nomi): prefisso=primo
        puliti=[n[len(prefisso):] for n in nomi]
        if not {"sara_agente.py","interfaccia.html","sfondo-sre.jpg"}.issubset(set(puliti)):
            raise ValueError("Pacchetto aggiornamento incompleto.")
        if any("/" in n or "\\" in n or n not in consentiti for n in puliti):
            raise ValueError("Pacchetto aggiornamento contiene file non consentiti.")
        if temporanea.exists():
            raise RuntimeError("Cartella temporanea aggiornamento già presente.")
        temporanea.mkdir(parents=True)
        for nome, pulito in zip(nomi, puliti):
            (temporanea / pulito).write_bytes(archivio.read(nome))
    if destinazione.exists(): raise RuntimeError("Versione già presente: aggiornamento non sovrascritto.")
    temporanea.replace(destinazione)
    precedente=(base / "current.txt").read_text(encoding="utf-8").strip() if (base / "current.txt").exists() else VERSIONE
    (base / "previous.txt").write_text(precedente, encoding="utf-8")
    (base / "pending.txt").write_text(info["versione"], encoding="utf-8")
    (base / "current.txt").write_text(info["versione"], encoding="utf-8")
    return destinazione


def _ambiente_senza_pyinstaller() -> dict:
    """Ambiente pulito per processi figli: niente variabili _MEI ereditate."""
    ambiente = dict(os.environ)
    for chiave in list(ambiente):
        if chiave.startswith(("_PYI", "_MEIPASS")):
            ambiente.pop(chiave, None)
    return ambiente


def _registra_errore_voce(messaggio: str, dettaglio: str = "") -> None:
    pulito = " ".join(str(dettaglio or "").split())[:300]
    pulito = pulito.replace(str(Path.home()), "~")
    try:
        scrivi_registro([f"Voce: {messaggio}" + (f" Dettaglio tecnico: {pulito}" if pulito else "")])
    except OSError:
        pass


COMANDI_VOCE = ["controlla il pc", "stato pc", "scegli cartella", "approva",
                "rifiuta", "stop", "fermati", "riattiva", "riprendi",
                "screenshot", "fai uno screenshot", "apri programma", "aiuto"]

def _cartella_modello_voce() -> Optional[Path]:
    """Modello Vosk italiano incluso nell'installer (o in sviluppo)."""
    candidati = []
    env = os.environ.get("SRE_MODELLO_VOCE")
    if env: candidati.append(Path(env))
    candidati += [cartella_risorse() / "modello-voce-it",
                  Path(__file__).resolve().parent / "modello-voce-it",
                  Path(sys.executable).resolve().parent / "_internal" / "modello-voce-it"]
    for c in candidati:
        if (c / "am" / "final.mdl").exists() or (c / "conf" / "model.conf").exists():
            return c
    return None

def _livello_rms(dati: bytes) -> float:
    if len(dati) < 2: return 0.0
    campioni = struct.unpack("<%dh" % (len(dati)//2), dati[:len(dati)//2*2])
    return (sum(x*x for x in campioni) / len(campioni)) ** 0.5

def ascolta_voce_vosk(timeout_secondi: int = 15) -> str:
    """Vosk italiano offline + cattura winmm: niente System.Speech legacy.

    Causa probabile 0.7.6: nessun bip udibile ([Console]::Beep in processo
    CREATE_NO_WINDOW puo' fallire in silenzio) e Recognize() che tornava
    subito. Qui bip winsound nel processo app, ascolto reale fino a
    silenzio dopo la frase, livello/durata nel Registro, audio mai salvato.
    Solleva ImportError/FileNotFoundError se motore/modello mancano:
    il chiamante ripiega su System.Speech.
    """
    if platform.system() != "Windows":
        raise ImportError("Vosk disponibile solo nella build Windows")
    modello = _cartella_modello_voce()
    if modello is None:
        raise FileNotFoundError("modello-voce-it assente")
    from vosk import KaldiRecognizer, Model, SetLogLevel  # type: ignore
    SetLogLevel(-1)
    import ctypes
    from ctypes import wintypes
    recognizer = KaldiRecognizer(Model(str(modello)), 16000,
                                  json.dumps(COMANDI_VOCE + ["[unk]"]))
    recognizer.SetWords(False)

    class WAVEFORMATEX(ctypes.Structure):
        _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD),
                    ("nSamplesPerSec", wintypes.DWORD), ("nAvgBytesPerSec", wintypes.DWORD),
                    ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD),
                    ("cbSize", wintypes.WORD)]
    class WAVEHDR(ctypes.Structure):
        _fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", wintypes.DWORD),
                    ("dwBytesRecorded", wintypes.DWORD), ("dwUser", ctypes.c_size_t),
                    ("dwFlags", wintypes.DWORD), ("dwLoops", wintypes.DWORD),
                    ("lpNext", ctypes.c_void_p), ("reserved", ctypes.c_size_t)]
    winmm = ctypes.WinDLL("winmm")
    formato = WAVEFORMATEX(1, 1, 16000, 32000, 2, 16, 0)
    handle = wintypes.HANDLE()
    # WAVE_MAPPER (-1): microfono predefinito Windows.
    esito = winmm.waveInOpen(ctypes.byref(handle), ctypes.c_uint(-1).value,
                             ctypes.byref(formato), None, None, 0)
    if esito != 0:
        raise RuntimeError(f"Microfono non disponibile (winmm {esito}). Controlla le cuffie JBL, oppure scrivi il comando.")
    buffers = []
    inizio = time.monotonic(); parlato = False; ultimo_suono = inizio
    livello_max = 0.0; testo = ""
    try:
        for _ in range(8):
            dati = ctypes.create_string_buffer(8000)  # 0,25 s a 16 kHz/16 bit
            hdr = WAVEHDR(ctypes.cast(dati, ctypes.c_void_p).value, 8000, 0, 0, 0, 0, None, 0)
            winmm.waveInPrepareHeader(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            winmm.waveInAddBuffer(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            buffers.append((dati, hdr))
        try:
            import winsound; winsound.Beep(880, 180)
        except Exception:
            pass
        winmm.waveInStart(handle)
        while time.monotonic() - inizio < timeout_secondi:
            fatto = False
            for dati, hdr in buffers:
                if hdr.dwFlags & 0x1:  # WHDR_DONE
                    fatto = True
                    pezzo = dati.raw[:hdr.dwBytesRecorded]
                    livello = _livello_rms(pezzo); livello_max = max(livello_max, livello)
                    if livello > 350:
                        parlato = True; ultimo_suono = time.monotonic()
                    if pezzo and recognizer.AcceptWaveform(pezzo):
                        candidato = json.loads(recognizer.Result()).get("text", "").strip()
                        if candidato and candidato != "[unk]":
                            testo = candidato; break
                    hdr.dwFlags &= ~0x1; hdr.dwBytesRecorded = 0
                    winmm.waveInAddBuffer(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            if testo: break
            if parlato and time.monotonic() - ultimo_suono > 1.4: break
            if not parlato and time.monotonic() - inizio > 9: break
            if not fatto: time.sleep(0.03)
        if not testo:
            candidato = json.loads(recognizer.FinalResult()).get("text", "").strip()
            if candidato and candidato != "[unk]": testo = candidato
    finally:
        try: winmm.waveInStop(handle); winmm.waveInReset(handle)
        except Exception: pass
        for dati, hdr in buffers:
            try: winmm.waveInUnprepareHeader(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            except Exception: pass
        winmm.waveInClose(handle)
    durata = time.monotonic() - inizio
    scrivi_registro([f"Voce Vosk: durata {durata:.1f}s, livello max {livello_max:.0f}, "
                     f"{'comando riconosciuto' if testo else 'nessuna frase'}."])
    if not testo:
        raise RuntimeError("Non ho sentito un comando. Tocca «Parla ora», aspetta il bip e dì per esempio «controlla il PC» vicino al microfono JBL.")
    return testo


def ascolta_voce_windows(timeout_secondi: int = 15) -> str:
    """Una frase col riconoscimento vocale nativo Windows (it-IT), push-to-talk.

    PowerShell gira isolato (STA, gruppo processi nuovo, ambiente senza
    variabili PyInstaller): un suo errore non deve mai chiudere S.R.E.
    Script fisso, nessun input utente, nessun audio salvato.
    """
    if platform.system() != "Windows":
        raise RuntimeError("Voce nativa disponibile solo su Windows: scrivi il comando.")
    script = (
        "$ErrorActionPreference = 'Stop'; "
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$r = $null; "
        "try { "
        "Add-Type -AssemblyName System.Speech; "
        "$info = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | "
        "Where-Object { $_.Culture.Name -eq 'it-IT' } | Select-Object -First 1; "
        "if ($null -eq $info) { [Console]::Error.Write('Riconoscitore italiano non installato'); exit 3 }; "
        "$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine($info); "
        "$scelte = New-Object System.Speech.Recognition.Choices; "
        "$scelte.Add(@('controlla il PC','stato PC','scegli cartella','approva','rifiuta','stop','riattiva','screenshot','apri programma')); "
        "$r.LoadGrammar((New-Object System.Speech.Recognition.Grammar((New-Object System.Speech.Recognition.GrammarBuilder($scelte))))); "
        "$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
        "try { $r.SetInputToDefaultAudioDevice() } "
        "catch { [Console]::Error.Write($_.Exception.Message); exit 4 }; "
        # BabbleTimeout=0: nessun controllo rumore di fondo (default Microsoft).
        # Il vecchio 5s chiudeva presto se la frase non agganciava subito.
        "$r.InitialSilenceTimeout = [TimeSpan]::FromSeconds(10); "
        "$r.BabbleTimeout = [TimeSpan]::Zero; "
        "$r.EndSilenceTimeout = [TimeSpan]::FromSeconds(1.5); "
        "$r.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromSeconds(2.5); "
        # Bip di pronto: PowerShell/System.Speech impiegano qualche istante
        # a partire; Marco deve parlare dopo il bip, non subito al clic.
        "try { [Console]::Beep(880, 180) } catch {}; "
        f"$scadenza = [DateTime]::UtcNow.AddSeconds({int(timeout_secondi)}); "
        "$tentativi = 0; $x = $null; "
        # Se Recognize torna null subito (silenzio iniziale / nessuna
        # corrispondenza), riapri l'ascolto finche' resta tempo: niente
        # chiusura veloce dopo un solo tentativo.
        "while ([DateTime]::UtcNow -lt $scadenza -and $tentativi -lt 4) { "
        "$tentativi++; $x = $r.Recognize(); "
        "if ($null -ne $x -and $x.Text) { break }; "
        "Start-Sleep -Milliseconds 250 }; "
        "if ($null -eq $x -or -not $x.Text) { "
        "[Console]::Error.Write('tentativi=' + $tentativi + '; statoAudio=' + $r.AudioState); exit 2 }; "
        "[Console]::Out.Write($x.Text) "
        "} catch { [Console]::Error.Write($_.Exception.Message); exit 5 } "
        "finally { if ($null -ne $r) { $r.Dispose() } }")
    bandiere = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    try:
        processo = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-STA",
             "-Command", script],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            errors="replace", cwd=str(Path.home()),
            env=_ambiente_senza_pyinstaller(), creationflags=bandiere,
            close_fds=True)
        try:
            uscita, errore = processo.communicate(timeout=timeout_secondi + 15)
        except subprocess.TimeoutExpired:
            processo.kill()
            uscita, errore = processo.communicate(timeout=5)
            _registra_errore_voce("ascolto scaduto, PowerShell fermato.", errore)
            raise RuntimeError("Ascolto scaduto. Tocca «Parla ora» e riprova vicino al microfono.")
    except RuntimeError:
        raise
    except Exception as errore:
        _registra_errore_voce("impossibile avviare il riconoscimento Windows.", str(errore))
        raise RuntimeError("Non riesco ad aprire il microfono Windows. Controlla le cuffie o scrivi il comando.") from errore
    testo = (uscita or "").strip()
    dettaglio = (errore or "").strip()
    if processo.returncode == 0 and testo:
        return testo
    if processo.returncode == 2 or not testo and processo.returncode == 0:
        _registra_errore_voce("nessuna frase riconosciuta.", dettaglio)
        raise RuntimeError("Non ho sentito nulla. Tocca «Parla ora», aspetta il bip e parla vicino al microfono JBL.")
    if processo.returncode == 3:
        _registra_errore_voce("riconoscitore vocale italiano non installato.", dettaglio)
        raise RuntimeError("Riconoscimento vocale italiano non installato in Windows. Controlla Impostazioni > Ora e lingua > Voce, oppure scrivi il comando.")
    if processo.returncode == 4:
        _registra_errore_voce("microfono predefinito non disponibile.", dettaglio)
        raise RuntimeError("Microfono non disponibile. Controlla le cuffie JBL come microfono predefinito di Windows, oppure scrivi il comando.")
    _registra_errore_voce("riconoscimento Windows non riuscito; S.R.E. resta aperta.", dettaglio)
    raise RuntimeError("Voce Windows non riuscita, ma S.R.E. resta aperta. Riprova o scrivi il comando; l'errore è nel Registro.")


class ApplicazioneSRE:
    """Stato dell'app e azioni consentite, tutte in sola lettura."""

    def __init__(self, percorso_stato: Optional[Path] = None, trasporto=None) -> None:
        self.controllo = ControlloSicurezza()
        self.blocco = threading.Lock()
        self.cartella_scelta: Optional[str] = None
        self.elementi: list[ElementoCartella] = []
        self.nota_elementi = ""
        self._righe_scritte = 0
        self.percorso_stato = percorso_stato or percorso_collegamento()
        self.trasporto = trasporto or richiesta_cloud
        self.collegamento = self._carica_collegamento()
        self._poll_attivo = False
        self._programmi_hash_pubblicato = None
        self._programmi_pubblicati_il = 0.0
        self._poll_attesa_secondi = INTERVALLO_POLL_SECONDI
        self.screenshot_png: Optional[bytes] = None
        self.screenshot_meta: dict = {}
        self.screenshot_task_remoto: Optional[str] = None
        self.aggiornamento: dict = {"disponibile": False, "installata": installata()}
        self.controllo.aggiungi_registro("Agente avviato in modalità sola lettura.")
        self._salva_registro()

    def _salva_registro(self) -> None:
        nuove = self.controllo.registro[self._righe_scritte:]
        if not nuove:
            return
        try:
            scrivi_registro(nuove)
            self._righe_scritte = len(self.controllo.registro)
        except OSError:
            pass


    def _carica_collegamento(self) -> dict:
        try:
            dati = json.loads(self.percorso_stato.read_text(encoding="utf-8"))
            return dati if isinstance(dati, dict) else {}
        except (OSError, ValueError):
            return {}

    def _salva_collegamento(self) -> None:
        self.percorso_stato.parent.mkdir(parents=True, exist_ok=True)
        temporaneo = self.percorso_stato.with_suffix(".tmp")
        temporaneo.write_text(json.dumps(self.collegamento, ensure_ascii=False), encoding="utf-8")
        temporaneo.replace(self.percorso_stato)
        try:
            os.chmod(self.percorso_stato, 0o600)
        except OSError:
            pass

    def stato_collegamento(self) -> dict:
        c = self.collegamento
        return {
            "accoppiato": bool(c.get("accoppiato")),
            "codice": c.get("codice") if c.get("codice_scade", 0) > time.time() else None,
            "cartella_autorizzata": c.get("cartella_autorizzata"),
            "ultimo_controllo": c.get("ultimo_controllo"),
            "errore": c.get("errore"),
            "programmi": self.programmi_consentiti(),
        }

    def genera_codice_accoppiamento(self) -> dict:
        with self.blocco:
            if self.collegamento.get("accoppiato"):
                raise RuntimeError("S.R.E. è già collegata a Sara.")
            device_id = self.collegamento.get("device_id") or ("vapex-" + secrets.token_hex(8))
            segreto = self.collegamento.get("segreto") or secrets.token_urlsafe(48)
            codice = f"{secrets.randbelow(100000000):08d}"
            salt = secrets.token_hex(16)
            self.collegamento.update({
                "device_id": device_id, "segreto": segreto, "codice": codice,
                "codice_scade": time.time() + 600, "accoppiato": False, "errore": None,
            })
            self._salva_collegamento()
            self.trasporto("/sre/pair/register", "POST", {
                "device_id": device_id,
                "codice_salt": salt,
                "codice_hash": _sha256(f"{salt}:{codice}:{device_id}"),
                "segreto_hash": _sha256(segreto),
                "nome": platform.node() or "Vapex", "versione": VERSIONE,
            })
            self.controllo.aggiungi_registro("Codice accoppiamento Sara generato localmente, valido 10 minuti.")
            self._salva_registro()
        return self.istantanea()

    def autorizza_cartella_sara(self, percorso: str) -> dict:
        cartella = Path(percorso).expanduser()
        if not cartella.is_dir():
            raise ValueError("La cartella scelta non esiste o non è una cartella.")
        with self.blocco:
            self.collegamento["cartella_autorizzata"] = str(cartella)
            self._salva_collegamento()
            self.controllo.aggiungi_registro(f"Cartella autorizzata per compiti Sara: {cartella}")
            self._salva_registro()
        return self.istantanea()


    def programmi_consentiti(self) -> list[dict]:
        programmi=[]
        for voce in self.collegamento.get("programmi_autorizzati", []):
            if isinstance(voce, dict) and voce.get("id") and voce.get("nome") and voce.get("percorso"):
                programmi.append({"id":str(voce["id"]),"nome":str(voce["nome"]),"percorso":str(voce["percorso"])})
        return programmi[:30]

    def aggiungi_programma(self, percorso: str) -> dict:
        programma=valida_programma(percorso)
        with self.blocco:
            elenco=[p for p in self.programmi_consentiti() if p["id"] != programma["id"]]
            elenco.append(programma); self.collegamento["programmi_autorizzati"]=elenco[-30:]
            self._salva_collegamento(); self.controllo.aggiungi_registro(f"Programma consentito aggiunto da Marco: {programma['nome']}")
            self._salva_registro()
        self.pubblica_programmi_sara(forza=True)
        return self.istantanea()

    def rimuovi_programma(self, programma_id: str) -> dict:
        with self.blocco:
            elenco=[p for p in self.programmi_consentiti() if p["id"] != programma_id]
            self.collegamento["programmi_autorizzati"]=elenco; self._salva_collegamento()
            self.controllo.aggiungi_registro("Programma consentito rimosso da Marco."); self._salva_registro()
        self.pubblica_programmi_sara(forza=True); return self.istantanea()

    def pubblica_programmi_sara(self, forza: bool = False) -> None:
        """Pubblica i programmi solo se cambiati (o rinnovo ogni 12 ore).

        Evita una scrittura KV Cloudflare a ogni poll da 15 secondi; il Worker
        deduplica comunque anche i client vecchi. STOP blocca la pubblicazione.
        """
        c=self.collegamento
        if not c.get("accoppiato") or self.controllo.fermato: return
        programmi=[{"id":p["id"],"nome":p["nome"]} for p in self.programmi_consentiti()]
        impronta=_sha256(json.dumps(programmi, ensure_ascii=False, sort_keys=True))
        if (not forza and impronta == self._programmi_hash_pubblicato
                and time.time() - self._programmi_pubblicati_il < RINNOVO_PROGRAMMI_SECONDI):
            return
        try:
            self.trasporto("/sre/device/programs", "POST",
                {"programmi":programmi},
                c.get("device_id",""), c.get("segreto",""))
            self._programmi_hash_pubblicato = impronta
            self._programmi_pubblicati_il = time.time()
        except Exception:
            pass

    def _programma_per_id(self, programma_id: str) -> Optional[dict]:
        return next((p for p in self.programmi_consentiti() if p["id"] == programma_id), None)

    def proponi_programma(self, programma_id: str) -> dict:
        programma=self._programma_per_id(programma_id)
        if not programma: raise ValueError("Programma non presente nell'elenco consentito.")
        with self.blocco:
            self.controllo.proponi(Compito(f"Apri programma: {programma['nome']}",
                "Apre solo questo programma scelto da te, senza argomenti. Approva per avviarlo.",
                lambda programma=programma: apri_programma_consentito(programma)))
            self._salva_registro()
        return self.istantanea()

    def proponi_screenshot(self) -> dict:
        def azione() -> str:
            png,larghezza,altezza=cattura_screenshot_png()
            self.screenshot_png=png; self.screenshot_task_remoto=None
            self.screenshot_meta={"larghezza":larghezza,"altezza":altezza,"byte":len(png),
                                  "creato_il":datetime.now().strftime("%d/%m/%Y %H:%M:%S"),"in_attesa_invio":True,"origine":"locale"}
            return "Screenshot catturato: controlla l'anteprima e premi Invia screenshot a Sara solo se vuoi inviarlo."
        with self.blocco:
            self.controllo.proponi(Compito("Cattura screenshot",
                "Prima approvazione: cattura e anteprima solo locale. L'invio a Sara richiede una seconda approvazione separata.", azione))
            self._salva_registro()
        return self.istantanea()

    def invia_screenshot_approvato(self) -> dict:
        with self.blocco:
            if self.controllo.fermato: raise RuntimeError("Agente fermato con STOP.")
            if not self.screenshot_png:
                raise RuntimeError("Nessuno screenshot in attesa di invio a Sara.")
            if not self.collegamento.get("accoppiato"):
                raise RuntimeError("Sara non è collegata: accoppia prima S.R.E. nei Permessi.")
            task_id=self.screenshot_task_remoto or ("locale-"+secrets.token_hex(12))
            compito=Compito("Screenshot", "", lambda: "", origine="Sara", id_remoto=task_id)
            dati={"formato":"png","larghezza":self.screenshot_meta.get("larghezza"),
                  "altezza":self.screenshot_meta.get("altezza"),
                  "immagine_base64":base64.b64encode(self.screenshot_png).decode("ascii")}
            self._invia_risultato_remoto(compito, "completato", dati, "Screenshot approvato separatamente da Marco.", solleva=True)
            self.controllo.aggiungi_registro("Screenshot inviato a Sara dopo seconda approvazione locale.")
            self.screenshot_png=None; self.screenshot_meta={}; self.screenshot_task_remoto=None
            self._salva_registro()
        return self.istantanea()

    def scarta_screenshot(self) -> dict:
        with self.blocco:
            task=self.screenshot_task_remoto
            self.screenshot_png=None; self.screenshot_meta={}; self.screenshot_task_remoto=None
            self.controllo.aggiungi_registro("Screenshot scartato localmente, non inviato.")
            if task:
                compito=Compito("Screenshot", "", lambda: "", origine="Sara", id_remoto=task)
                self._invia_risultato_remoto(compito, "rifiutato", None, "Marco ha scartato lo screenshot dopo l'anteprima.")
            self._salva_registro()
        return self.istantanea()

    def _invia_risultato_remoto(self, compito: Compito, stato: str, risultato=None, messaggio: str = "", solleva: bool = False) -> None:
        if not compito.id_remoto:
            return
        try:
            self.trasporto("/sre/device/result", "POST", {
                "task_id": compito.id_remoto, "stato": stato,
                "risultato": risultato, "messaggio": messaggio[:500],
            }, self.collegamento.get("device_id", ""), self.collegamento.get("segreto", ""))
        except Exception:
            self.controllo.aggiungi_registro("Risultato compito Sara non inviato: rete non disponibile.")
            if solleva:
                raise RuntimeError("Invio screenshot non riuscito: controlla il collegamento e riprova dall'anteprima.")

    def _compito_remoto(self, dati: dict) -> None:
        task_id = str(dati.get("id", ""))
        tipo = str(dati.get("tipo", ""))
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", task_id) or tipo not in TIPI_COMPITO_SARA:
            return
        try:
            scade = datetime.fromisoformat(str(dati.get("scade_il", "")).replace("Z", "+00:00"))
        except ValueError:
            return
        if scade <= datetime.now(timezone.utc) or scade > datetime.now(timezone.utc) + timedelta(minutes=15):
            return
        if tipo == "stato_pc":
            compito = Compito("Sara chiede: controllo stato PC",
                "Sara riceverà sistema, memoria e disco. Approva solo se vuoi inviarli.",
                lambda: "Stato PC inviato a Sara.", origine="Sara", id_remoto=task_id,
                scade_il=scade, risultato_dati=stato_sistema)
        elif tipo == "apri_programma":
            programma_id=str(dati.get("programma_id", ""))
            programma=self._programma_per_id(programma_id)
            if not programma:
                compito = Compito("Sara chiede: apri programma",
                    "Programma non presente nell'elenco consentito scelto da Marco. Rifiuta: Sara non può indicare percorsi liberi.",
                    lambda: "Programma non consentito.", origine="Sara", id_remoto=task_id, scade_il=scade)
            else:
                compito = Compito(f"Sara chiede: apri {programma['nome']}",
                    "Apre solo questo programma consentito, senza argomenti. Approva solo se vuoi avviarlo ora.",
                    lambda programma=programma: apri_programma_consentito(programma),
                    origine="Sara", id_remoto=task_id, scade_il=scade,
                    risultato_dati=lambda programma=programma: {"programma": programma["nome"]})
        elif tipo == "screenshot":
            def azione_screenshot(task_id=task_id) -> str:
                png,larghezza,altezza=cattura_screenshot_png()
                self.screenshot_png=png; self.screenshot_task_remoto=task_id
                self.screenshot_meta={"larghezza":larghezza,"altezza":altezza,"byte":len(png),
                                      "creato_il":datetime.now().strftime("%d/%m/%Y %H:%M:%S"),"in_attesa_invio":True}
                return "Screenshot catturato: controlla l'anteprima e approva separatamente l'invio a Sara."
            compito = Compito("Sara chiede: screenshot",
                "Prima approvazione: cattura e anteprima solo locale. Non viene inviato nulla finché non premi separatamente Invia a Sara.",
                azione_screenshot, origine="Sara", id_remoto=task_id, scade_il=scade,
                risultato_dati=lambda: {"stato":"anteprima_locale","messaggio":"In attesa seconda approvazione Marco"})
        else:
            cartella_testo = self.collegamento.get("cartella_autorizzata")
            if not cartella_testo:
                compito = Compito("Sara chiede: elenco cartella",
                    "Prima scegli la cartella autorizzata nei Permessi, poi rifiuta e chiedi a Sara di riproporre.",
                    lambda: "Nessuna cartella autorizzata.", origine="Sara", id_remoto=task_id, scade_il=scade)
            else:
                cartella = Path(cartella_testo)
                esito: dict = {}
                def azione(cartella=cartella, esito=esito) -> str:
                    elementi = elenca_cartella(cartella, massimo=200)
                    self.cartella_scelta = str(cartella)
                    self.elementi = elementi
                    esito.update({"cartella": str(cartella),
                                  "elementi": [e.come_dizionario() for e in elementi]})
                    return f"Elenco cartella inviato a Sara ({len(elementi)} elementi)."
                compito = Compito("Sara chiede: elenco cartella autorizzata",
                    f"Sara riceverà nomi e informazioni di base di: {cartella}",
                    azione, origine="Sara", id_remoto=task_id, scade_il=scade,
                    risultato_dati=lambda: esito)
        with self.blocco:
            if self.controllo.fermato or self.controllo.compito_in_attesa is not None:
                self._invia_risultato_remoto(compito, "fermato", None, "S.R.E. occupata o fermata con STOP.")
                return
            self.controllo.proponi(compito)
            self._salva_registro()

    def controlla_cloud_una_volta(self) -> int:
        """Un giro di poll; ritorna i secondi da aspettare prima del prossimo.

        STOP ferma anche il polling Cloudflare. Su errore o HTTP 429 l'attesa
        raddoppia fino a 5 minuti, poi torna a 15 secondi al primo successo.
        """
        c = self.collegamento
        if self.controllo.fermato:
            return INTERVALLO_POLL_SECONDI
        if not c.get("device_id") or not c.get("segreto"):
            return INTERVALLO_POLL_SECONDI
        try:
            if not c.get("accoppiato"):
                risposta = self.trasporto("/sre/pair/status", "GET", None,
                                          c["device_id"], c["segreto"])
                if risposta.get("accoppiato"):
                    with self.blocco:
                        c["accoppiato"] = True
                        c.pop("codice", None)
                        c["errore"] = None
                        self._salva_collegamento()
                        self.controllo.aggiungi_registro("S.R.E. collegata a Sara.")
                        self._salva_registro()
                self._poll_attesa_secondi = INTERVALLO_POLL_SECONDI
                return self._poll_attesa_secondi
            risposta = self.trasporto("/sre/device/poll", "POST", {},
                                      c["device_id"], c["segreto"])
            with self.blocco:
                c["ultimo_controllo"] = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
                c["errore"] = None
            self.pubblica_programmi_sara()
            compito = risposta.get("compito")
            if isinstance(compito, dict):
                self._compito_remoto(compito)
            self._poll_attesa_secondi = INTERVALLO_POLL_SECONDI
        except Exception as errore:
            with self.blocco:
                c["errore"] = "Collegamento Sara non raggiungibile; riprovo da sola."
            codice = getattr(errore, "code", None)
            if codice == 429:
                with self.blocco:
                    c["errore"] = "Cloudflare chiede di rallentare (429); riprovo tra qualche minuto."
            self._poll_attesa_secondi = min(
                INTERVALLO_POLL_MAX_SECONDI,
                max(INTERVALLO_POLL_SECONDI * 2, self._poll_attesa_secondi * 2))
        return self._poll_attesa_secondi

    def avvia_poll_cloud(self) -> None:
        if self._poll_attivo:
            return
        self._poll_attivo = True
        def ciclo():
            while self._poll_attivo:
                attesa = self.controlla_cloud_una_volta()
                time.sleep(attesa)
        threading.Thread(target=ciclo, daemon=True, name="sre-cloud-poll").start()

    def istantanea(self) -> dict:
        with self.blocco:
            compito = self.controllo.compito_in_attesa
            return {
                "versione": VERSIONE,
                "nome": NOME_APP,
                "frase": FRASE_APP,
                "fermato": self.controllo.fermato,
                "compito": None if compito is None else {
                    "titolo": compito.titolo,
                    "descrizione": compito.descrizione,
                    "origine": compito.origine,
                },
                "sistema": stato_sistema(),
                "cartella": self.cartella_scelta,
                "elementi": [e.come_dizionario() for e in self.elementi],
                "nota_elementi": self.nota_elementi,
                "registro": self.controllo.registro[-80:],
                "collegamento": self.stato_collegamento(),
                "screenshot": dict(self.screenshot_meta) if self.screenshot_png else None,
                "aggiornamento": dict(self.aggiornamento),
            }


    def ascolta_voce(self) -> dict:
        """Voce isolata: errori in italiano e nel Registro visibile.

        STOP blocca le azioni, non l'ascolto: Marco deve poter dire
        «riattiva». Ma va detto chiaro, e ogni esito voce deve finire
        nel Registro in memoria (prima gli errori andavano solo nel
        file registro.log: nello screenshot non compariva nessuna riga).
        """
        with self.blocco:
            fermato = self.controllo.fermato
            self.controllo.aggiungi_registro(
                "Voce: ascolto avviato" + (" con STOP attivo (puoi dire «riattiva»)." if fermato else "."))
            self._salva_registro()
        try:
            try:
                testo = ascolta_voce_vosk()
            except (ImportError, FileNotFoundError) as assente:
                _registra_errore_voce("motore Vosk/modello assente, ripiego Windows.", str(assente))
                testo = ascolta_voce_windows()
        except RuntimeError as errore:
            with self.blocco:
                self.controllo.aggiungi_registro(f"Voce: {errore}")
                self._salva_registro()
            raise
        except Exception as errore:
            _registra_errore_voce("errore imprevisto voce; S.R.E. resta aperta.", str(errore))
            with self.blocco:
                self.controllo.aggiungi_registro("Voce: errore imprevisto, S.R.E. resta aperta.")
                self._salva_registro()
            raise RuntimeError("Voce non riuscita, ma S.R.E. resta aperta. Riprova o scrivi il comando.") from errore
        with self.blocco:
            self.controllo.aggiungi_registro("Voce: comando riconosciuto in italiano.")
            self._salva_registro()
        return {"testo": testo, **self.istantanea()}

    def controlla_aggiornamenti(self) -> dict:
        try:
            manifest=scarica_manifest_github()
            self.aggiornamento={**controlla_manifest(manifest), "installata": installata(), "errore": None}
        except Exception:
            self.aggiornamento={"disponibile": False, "installata": installata(),
                                "errore": "Controllo aggiornamenti non riuscito."}
        return self.istantanea()

    def aggiorna_approvato(self) -> dict:
        """Scarica e installa solo dopo clic esplicito Aggiorna di Marco."""
        with self.blocco:
            if self.controllo.fermato: raise RuntimeError("Agente fermato con STOP.")
            if not installata(): raise RuntimeError("Prima installa S.R.E. una tantum.")
            manifest=scarica_manifest_github()
            info=controlla_manifest(manifest)
            if not info["disponibile"]: raise RuntimeError("Nessun aggiornamento disponibile.")
            if not info["pacchetto_url"]: raise RuntimeError("Manifest senza pacchetto GitHub.")
            richiesta=urllib.request.Request(info["pacchetto_url"])
            richiesta.add_header("User-Agent", f"SRE/{VERSIONE}")
            limite = 160*1024*1024 if info["pacchetto_url"].lower().endswith(".exe") else 10*1024*1024
            with urllib.request.urlopen(richiesta, timeout=120) as risposta:
                pacchetto=risposta.read(limite+1)
            if len(pacchetto) > limite: raise ValueError("Pacchetto troppo grande.")
            if info["pacchetto_url"].lower().endswith(".exe"):
                if not in_exe(): raise RuntimeError("Aggiornamento .exe solo dalla versione .exe installata.")
                if hashlib.sha256(pacchetto).hexdigest() != info["sha256"]:
                    raise ValueError("Hash SHA-256 non corrisponde: aggiornamento rifiutato.")
                if pacchetto[:2] != b"MZ": raise ValueError("Pacchetto non e un eseguibile Windows.")
                if info["pacchetto_url"].lower().endswith("/sre-setup.exe"):
                    # 0.7.5 onedir: il pacchetto e l'installer completo,
                    # salvato fuori dalla cartella app (mai _MEI temporanea).
                    destinazione = percorso_setup_aggiornamento()
                    destinazione.parent.mkdir(parents=True, exist_ok=True)
                else:
                    destinazione = Path(sys.executable).resolve().with_name("SRE-nuova.exe")
                destinazione.write_bytes(pacchetto)
            else:
                installa_pacchetto_aggiornamento(pacchetto, manifest)
            self.aggiornamento={**info, "installata": True, "pronto_riavvio": True}
            self.controllo.aggiungi_registro(f"Aggiornamento {info['versione']} verificato e installato accanto alla versione precedente; riavvio richiesto.")
            self._salva_registro()
        return self.istantanea()

    def rollback_manuale(self) -> dict:
        base=cartella_installazione()
        precedente_file=base / "previous.txt"
        if not installata() or not precedente_file.exists(): raise RuntimeError("Nessuna versione precedente disponibile.")
        precedente=precedente_file.read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"[0-9]+(\.[0-9]+){1,3}", precedente): raise RuntimeError("Versione precedente non valida.")
        (base / "current.txt").write_text(precedente, encoding="utf-8")
        (base / "pending.txt").write_text(precedente, encoding="utf-8")
        self.aggiornamento={"disponibile": False, "installata": True, "pronto_riavvio": True, "rollback": precedente}
        self.controllo.aggiungi_registro(f"Rollback manuale alla versione {precedente}; riavvio richiesto.")
        self._salva_registro(); return self.istantanea()

    def proponi_stato(self) -> dict:
        with self.blocco:
            self.controllo.proponi(Compito(
                "Controllo stato PC",
                "Legge sistema, memoria e spazio disco. Non modifica nulla.",
                lambda: "Stato PC aggiornato.",
            ))
            self._salva_registro()
        return self.istantanea()

    def proponi_cartella(self, percorso: str) -> dict:
        cartella = Path(percorso).expanduser()
        if not cartella.is_dir():
            raise ValueError("La cartella scelta non esiste o non è una cartella.")

        def azione() -> str:
            elementi = elenca_cartella(cartella)
            self.cartella_scelta = str(cartella)
            self.elementi = elementi
            self.nota_elementi = (
                f"Mostrati i primi {MAX_ELEMENTI_CARTELLA} elementi."
                if len(elementi) >= MAX_ELEMENTI_CARTELLA else ""
            )
            return f"Elencati {len(elementi)} elementi in sola lettura."

        with self.blocco:
            self.cartella_scelta = str(cartella)
            self.controllo.proponi(Compito(
                "Elenco cartella scelta",
                f"Legge solo nomi e informazioni di base in: {cartella}",
                azione,
            ))
            self._salva_registro()
        return self.istantanea()

    def approva(self) -> dict:
        with self.blocco:
            compito = self.controllo.compito_in_attesa
            if compito and compito.scade_il and compito.scade_il <= datetime.now(timezone.utc):
                self.controllo.rifiuta()
                self._invia_risultato_remoto(compito, "errore", None, "Compito scaduto prima dell'approvazione.")
                raise RuntimeError("Compito Sara scaduto: chiedile di riproporlo.")
            risultato = self.controllo.approva()
            self.controllo.aggiungi_registro(risultato)
            if compito and not (compito.id_remoto and self.screenshot_task_remoto == compito.id_remoto):
                dati = compito.risultato_dati() if compito.risultato_dati else None
                self._invia_risultato_remoto(compito, "completato", dati, risultato)
            self._salva_registro()
        return self.istantanea()

    def rifiuta(self) -> dict:
        with self.blocco:
            compito = self.controllo.compito_in_attesa
            self.controllo.rifiuta()
            if compito:
                self._invia_risultato_remoto(compito, "rifiutato", None, "Marco ha rifiutato localmente.")
            self._salva_registro()
        return self.istantanea()

    def stop(self) -> dict:
        with self.blocco:
            if self.screenshot_task_remoto:
                compito_shot=Compito("Screenshot", "", lambda: "", origine="Sara", id_remoto=self.screenshot_task_remoto)
                self.screenshot_png=None; self.screenshot_meta={}; self.screenshot_task_remoto=None
                self._invia_risultato_remoto(compito_shot, "fermato", None, "Marco ha premuto STOP: screenshot scartato.")
            compito = self.controllo.compito_in_attesa
            self.controllo.stop()
            if compito:
                self._invia_risultato_remoto(compito, "fermato", None, "Marco ha premuto STOP localmente.")
            self._salva_registro()
        return self.istantanea()

    def riattiva(self) -> dict:
        with self.blocco:
            self.controllo.riattiva()
            self._salva_registro()
        return self.istantanea()


def crea_server(app: ApplicazioneSRE, token: str, coda_scelta_cartella: "queue.Queue"):
    pagina = _leggi_risorsa("interfaccia.html")
    sfondo = _leggi_risorsa("sfondo-sre.jpg")

    class Gestore(BaseHTTPRequestHandler):
        server_version = "SRE/0.6"

        def log_message(self, formato, *args):  # niente log in console
            pass

        def _token_valido(self, percorso) -> bool:
            fornito = self.headers.get("X-SRE-Token", "")
            if not fornito:
                fornito = parse_qs(percorso.query).get("token", [""])[0]
            return secrets.compare_digest(fornito, token)

        def _invia(self, codice: int, corpo: bytes, tipo: str) -> None:
            self.send_response(codice)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(corpo)

        def _invia_json(self, codice: int, dati: dict) -> None:
            self._invia(codice, json.dumps(dati, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8")

        def _controlla(self, percorso) -> bool:
            host = self.headers.get("Host", "")
            if not (host.startswith("127.0.0.1") or host.startswith("localhost")):
                self._invia_json(403, {"errore": "Accesso consentito solo da questo PC."})
                return False
            if not self._token_valido(percorso):
                self._invia_json(403, {"errore": "Sessione non valida. Riapri S.R.E. dall'icona desktop."})
                return False
            return True

        def do_GET(self):
            percorso = urlparse(self.path)
            if not self._controlla(percorso):
                return
            if percorso.path in ("/", "/index.html"):
                self._invia(200, pagina, "text/html; charset=utf-8")
            elif percorso.path == "/sfondo-sre.jpg":
                self._invia(200, sfondo, "image/jpeg")
            elif percorso.path == "/api/stato":
                self._invia_json(200, app.istantanea())
            elif percorso.path == "/api/screenshot-anteprima":
                if app.screenshot_png:
                    self._invia(200, app.screenshot_png, "image/png")
                else:
                    self._invia_json(404, {"errore": "Nessuno screenshot in anteprima."})
            else:
                self._invia_json(404, {"errore": "Pagina non trovata."})

        def do_POST(self):
            percorso = urlparse(self.path)
            if not self._controlla(percorso):
                return
            try:
                lunghezza = min(int(self.headers.get("Content-Length", "0")), 65536)
                dati = json.loads(self.rfile.read(lunghezza) or b"{}") if lunghezza else {}
                if percorso.path == "/api/proponi-stato":
                    risultato = app.proponi_stato()
                elif percorso.path == "/api/proponi-cartella":
                    risultato = app.proponi_cartella(str(dati.get("percorso", "")).strip())
                elif percorso.path == "/api/scegli-cartella":
                    evento = threading.Event()
                    esito: dict = {}
                    coda_scelta_cartella.put((evento, esito))
                    if not evento.wait(timeout=180):
                        raise RuntimeError("Scelta cartella scaduta, riprova.")
                    if not esito.get("percorso"):
                        risultato = app.istantanea()
                    else:
                        risultato = app.proponi_cartella(esito["percorso"])
                elif percorso.path == "/api/approva":
                    risultato = app.approva()
                elif percorso.path == "/api/rifiuta":
                    risultato = app.rifiuta()
                elif percorso.path == "/api/stop":
                    risultato = app.stop()
                elif percorso.path == "/api/genera-codice":
                    risultato = app.genera_codice_accoppiamento()
                elif percorso.path == "/api/autorizza-cartella":
                    evento = threading.Event()
                    esito = {}
                    coda_scelta_cartella.put((evento, esito))
                    if not evento.wait(timeout=180):
                        raise RuntimeError("Scelta cartella scaduta, riprova.")
                    risultato = app.autorizza_cartella_sara(esito["percorso"]) if esito.get("percorso") else app.istantanea()
                elif percorso.path == "/api/proponi-programma":
                    risultato = app.proponi_programma(str(dati.get("programma_id", "")))
                elif percorso.path == "/api/rimuovi-programma":
                    risultato = app.rimuovi_programma(str(dati.get("programma_id", "")))
                elif percorso.path == "/api/aggiungi-programma":
                    evento = threading.Event(); esito = {}
                    coda_scelta_cartella.put((evento, esito, "programma"))
                    if not evento.wait(timeout=180): raise RuntimeError("Scelta programma scaduta, riprova.")
                    risultato = app.aggiungi_programma(esito["percorso"]) if esito.get("percorso") else app.istantanea()
                elif percorso.path == "/api/proponi-screenshot":
                    risultato = app.proponi_screenshot()
                elif percorso.path == "/api/invia-screenshot":
                    risultato = app.invia_screenshot_approvato()
                elif percorso.path == "/api/scarta-screenshot":
                    risultato = app.scarta_screenshot()
                elif percorso.path == "/api/controlla-aggiornamenti":
                    risultato = app.controlla_aggiornamenti()
                elif percorso.path == "/api/aggiorna":
                    risultato = app.aggiorna_approvato()
                elif percorso.path == "/api/rollback":
                    risultato = app.rollback_manuale()
                elif percorso.path == "/api/mostra-finestra":
                    risultato = app.istantanea()
                    mostra_finestra_app()
                elif percorso.path == "/api/chiudi-istanza":
                    risultato = app.istantanea()
                    threading.Timer(0.3, chiudi_finestra_app).start()
                elif percorso.path == "/api/riavvia":
                    risultato = app.istantanea()
                    RIAVVIO_RICHIESTO.set()
                    threading.Timer(0.6, chiudi_finestra_app).start()
                elif percorso.path == "/api/ascolta-voce":
                    risultato = app.ascolta_voce()
                elif percorso.path == "/api/riattiva":
                    risultato = app.riattiva()
                else:
                    self._invia_json(404, {"errore": "Azione non trovata."})
                    return
                self._invia_json(200, risultato)
            except (RuntimeError, ValueError, OSError) as errore:
                self._invia_json(400, {"errore": str(errore)})
            except Exception as errore:
                # Mai chiudere S.R.E. per un errore di una singola azione.
                try:
                    scrivi_registro([f"Errore azione {percorso.path}: {type(errore).__name__}: {str(errore)[:300]}"])
                except OSError:
                    pass
                self._invia_json(400, {"errore": "Azione non riuscita, ma S.R.E. resta aperta. Riprova; l'errore è nel Registro."})

    # Solo loopback: mai raggiungibile da altri dispositivi della rete.
    return ThreadingHTTPServer((HOST_LOCALE, 0), Gestore)


def _scegli_programma_nativo() -> str:
    import tkinter as tk
    from tkinter import filedialog
    radice = tk.Tk(); radice.withdraw(); radice.attributes("-topmost", True)
    try:
        return filedialog.askopenfilename(
            title="Scegli un programma consentito per S.R.E.",
            filetypes=[("Programmi Windows", "*.exe *.lnk"), ("Tutti i file", "*.*")],
            parent=radice) or ""
    finally:
        radice.destroy()

def _scegli_cartella_nativa() -> str:
    """Selettore cartelle di Windows tramite Tkinter (thread principale)."""
    import tkinter as tk
    from tkinter import filedialog

    radice = tk.Tk()
    radice.withdraw()
    radice.attributes("-topmost", True)
    try:
        return filedialog.askdirectory(
            title="Scegli la cartella da elencare in sola lettura",
            mustexist=True,
            parent=radice,
        ) or ""
    finally:
        radice.destroy()


def mostra_finestra_app() -> None:
    """Riporta in primo piano la finestra S.R.E. gia aperta (mai browser)."""
    finestra = FINESTRA_APP
    if finestra is None:
        return
    def _mostra() -> None:
        try:
            finestra.restore()
        except Exception:
            pass
        try:
            finestra.show()
        except Exception:
            pass
    threading.Thread(target=_mostra, daemon=True).start()

def chiudi_finestra_app() -> None:
    """Chiude la finestra in modo pulito: WebView2 rilascia le DLL temporanee
    e PyInstaller rimuove la cartella _MEI senza errore."""
    finestra = FINESTRA_APP
    if finestra is not None:
        try:
            finestra.destroy()
            return
        except Exception:
            pass
    if in_exe():
        # Nell'exe mai os._exit: era la causa dell'errore cartella _MEI.
        return
    # Ripiego browser/sviluppo: nessun WebView2 da rilasciare.
    os._exit(42 if RIAVVIO_RICHIESTO.is_set() else 0)

def percorso_setup_aggiornamento() -> Path:
    return percorso_registro().parent / "aggiornamenti" / "SRE-Setup-nuovo.exe"


# Helper aggiornamento (0.7.6): il setup NON parte dalla S.R.E. ancora
# aperta/in chiusura. Era il deadlock DeleteFile codice 32 su
# D:\\SRE\\SRE.exe: l'installer provava a sovrascrivere l'exe del processo
# che lo aveva lanciato (bootloader onefile + WebView2 ancora vivi, anche
# senza finestra visibile). L'helper aspetta che nessun processo SRE con
# quel percorso esista piu e che l'exe sia sbloccato, poi lancia il setup.
_HELPER_SETUP_PS1 = r"""
param([string]$Setup, [string]$ExeAttuale, [string]$Log)
$limite = (Get-Date).AddSeconds(90)
while ((Get-Date) -lt $limite) {
  $vivo = $false
  foreach ($p in (Get-Process -Name SRE -ErrorAction SilentlyContinue)) {
    try { if ($p.Path -eq $ExeAttuale) { $vivo = $true } } catch { $vivo = $true }
  }
  if (-not $vivo) {
    try {
      $fs = [IO.File]::Open($ExeAttuale, 'Open', 'ReadWrite', 'None')
      $fs.Close(); break
    } catch { if (-not (Test-Path $ExeAttuale)) { break } }
  }
  Start-Sleep -Milliseconds 500
}
Start-Process -FilePath $Setup -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/CLOSEAPPLICATIONS',('"/LOG=' + $Log + '"')
"""


def avvia_setup_aggiornamento() -> bool:
    """Avvia l'installer verificato una sola volta, dopo l'uscita di S.R.E.

    Il file viene rinominato prima del lancio: la nuova versione non lo
    riavvia in loop. Un helper PowerShell scollegato aspetta che la vecchia
    S.R.E. sia davvero chiusa e l'exe sbloccato (mai setup lanciato dal
    processo da sovrascrivere: DeleteFile codice 32). Se il lancio
    dell'helper fallisce, il pendente viene rimesso al suo posto.
    """
    setup = percorso_setup_aggiornamento()
    if not setup.exists() or setup.stat().st_size < 1024 * 1024:
        return False
    applicato = setup.with_name("SRE-Setup-applicato.exe")
    try:
        with setup.open("rb") as f:
            if f.read(2) != b"MZ":
                return False
        if applicato.exists():
            applicato.replace(setup.with_name("SRE-Setup-applicato-vecchio.exe"))
        setup.replace(applicato)
        helper = setup.with_name("aspetta-e-installa.ps1")
        helper.write_text(_HELPER_SETUP_PS1, encoding="utf-8")
        log = setup.with_name("installazione.log")
        bandiere = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "DETACHED_PROCESS", 0))
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-File", str(helper),
             "-Setup", str(applicato),
             "-ExeAttuale", str(Path(sys.executable).resolve()),
             "-Log", str(log)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, cwd=str(Path.home()),
            env=_ambiente_senza_pyinstaller(), creationflags=bandiere,
            close_fds=True)
        return True
    except OSError:
        # Lancio fallito: rimetti il pendente, niente aggiornamento perso.
        try:
            if applicato.exists() and not setup.exists():
                applicato.replace(setup)
        except OSError:
            pass
        return False


def pulisci_vecchia_installazione() -> None:
    """Rimuove exe/_internal spostati da parte dall'installer (0.7.6).

    Nomi esatti accanto all'exe, solo se non piu bloccati; mai altri file.
    """
    if not in_exe():
        return
    cartella = Path(sys.executable).resolve().parent
    try:
        (cartella / "SRE-vecchia-in-uso.exe").unlink(missing_ok=True)
    except OSError:
        pass
    # _internal-vecchio: solo quella cartella esatta, dal fondo verso l'alto.
    vecchio = cartella / "_internal-vecchio"
    try:
        if vecchio.is_dir() and not vecchio.is_symlink():
            for radice, sottocartelle, file in os.walk(vecchio, topdown=False):
                for nome in file:
                    try:
                        (Path(radice) / nome).unlink(missing_ok=True)
                    except OSError:
                        pass
                for nome in sottocartelle:
                    try:
                        (Path(radice) / nome).rmdir()
                    except OSError:
                        pass
            vecchio.rmdir()
    except OSError:
        pass


def applica_aggiornamento_pendente_exe() -> bool:
    """All'avvio exe: se Marco ha chiuso a mano dopo Aggiorna, applica lo swap.

    SRE-nuova.exe esiste solo dopo download con hash verificato dal clic
    Aggiorna. Sostituisce SRE.exe, conserva SRE-precedente.exe e riparte.
    True se ha rilanciato la nuova versione (il chiamante deve uscire).
    """
    if not in_exe() or os.environ.get("SRE_SWAP_FATTO") == "1":
        return False
    if avvia_setup_aggiornamento():
        return True
    attuale = Path(sys.executable).resolve()
    nuova = attuale.with_name("SRE-nuova.exe")
    if not nuova.exists() or nuova.stat().st_size < 1024 * 1024:
        return False
    try:
        with nuova.open("rb") as f:
            if f.read(2) != b"MZ":
                return False
        precedente = attuale.with_name("SRE-precedente.exe")
        if precedente.exists():
            precedente.replace(attuale.with_name("SRE-precedente-vecchia.exe"))
        attuale.replace(precedente)
        nuova.replace(attuale)
        os.environ["SRE_SWAP_FATTO"] = "1"
        os.startfile(str(attuale))  # solo Windows, nessun comando shell
        return True
    except OSError:
        return False

def riavvia_con_aggiornamento_exe() -> None:
    """Se c'e SRE-nuova.exe verificata, sostituisce l'eseguibile e riparte.

    Windows permette di rinominare l'.exe in esecuzione: la vecchia resta
    come SRE-precedente.exe per rollback manuale, mai cancellata in silenzio.
    """
    if in_exe():
        if avvia_setup_aggiornamento():
            return
        attuale = Path(sys.executable).resolve()
        nuova = attuale.with_name("SRE-nuova.exe")
        if nuova.exists():
            precedente = attuale.with_name("SRE-precedente.exe")
            try:
                if precedente.exists():
                    precedente.replace(attuale.with_name("SRE-precedente-vecchia.exe"))
                attuale.replace(precedente)
                nuova.replace(attuale)
                os.startfile(str(attuale))  # solo Windows, nessun comando shell
                return
            except OSError:
                pass

def apri_finestra_propria(indirizzo: str) -> bool:
    """Finestra S.R.E. senza browser (WebView2 via pywebview). True se usata."""
    try:
        import webview
    except Exception:
        return False
    try:
        global FINESTRA_APP
        FINESTRA_APP = webview.create_window(
            f"{NOME_APP} v{VERSIONE}", indirizzo,
            width=1280, height=800, min_size=(900, 560),
            background_color="#1a0f08",
        )
        icona = cartella_risorse() / "SRE.ico"
        profilo = percorso_registro().parent / "webview"
        profilo.mkdir(parents=True, exist_ok=True)
        webview.start(icon=str(icona) if icona.exists() else None,
                      storage_path=str(profilo), private_mode=False)
        return True
    except Exception:
        return False

def main() -> int:
    if "--prova-avvio" in sys.argv:
        pagina = _leggi_risorsa("interfaccia.html")
        if b"Sara Radiance Entity" not in pagina:
            return 2
        print(f"S.R.E. {VERSIONE} prova avvio riuscita.")
        return 0
    if applica_aggiornamento_pendente_exe():
        return 0
    pulisci_vecchia_installazione()
    # Istanza singola: seconda apertura riusa la sessione esistente.
    blocco_istanza = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        blocco_istanza.bind((HOST_LOCALE, 47833)); blocco_istanza.listen(1)
    except OSError:
        # Se gira una versione diversa (es. dopo installazione manuale),
        # chiedile di chiudersi e prendi il suo posto; stessa versione = riusa.
        try:
            cartella = percorso_registro().parent
            indirizzo = (cartella / "sessione.txt").read_text(encoding="utf-8").strip()
            versione_attiva = (cartella / "sessione-versione.txt").read_text(encoding="utf-8").strip()
            if versione_attiva and versione_attiva != VERSIONE and indirizzo.startswith(f"http://{HOST_LOCALE}:"):
                base_url, _, query = indirizzo.partition("?")
                richiesta = urllib.request.Request(base_url + "api/chiudi-istanza?" + query, data=b"{}", method="POST")
                richiesta.add_header("Content-Type", "application/json")
                try: urllib.request.urlopen(richiesta, timeout=3).read()
                except Exception: pass
                for _ in range(25):
                    time.sleep(0.2)
                    try:
                        blocco_istanza.bind((HOST_LOCALE, 47833)); blocco_istanza.listen(1); break
                    except OSError:
                        continue
                else:
                    return 0
            elif indirizzo.startswith(f"http://{HOST_LOCALE}:"):
                if in_exe():
                    # Icona desktop cliccata con S.R.E. gia aperta: riporta
                    # la finestra in primo piano, MAI aprire HTML nel browser.
                    base_url, _, query = indirizzo.partition("?")
                    richiesta = urllib.request.Request(base_url + "api/mostra-finestra?" + query, data=b"{}", method="POST")
                    richiesta.add_header("Content-Type", "application/json")
                    try: urllib.request.urlopen(richiesta, timeout=3).read()
                    except Exception: pass
                    return 0
                webbrowser.open(indirizzo); return 0
            else:
                return 0
        except OSError:
            return 0
    app = ApplicazioneSRE()
    try:
        base = cartella_installazione()
        if installata():
            (base / "health.txt").write_text(VERSIONE, encoding="utf-8")
            pendente = base / "pending.txt"
            if pendente.exists() and pendente.read_text(encoding="utf-8").strip() == VERSIONE:
                pendente.unlink()
    except OSError:
        pass
    app.avvia_poll_cloud()
    threading.Thread(target=app.controlla_aggiornamenti, daemon=True, name="sre-update-check").start()
    token = secrets.token_urlsafe(24)
    coda: queue.Queue = queue.Queue()
    server = crea_server(app, token, coda)
    porta = server.server_address[1]
    indirizzo = f"http://{HOST_LOCALE}:{porta}/?token={token}"
    filo = threading.Thread(target=server.serve_forever, daemon=True)
    filo.start()
    try:
        sessione = percorso_registro().parent / "sessione.txt"
        sessione.parent.mkdir(parents=True, exist_ok=True)
        sessione.write_text(indirizzo, encoding="utf-8")
        (sessione.parent / "sessione-versione.txt").write_text(VERSIONE, encoding="utf-8")
        os.chmod(sessione, 0o600)
    except OSError:
        pass
    print(f"{NOME_APP} v{VERSIONE} avviata su questo PC.")
    def servi_scelte() -> None:
        while filo.is_alive():
            try:
                voce = coda.get(timeout=0.25)
                evento, esito = voce[0], voce[1]
                tipo_scelta = voce[2] if len(voce) > 2 else "cartella"
            except queue.Empty:
                continue
            try:
                esito["percorso"] = _scegli_programma_nativo() if tipo_scelta == "programma" else _scegli_cartella_nativa()
            except Exception:
                esito["percorso"] = ""
            evento.set()
    threading.Thread(target=servi_scelte, daemon=True, name="sre-scelte").start()
    try:
        if not apri_finestra_propria(indirizzo):
            # Ripiego: browser predefinito (sviluppo o WebView2 assente).
            webbrowser.open(indirizzo)
            while filo.is_alive():
                time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
    if RIAVVIO_RICHIESTO.is_set():
        time.sleep(0.5)  # lascia rilasciare le DLL a WebView2
        riavvia_con_aggiornamento_exe()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
