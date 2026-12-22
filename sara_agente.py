#!/usr/bin/env python3
"""S.R.E. - Sara Radiance Entity, agente locale personale, versione 0.7.4.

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


VERSIONE = "0.7.4"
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

# Riserva interfaccia incorporata nel codice (0.7.4): se l'estrazione
# temporanea PyInstaller (_MEI...) perde interfaccia.html, l'app parte
# comunque invece di mostrare "Unhandled exception in script".
_INTERFACCIA_RISERVA_B64 = (
    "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"
    "c6gMqA=="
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


def ascolta_voce_windows(timeout_secondi: int = 10) -> str:
    """Una frase col riconoscimento vocale nativo Windows (it-IT), push-to-talk.
    Script PowerShell fisso, nessun input utente, nessun audio salvato."""
    if platform.system() != "Windows":
        raise RuntimeError("Voce nativa disponibile solo su Windows: scrivi il comando.")
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$c = [System.Globalization.CultureInfo]::new('it-IT'); "
        "$r = [System.Speech.Recognition.SpeechRecognitionEngine]::new($c); "
        "$r.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new()); "
        "$r.SetInputToDefaultAudioDevice(); "
        f"$x = $r.Recognize([TimeSpan]::FromSeconds({int(timeout_secondi)})); "
        "if ($null -eq $x) { exit 2 }; [Console]::Out.Write($x.Text)")
    try:
        esito = subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",script],
            capture_output=True, text=True, timeout=timeout_secondi+15,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except (OSError, subprocess.TimeoutExpired) as errore:
        raise RuntimeError("Non riesco ad aprire il microfono Windows. Controlla le cuffie o scrivi il comando.") from errore
    testo=(esito.stdout or "").strip()
    if esito.returncode==2 or not testo:
        raise RuntimeError("Non ho sentito nulla. Tocca «Parla ora» e riprova vicino al microfono.")
    if esito.returncode!=0:
        raise RuntimeError("Riconoscimento vocale Windows italiano non disponibile. Controlla Impostazioni > Ora e lingua > Voce, oppure scrivi il comando.")
    return testo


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
            limite = 90*1024*1024 if info["pacchetto_url"].lower().endswith(".exe") else 10*1024*1024
            with urllib.request.urlopen(richiesta, timeout=120) as risposta:
                pacchetto=risposta.read(limite+1)
            if len(pacchetto) > limite: raise ValueError("Pacchetto troppo grande.")
            if info["pacchetto_url"].lower().endswith(".exe"):
                if not in_exe(): raise RuntimeError("Aggiornamento .exe solo dalla versione .exe installata.")
                if hashlib.sha256(pacchetto).hexdigest() != info["sha256"]:
                    raise ValueError("Hash SHA-256 non corrisponde: aggiornamento rifiutato.")
                if pacchetto[:2] != b"MZ": raise ValueError("Pacchetto non e un eseguibile Windows.")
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
                    risultato = {"testo": ascolta_voce_windows(), **app.istantanea()}
                elif percorso.path == "/api/riattiva":
                    risultato = app.riattiva()
                else:
                    self._invia_json(404, {"errore": "Azione non trovata."})
                    return
                self._invia_json(200, risultato)
            except (RuntimeError, ValueError, OSError) as errore:
                self._invia_json(400, {"errore": str(errore)})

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
    # Ripiego browser/sviluppo: nessun WebView2 da rilasciare.
    os._exit(42 if RIAVVIO_RICHIESTO.is_set() else 0)

def applica_aggiornamento_pendente_exe() -> bool:
    """All'avvio exe: se Marco ha chiuso a mano dopo Aggiorna, applica lo swap.

    SRE-nuova.exe esiste solo dopo download con hash verificato dal clic
    Aggiorna. Sostituisce SRE.exe, conserva SRE-precedente.exe e riparte.
    True se ha rilanciato la nuova versione (il chiamante deve uscire).
    """
    if not in_exe() or os.environ.get("SRE_SWAP_FATTO") == "1":
        return False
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
        webview.start(icon=str(icona) if icona.exists() else None)
        return True
    except Exception:
        return False

def main() -> int:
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
