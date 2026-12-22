#!/usr/bin/env python3
"""S.R.E. - Sara Radiance Entity, agente locale personale, versione 0.7.5.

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
- voce push-to-talk Windows nativa: microfono solo dopo clic, una frase in italiano.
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


VERSIONE = "0.7.5"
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
    "91mF"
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


def ascolta_voce_windows(timeout_secondi: int = 10) -> str:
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
        "$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
        "try { $r.SetInputToDefaultAudioDevice() } "
        "catch { [Console]::Error.Write($_.Exception.Message); exit 4 }; "
        "$r.InitialSilenceTimeout = [TimeSpan]::FromSeconds(5); "
        "$r.BabbleTimeout = [TimeSpan]::FromSeconds(5); "
        "$r.EndSilenceTimeout = [TimeSpan]::FromSeconds(2); "
        f"$x = $r.Recognize([TimeSpan]::FromSeconds({int(timeout_secondi)})); "
        "if ($null -eq $x -or -not $x.Text) { exit 2 }; "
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
        raise RuntimeError("Non ho sentito nulla. Tocca «Parla ora» e riprova vicino al microfono.")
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
        self.pubblica_programmi_sara()
        return self.istantanea()

    def rimuovi_programma(self, programma_id: str) -> dict:
        with self.blocco:
            elenco=[p for p in self.programmi_consentiti() if p["id"] != programma_id]
            self.collegamento["programmi_autorizzati"]=elenco; self._salva_collegamento()
            self.controllo.aggiungi_registro("Programma consentito rimosso da Marco."); self._salva_registro()
        self.pubblica_programmi_sara(); return self.istantanea()

    def pubblica_programmi_sara(self) -> None:
        c=self.collegamento
        if not c.get("accoppiato"): return
        try:
            self.trasporto("/sre/device/programs", "POST",
                {"programmi":[{"id":p["id"],"nome":p["nome"]} for p in self.programmi_consentiti()]},
                c.get("device_id",""), c.get("segreto",""))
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

    def controlla_cloud_una_volta(self) -> None:
        c = self.collegamento
        if not c.get("device_id") or not c.get("segreto"):
            return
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
                return
            risposta = self.trasporto("/sre/device/poll", "POST", {},
                                      c["device_id"], c["segreto"])
            with self.blocco:
                c["ultimo_controllo"] = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
                c["errore"] = None
            self.pubblica_programmi_sara()
            compito = risposta.get("compito")
            if isinstance(compito, dict):
                self._compito_remoto(compito)
        except Exception:
            with self.blocco:
                c["errore"] = "Collegamento Sara non raggiungibile; riprovo da sola."

    def avvia_poll_cloud(self) -> None:
        if self._poll_attivo:
            return
        self._poll_attivo = True
        def ciclo():
            while self._poll_attivo:
                self.controlla_cloud_una_volta()
                time.sleep(INTERVALLO_POLL_SECONDI)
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
        """Voce isolata: qualsiasi errore torna in italiano, mai chiusura app."""
        try:
            testo = ascolta_voce_windows()
        except RuntimeError:
            raise
        except Exception as errore:
            _registra_errore_voce("errore imprevisto voce; S.R.E. resta aperta.", str(errore))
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


def avvia_setup_aggiornamento() -> bool:
    """Avvia l'installer verificato una sola volta, in modo silenzioso.

    Il file viene rinominato prima del lancio: la nuova versione non lo
    riavvia in loop. L'installer chiude la vecchia S.R.E. (CloseApplications)
    e riapre la nuova da solo.
    """
    setup = percorso_setup_aggiornamento()
    if not setup.exists() or setup.stat().st_size < 1024 * 1024:
        return False
    try:
        with setup.open("rb") as f:
            if f.read(2) != b"MZ":
                return False
        applicato = setup.with_name("SRE-Setup-applicato.exe")
        if applicato.exists():
            applicato.replace(setup.with_name("SRE-Setup-applicato-vecchio.exe"))
        setup.replace(applicato)
        bandiere = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "DETACHED_PROCESS", 0))
        subprocess.Popen(
            [str(applicato), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
             "/CLOSEAPPLICATIONS"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, cwd=str(Path.home()),
            env=_ambiente_senza_pyinstaller(), creationflags=bandiere,
            close_fds=True)
        return True
    except OSError:
        return False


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
