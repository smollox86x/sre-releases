#!/usr/bin/env python3
"""S.R.E. - Sara Radiance Entity, agente locale personale, versione 0.7.8.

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


VERSIONE = "0.7.8"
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
        # Avanzamento aggiornamento (0.7.8): fasi e percentuale reale,
        # cosi Marco vede se sta aggiornando o se si e fermato.
        self.progresso_aggiornamento: dict = {"fase": "nessuna", "percentuale": None,
                                              "messaggio": "", "versione": None}
        self._aggiornamento_in_corso = False
        # Esito dell'aggiornamento precedente, dal marcatore lasciato
        # prima del riavvio: successo con versione, o errore visibile.
        self.esito_aggiornamento: Optional[dict] = self._leggi_esito_aggiornamento()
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
                "aggiornamento": {**self.aggiornamento,
                                  "progresso": dict(self.progresso_aggiornamento),
                                  "esito": dict(self.esito_aggiornamento) if self.esito_aggiornamento else None},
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


    def _percorso_marcatore_aggiornamento(self) -> Path:
        return self.percorso_stato.parent / "aggiornamenti" / "aggiornamento-atteso.json"

    def _leggi_esito_aggiornamento(self) -> Optional[dict]:
        """Dopo il riavvio: dice se l'aggiornamento e riuscito davvero.

        Prima di chiudersi per installare, S.R.E. lascia un marcatore con
        versione di partenza e di arrivo. Al nuovo avvio: se la versione
        attuale e quella di arrivo (o piu nuova) e un successo; se e
        ancora quella di partenza, l'installazione non e riuscita e va
        detto chiaro, con log e possibilita di riprovare.
        """
        marcatore = self._percorso_marcatore_aggiornamento()
        try:
            dati = json.loads(marcatore.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        try:
            marcatore.unlink()
        except OSError:
            pass
        da = str(dati.get("da", "")); a = str(dati.get("a", ""))
        if not re.fullmatch(r"[0-9]+(\.[0-9]+){1,3}", a):
            return None
        cartella_log = str(marcatore.parent)
        if _versione_tuple(VERSIONE) >= _versione_tuple(a):
            return {"successo": True, "da": da, "a": a, "versione": VERSIONE,
                    "messaggio": f"Aggiornamento effettuato con successo: ora sei alla versione {VERSIONE}."}
        return {"successo": False, "da": da, "a": a, "versione": VERSIONE,
                "log": cartella_log,
                "messaggio": (f"L'aggiornamento alla versione {a} non e riuscito: "
                              f"sei ancora alla {VERSIONE}. Dettagli nei log in {cartella_log}. "
                              "Puoi riprovare da Permessi.")}

    def chiudi_esito_aggiornamento(self) -> dict:
        with self.blocco:
            self.esito_aggiornamento = None
        return self.istantanea()

    def _imposta_progresso(self, fase: str, messaggio: str, percentuale=None,
                           versione=None, **extra) -> None:
        with self.blocco:
            self.progresso_aggiornamento = {"fase": fase, "messaggio": messaggio,
                                            "percentuale": percentuale,
                                            "versione": versione, **extra}

    def controlla_aggiornamenti(self) -> dict:
        try:
            manifest=scarica_manifest_github()
            self.aggiornamento={**controlla_manifest(manifest), "installata": installata(), "errore": None}
        except Exception:
            self.aggiornamento={"disponibile": False, "installata": installata(),
                                "errore": "Controllo aggiornamenti non riuscito."}
        return self.istantanea()

    def aggiorna_approvato(self) -> dict:
        """Avvia l'aggiornamento in un filo separato, con avanzamento.

        Solo dopo clic esplicito Aggiorna di Marco. Torna subito: la
        schermata segue fasi e percentuale dal polling stato, invece di
        restare bloccata senza sapere se sta scaricando o e ferma.
        """
        with self.blocco:
            if self.controllo.fermato: raise RuntimeError("Agente fermato con STOP.")
            if not installata(): raise RuntimeError("Prima installa S.R.E. una tantum.")
            if self._aggiornamento_in_corso:
                return self.istantanea()
            self._aggiornamento_in_corso = True
            self.esito_aggiornamento = None
            self.progresso_aggiornamento = {"fase": "controllo", "percentuale": None,
                                            "versione": None,
                                            "messaggio": "Controllo la versione disponibile..."}
        threading.Thread(target=self._lavoro_aggiornamento, daemon=True,
                         name="sre-aggiornamento").start()
        return self.istantanea()

    def _lavoro_aggiornamento(self) -> None:
        versione = None
        try:
            manifest = scarica_manifest_github()
            info = controlla_manifest(manifest)
            if not info["disponibile"]: raise RuntimeError("Nessun aggiornamento disponibile.")
            if not info["pacchetto_url"]: raise RuntimeError("Manifest senza pacchetto GitHub.")
            versione = info["versione"]
            eseguibile = info["pacchetto_url"].lower().endswith(".exe")
            if eseguibile and not in_exe():
                raise RuntimeError("Aggiornamento .exe solo dalla versione .exe installata.")
            limite = 160*1024*1024 if eseguibile else 10*1024*1024
            richiesta = urllib.request.Request(info["pacchetto_url"])
            richiesta.add_header("User-Agent", f"SRE/{VERSIONE}")
            self._imposta_progresso("download", f"Scarico S.R.E. {versione}...", 0, versione)
            with urllib.request.urlopen(richiesta, timeout=120) as risposta:
                totale = int(risposta.headers.get("Content-Length") or 0)
                pezzi = []; scaricati = 0
                while True:
                    pezzo = risposta.read(262144)
                    if not pezzo:
                        break
                    pezzi.append(pezzo); scaricati += len(pezzo)
                    if scaricati > limite: raise ValueError("Pacchetto troppo grande.")
                    percentuale = round(scaricati * 100 / totale) if totale else None
                    self._imposta_progresso(
                        "download",
                        (f"Scarico S.R.E. {versione}: {scaricati/1048576:.1f} di "
                         f"{totale/1048576:.1f} MB" if totale else
                         f"Scarico S.R.E. {versione}: {scaricati/1048576:.1f} MB"),
                        percentuale, versione,
                        scaricati_mb=round(scaricati/1048576, 1),
                        totale_mb=round(totale/1048576, 1) if totale else None)
            pacchetto = b"".join(pezzi)
            self._imposta_progresso("verifica",
                                    "Download completo: verifico che il file sia integro (hash SHA-256)...",
                                    100, versione)
            if hashlib.sha256(pacchetto).hexdigest() != info["sha256"]:
                raise ValueError("Hash SHA-256 non corrisponde: aggiornamento rifiutato.")
            self._imposta_progresso("installazione",
                                    "File verificato: preparo l'installazione...",
                                    100, versione)
            if eseguibile:
                if pacchetto[:2] != b"MZ": raise ValueError("Pacchetto non e un eseguibile Windows.")
                if info["pacchetto_url"].lower().endswith("/sre-setup.exe"):
                    destinazione = percorso_setup_aggiornamento()
                    destinazione.parent.mkdir(parents=True, exist_ok=True)
                else:
                    destinazione = Path(sys.executable).resolve().with_name("SRE-nuova.exe")
                destinazione.write_bytes(pacchetto)
            else:
                installa_pacchetto_aggiornamento(pacchetto, manifest)
            # Marcatore per la conferma dopo il riavvio (successo o errore).
            try:
                marcatore = self._percorso_marcatore_aggiornamento()
                marcatore.parent.mkdir(parents=True, exist_ok=True)
                marcatore.write_text(json.dumps(
                    {"da": VERSIONE, "a": versione,
                     "quando": time.strftime("%Y-%m-%d %H:%M:%S")}), encoding="utf-8")
            except OSError:
                pass
            with self.blocco:
                self.aggiornamento = {**info, "installata": True, "pronto_riavvio": True}
                self.controllo.aggiungi_registro(
                    f"Aggiornamento {versione} scaricato e verificato; riavvio per installare.")
                self._salva_registro()
            self._imposta_progresso(
                "riavvio",
                f"Pronto: S.R.E. si chiude, installa la {versione} e si riapre da sola. "
                "Aspetta qualche secondo, non chiudere il PC.",
                100, versione)
        except Exception as errore:
            log = str(self._percorso_marcatore_aggiornamento().parent)
            with self.blocco:
                self.controllo.aggiungi_registro(f"Aggiornamento non riuscito: {errore}")
                self._salva_registro()
            self._imposta_progresso(
                "errore",
                f"Aggiornamento non riuscito: {errore} Puoi riprovare; dettagli nei log in {log}.",
                None, versione, log=log)
        finally:
            with self.blocco:
                self._aggiornamento_in_corso = False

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
                elif percorso.path == "/api/chiudi-esito-aggiornamento":
                    risultato = app.chiudi_esito_aggiornamento()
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
param([string]$Setup, [string]$ExeAttuale, [string]$Log, [string]$HelperLog)
$ErrorActionPreference = 'Stop'
function Scrivi-Log([string]$Testo) {
  try { Add-Content -LiteralPath $HelperLog -Encoding UTF8 -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $Testo) } catch {}
}
function Ripristina-Pendente {
  try {
    $pendente = Join-Path (Split-Path -Parent $Setup) 'SRE-Setup-nuovo.exe'
    if ((Test-Path -LiteralPath $Setup) -and -not (Test-Path -LiteralPath $pendente)) {
      Move-Item -LiteralPath $Setup -Destination $pendente
      Scrivi-Log 'Aggiornamento rimesso in attesa per nuovo tentativo.'
    }
  } catch { Scrivi-Log ('Ripristino pendente fallito: ' + $_.Exception.Message) }
}
try {
  Scrivi-Log 'Helper avviato: aspetto uscita completa S.R.E.'
  $limite = (Get-Date).AddMinutes(10)
  $libero = $false
  while ((Get-Date) -lt $limite) {
    $vivo = $false
    foreach ($p in (Get-Process -Name SRE -ErrorAction SilentlyContinue)) {
      try { if ($p.Path -ieq $ExeAttuale) { $vivo = $true } } catch { $vivo = $true }
    }
    if (-not $vivo) {
      if (-not (Test-Path -LiteralPath $ExeAttuale)) { $libero = $true; break }
      try {
        $fs = [IO.File]::Open($ExeAttuale, 'Open', 'ReadWrite', 'None')
        $fs.Close(); $libero = $true; break
      } catch {}
    }
    Start-Sleep -Milliseconds 500
  }
  if (-not $libero) {
    Scrivi-Log 'Timeout: S.R.E. ancora aperta o exe bloccato; setup NON lanciato.'
    Ripristina-Pendente
    exit 2
  }
  Scrivi-Log 'S.R.E. chiusa ed exe libero: lancio installer silenzioso.'
  $argomenti = @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/CLOSEAPPLICATIONS',('/LOG="' + $Log + '"'))
  $processo = Start-Process -FilePath $Setup -ArgumentList $argomenti -Wait -PassThru
  Scrivi-Log ('Installer terminato, codice uscita ' + $processo.ExitCode + '.')
  if ($processo.ExitCode -ne 0) { Ripristina-Pendente; exit $processo.ExitCode }
} catch {
  Scrivi-Log ('Errore helper: ' + $_.Exception.Message)
  Ripristina-Pendente
  exit 1
}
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
        helper_log = setup.with_name("helper-aggiornamento.log")
        bandiere = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "DETACHED_PROCESS", 0))
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-File", str(helper),
             "-Setup", str(applicato),
             "-ExeAttuale", str(Path(sys.executable).resolve()),
             "-Log", str(log), "-HelperLog", str(helper_log)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, cwd=str(Path.home()),
            env=_ambiente_senza_pyinstaller(), creationflags=bandiere,
            close_fds=True)
        return True
    except OSError as errore:
        try:
            scrivi_registro([f"Aggiornamento: lancio helper fallito ({type(errore).__name__}: {errore}); pendente conservato."])
        except OSError:
            pass
        # Lancio fallito: rimetti il pendente, niente aggiornamento perso.
        try:
            if applicato.exists() and not setup.exists():
                applicato.replace(setup)
        except OSError:
            pass
        return False


def pulisci_vecchia_installazione() -> None:
    """Rimuove exe/_internal spostati da parte dall'installer.

    Solo nomi con prefisso esatto accanto all'exe, se non piu bloccati.
    """
    if not in_exe():
        return
    cartella = Path(sys.executable).resolve().parent
    for vecchio_exe in cartella.glob("SRE-vecchia-in-uso*.exe"):
        try:
            vecchio_exe.unlink(missing_ok=True)
        except OSError:
            pass
    for vecchio in cartella.glob("_internal-vecchio*"):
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
