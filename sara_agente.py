#!/usr/bin/env python3
"""S.R.E. - Sara Radiance Entity, agente locale personale, versione 0.9.15.

Interfaccia HTML/CSS/JS locale sull'immagine calda approvata da Marco,
servita solo su 127.0.0.1 da Python standard library. I valori veri e
i controlli reali sono sovrapposti all'immagine e coprono i valori di
esempio dell'anteprima. Protezioni:
- controllo completo supervisionato (0.8.0): sessione temporanea a livelli, finestre, mouse/tastiera, file autorizzati;
- due sorgenti compiti parallele (0.9.0): Cloudflare cimice-cloud e Telefono ponte configurato da Marco nei Permessi;
  ogni compito ricorda la sua sorgente e il risultato torna solo da lì; STOP ferma entrambe;
- interfaccia solo loopback con token; rete in uscita solo verso cimice-cloud e verso il ponte scelto da Marco;
- nessun comando shell;
- file solo nella cartella autorizzata, cancellazione solo nel Cestino, nessuna sovrascrittura silenziosa;
- ogni compito richiede approvazione esplicita, tranne Aiutante locale (0.9.13,
  envelope Ponte reale validato in 0.9.14): interruttore persistente in
  Permessi, default spento, solo via Telefono ponte, Ollama solo
  loopback/modello fisso, STOP blocca tutto;
- 0.9.15: finestra dialogo Aiutante locale tipo CMD in processo
  separato, sola lettura: Marco vede prompt e risposta in diretta,
  stato solo in memoria, interruttore Permessi default acceso per
  nasconderla nei compiti privati;
- pulsante STOP che blocca le azioni;
- voce push-to-talk offline Vosk italiano: microfono solo dopo clic, una frase, nessun audio salvato.
- Mini Sara 0.9.5/0.9.6: col Livello 3 la finestra principale si riduce a
  icona e l'avatar vero di Sara a corpo intero resta sempre in primo piano,
  col fumetto che racconta azioni, approvazioni, STOP ed errori. Dal 0.9.6
  Mini vive in un processo separato: non puo bloccare S.R.E. ne le azioni.
- 0.9.12: interruttore foto schermo grande e stabile: la scelta di Marco
  sopravvive al polling che ridisegna il cassetto; a sessione avviata la
  scelta si azzera, cosi ogni nuova sessione richiede un si esplicito.
- 0.9.10: Mini Sara animata vera approvata da Marco in anteprima:
  fotogrammi reali riposo/saluta/lavoro/finito, trasparenza, niente
  sfondo colorato, niente elementi facciali sovrapposti.
- 0.9.9: con Mini Sara attiva l'approvazione resta solo nel suo fumetto
  (Approva/Rifiuta): la finestra principale NON viene aperta ne portata
  davanti; solo suono e lampeggio discreto in taskbar. Senza Mini attiva
  resta il fallback: finestra principale davanti come prima.
"""

from __future__ import annotations

import base64
import hashlib
import io
import ipaddress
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

from dialogo_aiutante import (TITOLO_FINESTRA_DIALOGO,
                               esegui_dialogo_aiutante)
from mini_sara import (AVATAR_MINI_SARA_BASE64, AVATAR_MINI_SARA_PNG_BASE64,
                       PAGINA_MINI_SARA, esegui_overlay_mini_sara)


VERSIONE = "0.9.15"
NOME_APP = "S.R.E. — Sara Radiance Entity"
FRASE_APP = "Una luce che collega, non comanda."
MAX_ELEMENTI_CARTELLA = 500
HOST_LOCALE = "127.0.0.1"
URL_CLOUD = "https://cimice-cloud.macanitho.workers.dev"  # solo postino compiti Sara
# Aggiornamenti: GitHub Releases, repo pubblico senza segreti, niente Actions.
URL_MANIFEST_GITHUB = "https://github.com/smollox86x/sre-releases/releases/latest/download/manifest.json"
PREFISSO_PACCHETTO_GITHUB = "https://github.com/smollox86x/sre-releases/releases/download/"
TIPI_COMPITO_SARA = {"stato_pc", "elenco_cartella", "apri_programma", "screenshot", "controllo_pc", "aiutante_locale"}
# Aiutante locale (0.9.13): Ollama solo dentro il Vapex, modello fisso.
URL_OLLAMA_LOCALE = "http://127.0.0.1:11434/api/generate"
MODELLO_AIUTANTE_LOCALE = "aiutante-sara"
# 0.9.14: envelope reale restituito dal Telefono ponte. I campi tecnici
# sono ammessi solo con i valori inerti validati sotto; prompt resta l'unico
# contenuto passato a Ollama e testo viene ignorato.
CAMPI_AIUTANTE_LOCALE = {
    "id", "tipo", "scade_il", "prompt", "titolo", "azioni",
    "screenshot_verifica", "destinatario", "testo", "parametri",
    "screenshot", "creatoIl", "scadenzaIl", "consegnatoIl", "completato",
}
MAX_TESTO_ENVELOPE_AIUTANTE_CARATTERI = 500
MAX_PROMPT_AIUTANTE_CARATTERI = 8000
MAX_RISPOSTA_AIUTANTE_CARATTERI = 12000
MAX_RISPOSTA_OLLAMA_BYTE = 262144
TIMEOUT_OLLAMA_SECONDI = 180
INTERVALLO_POLL_SECONDI = 15
INTERVALLO_POLL_MAX_SECONDI = 300  # backoff su errore/429 Cloudflare
# Telefono ponte (0.9.0): seconda sorgente parallela, poll frequente in
# rete locale/tunnel con backoff proprio; non tocca il ritmo Cloudflare.
INTERVALLO_POLL_PONTE_SECONDI = 2  # 0.9.2: da 5 a 2 s, latenza ponte quasi azzerata
INTERVALLO_POLL_PONTE_MAX_SECONDI = 120  # backoff su errore/429 ponte
PERCORSO_PONTE_COMPITI = "/compiti?destinatario=vapex"
PERCORSO_PONTE_RISULTATI = "/risultati"
RINNOVO_PROGRAMMI_SECONDI = 12 * 3600  # ripubblica programmi al massimo ogni 12 ore
FINESTRA_APP = None  # finestra pywebview attiva, per riportarla in primo piano
# Mini Sara 0.9.6: NESSUNA seconda finestra WebView2 nel processo GUI
# (0.9.5: finestra principale "not responding" sul Vapex). Overlay in
# processo separato, terminabile, che legge lo stato via HTTP loopback.
PROCESSO_MINI_SARA = None
BLOCCO_PROCESSO_MINI_SARA = threading.Lock()
INDIRIZZO_MINI_SARA = [None]  # URL /api/mini-sara con token, solo loopback
# Finestra dialogo Aiutante 0.9.15: processo separato sola lettura,
# stato dialogo solo memoria, endpoint loopback con stesso token.
PROCESSO_DIALOGO_AIUTANTE = None
BLOCCO_PROCESSO_DIALOGO_AIUTANTE = threading.Lock()
INDIRIZZO_DIALOGO_AIUTANTE = [None]
MINI_SARA_RIPROVA_DOPO = [0.0]  # cooldown fallback: niente loop di riavvii
POSIZIONE_MINI_SARA = [None, None]  # x, y correnti overlay, per trascinarla
RICHIESTA_POSIZIONE_MINI_SARA = {"x": 0, "y": 0, "seq": 0}
LARGHEZZA_SCHERMO = [0]
POSIZIONE_MINI_PRIMA_APPROVAZIONE = [None, None]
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
    # Trasporto da cui è arrivato il compito ("locale", "cloudflare" o
    # "ponte"): il risultato torna solo alla stessa sorgente.
    sorgente: str = "locale"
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


_ultimi_tempi_cpu = None

def _percento_cpu() -> Optional[float]:
    """CPU vera: delta tempi sistema Windows, ripiego load average."""
    global _ultimi_tempi_cpu
    if sys.platform == "win32":
        try:
            import ctypes
            class FileTime(ctypes.Structure):
                _fields_ = [("basso", ctypes.c_ulong), ("alto", ctypes.c_ulong)]
            idle, kernel, user = FileTime(), FileTime(), FileTime()
            if ctypes.windll.kernel32.GetSystemTimes(
                    ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                def valore(ft): return (ft.alto << 32) | ft.basso
                ora = (valore(idle), valore(kernel), valore(user))
                precedente, _ultimi_tempi_cpu = _ultimi_tempi_cpu, ora
                if precedente:
                    totale = (ora[1]-precedente[1]) + (ora[2]-precedente[2])
                    libero = ora[0]-precedente[0]
                    if totale > 0:
                        return round(max(0.0, min(100.0, (1-libero/totale)*100)), 1)
                return None
        except Exception:
            return None
    try:
        carico = os.getloadavg()[0]
        return round(max(0.0, min(100.0, carico/max(os.cpu_count() or 1,1)*100)), 1)
    except Exception:
        return None

def metriche_hud() -> dict:
    """Indicatori barra inferiore: solo dati veri letti ora."""
    disco = shutil.disk_usage(Path.home().anchor or Path.home())
    totale, disponibile = _memoria_windows()
    if totale is None:
        try:
            info = {}
            for riga in Path("/proc/meminfo").read_text().splitlines():
                parti = riga.split(":")
                if len(parti) == 2:
                    info[parti[0]] = int(parti[1].split()[0]) * 1024
            totale = info.get("MemTotal"); disponibile = info.get("MemAvailable")
        except Exception:
            pass
    ram_percento = None; ram_testo = "—"
    if totale and disponibile is not None:
        usata = totale - disponibile
        ram_percento = round(usata/totale*100, 1)
        ram_testo = f"{formatta_byte(usata)} / {formatta_byte(totale)}"
    return {
        "cpu_percento": _percento_cpu(),
        "ram_percento": ram_percento,
        "ram_testo": ram_testo,
        "disco_libero": formatta_byte(disco.free),
        "disco_percento_usato": round(disco.used/disco.total*100, 1) if disco.total else None,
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


# --- Telefono ponte (0.9.0): sorgente parallela a Cloudflare ---
def _host_privato(host: str) -> bool:
    """True per rete locale/privata: LAN, loopback, Tailscale (100.64/10, .ts.net), .local."""
    host = host.strip().lower().rstrip(".")
    if host in ("localhost",) or host.endswith(".local") or host.endswith(".ts.net"):
        return True
    try:
        indirizzo = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(indirizzo.is_private or indirizzo.is_loopback
                or indirizzo.is_link_local
                or indirizzo in ipaddress.ip_network("100.64.0.0/10"))


def valida_ponte_url(testo: str) -> str:
    """Normalizza l'indirizzo del Telefono ponte scelto da Marco.

    Accetta anche "192.168.1.50:8765" senza schema: http solo su rete
    privata (LAN/Tailscale), https per indirizzi pubblici/tunnel. Niente
    credenziali, query o frammenti nell'URL: il token viaggia solo
    nell'intestazione Authorization, mai nell'indirizzo.
    """
    pulito = str(testo or "").strip()
    if not pulito:
        raise ValueError("Inserisci l'indirizzo del Telefono ponte.")
    if any(carattere.isspace() for carattere in pulito) or "\\" in pulito:
        raise ValueError("Indirizzo ponte non valido: niente spazi.")
    if "://" not in pulito:
        host_grezzo = pulito.split("/", 1)[0]
        host = host_grezzo.rsplit("@", 1)[-1].split(":")[0].strip("[]")
        pulito = ("http://" if _host_privato(host) else "https://") + pulito
    parti = urlparse(pulito)
    if parti.scheme not in ("http", "https") or not parti.hostname:
        raise ValueError("Indirizzo ponte non valido: usa l'indirizzo del telefono, per esempio 192.168.1.50:8765.")
    if parti.username or parti.password or parti.query or parti.fragment:
        raise ValueError("Indirizzo ponte non valido: niente password, punti interrogativi o # nell'indirizzo.")
    try:
        porta = parti.port
    except ValueError:
        raise ValueError("Porta ponte non valida.") from None
    if parti.scheme == "http" and not _host_privato(parti.hostname):
        raise ValueError("Indirizzo ponte pubblico senza https: per sicurezza il token non viaggia in chiaro su Internet. Usa la rete privata del telefono o un indirizzo https.")
    host = parti.hostname.lower()
    netloc = f"[{host}]" if ":" in host else host
    if porta:
        netloc += f":{porta}"
    percorso = parti.path.rstrip("/")
    if ".." in percorso.split("/"):
        raise ValueError("Indirizzo ponte non valido.")
    return f"{parti.scheme}://{netloc}{percorso}"


def richiesta_ponte(url_base: str, token: str, percorso: str,
                    metodo: str = "GET", dati: Optional[dict] = None):
    """Rete verso il solo Telefono ponte configurato da Marco.

    Solo due endpoint fissi: GET /compiti?destinatario=vapex e
    POST /risultati. Token solo in Authorization: Bearer (e X-Ponte-Token).
    """
    if percorso not in (PERCORSO_PONTE_COMPITI, PERCORSO_PONTE_RISULTATI):
        raise ValueError("Percorso ponte non consentito.")
    base = valida_ponte_url(url_base)
    token = str(token or "").strip()
    if not token or any(carattere.isspace() for carattere in token):
        raise ValueError("Token ponte mancante o non valido.")
    corpo = json.dumps(dati or {}).encode("utf-8") if metodo == "POST" else None
    richiesta = urllib.request.Request(base + percorso, data=corpo, method=metodo)
    richiesta.add_header("Content-Type", "application/json")
    richiesta.add_header("User-Agent", f"SRE/{VERSIONE}")
    richiesta.add_header("Authorization", f"Bearer {token}")
    richiesta.add_header("X-Ponte-Token", token)
    with urllib.request.urlopen(richiesta, timeout=10) as risposta:
        grezzo = risposta.read(1048577)
    if len(grezzo) > 1048576:
        raise ValueError("Risposta ponte troppo grande.")
    return json.loads(grezzo.decode("utf-8") or "{}")


class _NessunRedirectOllama(urllib.request.HTTPRedirectHandler):
    """Ollama è loopback: un redirect non deve portare fuori dal PC."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def chiama_aiutante_ollama(prompt: str) -> dict:
    """Chiama solo Ollama su 127.0.0.1, modello fisso, niente tool/file/rete.

    Ritorna {"risposta": str, "modello": str, "troncata": bool}.
    Solleva RuntimeError con messaggio italiano chiaro.
    """
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Prompt Aiutante locale vuoto o non valido.")
    if len(prompt) > MAX_PROMPT_AIUTANTE_CARATTERI:
        raise ValueError(
            f"Prompt Aiutante locale troppo lungo: massimo "
            f"{MAX_PROMPT_AIUTANTE_CARATTERI} caratteri.")
    corpo = json.dumps({
        "model": MODELLO_AIUTANTE_LOCALE,
        "prompt": prompt,
        "stream": False,
    }).encode("utf-8")
    richiesta = urllib.request.Request(
        URL_OLLAMA_LOCALE, data=corpo, method="POST")
    richiesta.add_header("Content-Type", "application/json")
    richiesta.add_header("User-Agent", f"SRE/{VERSIONE}")
    apritore = urllib.request.build_opener(_NessunRedirectOllama())
    try:
        with apritore.open(richiesta, timeout=TIMEOUT_OLLAMA_SECONDI) as risposta:
            grezzo = risposta.read(MAX_RISPOSTA_OLLAMA_BYTE + 1)
    except urllib.error.HTTPError as errore:
        dettaglio = ""
        try:
            dettaglio = errore.read(4096).decode("utf-8", "replace").lower()
        except Exception:
            pass
        if errore.code == 404 or "not found" in dettaglio or "model" in dettaglio:
            raise RuntimeError(
                "Modello aiutante-sara non trovato in Ollama: controlla che sia "
                "stato creato sul Vapex.") from errore
        raise RuntimeError(
            f"Ollama locale ha risposto con errore HTTP {errore.code}.") from errore
    except (urllib.error.URLError, TimeoutError, OSError) as errore:
        raise RuntimeError(
            "Ollama locale non raggiungibile sul Vapex: controlla che Ollama "
            "sia acceso, poi riprova.") from errore
    if len(grezzo) > MAX_RISPOSTA_OLLAMA_BYTE:
        raise RuntimeError("Risposta Ollama troppo grande: compito interrotto.")
    try:
        dati = json.loads(grezzo.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError) as errore:
        raise RuntimeError("Risposta Ollama non valida.") from errore
    risposta = dati.get("response") if isinstance(dati, dict) else None
    if not isinstance(risposta, str) or not risposta.strip():
        raise RuntimeError("Ollama non ha restituito una risposta valida.")
    troncata = len(risposta) > MAX_RISPOSTA_AIUTANTE_CARATTERI
    return {
        "risposta": risposta[:MAX_RISPOSTA_AIUTANTE_CARATTERI],
        "modello": MODELLO_AIUTANTE_LOCALE,
        "troncata": troncata,
    }


def valida_envelope_aiutante_locale(dati: dict) -> Optional[str]:
    """Valida l'envelope reale del Ponte per aiutante_locale.

    Ritorna None se valido, altrimenti il messaggio d'errore. I campi
    tecnici aggiunti dal Ponte sono tollerati solo inerti: nessuna azione,
    nessuno screenshot, nessun parametro e nessun campo libero. In
    particolare model/modello/url/tool/tools/file/percorso restano rifiutati
    come qualsiasi altro extra. Il campo testo è solo compatibilità col
    Ponte e non viene mai usato come prompt.
    """
    if set(dati) - CAMPI_AIUTANTE_LOCALE:
        return ("Formato Aiutante locale non valido: campi non ammessi "
                "nell'envelope del Telefono ponte.")
    if "azioni" in dati and dati["azioni"] != []:
        return ("Formato Aiutante locale non valido: azioni deve essere "
                "una lista vuota.")
    for campo in ("screenshot_verifica", "screenshot", "completato"):
        if campo in dati and dati[campo] is not False:
            return (f"Formato Aiutante locale non valido: {campo} deve "
                    "essere false.")
    if "destinatario" in dati and dati["destinatario"] != "vapex":
        return ("Formato Aiutante locale non valido: destinatario deve "
                "essere vapex.")
    if "parametri" in dati and dati["parametri"] != {}:
        return ("Formato Aiutante locale non valido: parametri deve "
                "essere un oggetto vuoto.")
    if "testo" in dati and (
            not isinstance(dati["testo"], str)
            or len(dati["testo"]) > MAX_TESTO_ENVELOPE_AIUTANTE_CARATTERI):
        return ("Formato Aiutante locale non valido: testo deve essere "
                f"una stringa di massimo "
                f"{MAX_TESTO_ENVELOPE_AIUTANTE_CARATTERI} caratteri.")
    for campo in ("creatoIl", "scadenzaIl", "consegnatoIl"):
        if campo not in dati or dati[campo] is None:
            continue
        valore = dati[campo]
        if isinstance(valore, bool) or not isinstance(valore, (int, float)) \
                or valore != valore \
                or valore in (float("inf"), float("-inf")):
            return (f"Formato Aiutante locale non valido: {campo} deve "
                    "essere un numero o null.")
    return None


def _estrai_compiti_ponte(risposta) -> list[dict]:
    """Formati accettati dal ponte: {"compiti": [...]}, {"compito": {...}},
    lista diretta o singolo compito. Il resto viene ignorato."""
    if isinstance(risposta, list):
        return [voce for voce in risposta if isinstance(voce, dict)]
    if isinstance(risposta, dict):
        if isinstance(risposta.get("compiti"), list):
            return [voce for voce in risposta["compiti"] if isinstance(voce, dict)]
        if isinstance(risposta.get("compito"), dict):
            return [risposta["compito"]]
        if risposta.get("id") and risposta.get("tipo"):
            return [risposta]
    return []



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
                "attiva controllo completo", "disattiva controllo",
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

# --- Tasto globale push-to-talk (0.8.0) ---
# Predefinita scelta da Marco Ctrl+Alt+S: niente tasti singoli
# che rubano scrittura. Configurabile; se Windows la rifiuta (conflitto con
# altra app) S.R.E. lo dice e Marco ne sceglie un'altra.
TASTO_GLOBALE_PREDEFINITO = "ctrl+alt+s"
_MODIFICATORI_HOTKEY = {"ctrl": 0x0002, "alt": 0x0001, "shift": 0x0004, "win": 0x0008}
_TASTI_HOTKEY = {"spazio": 0x20, **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
                 **{f"f{i}": 0x6F + i for i in range(1, 13)}}

def valida_tasto_globale(combinazione: str) -> tuple[str, int, int]:
    parti = [x.strip().lower() for x in str(combinazione).split("+") if x.strip()]
    if len(parti) < 2 or len(parti) > 4:
        raise ValueError("Combinazione non valida: servono almeno un modificatore e un tasto, es. Ctrl+Alt+Spazio.")
    modificatori, tasto = parti[:-1], parti[-1]
    if any(m not in _MODIFICATORI_HOTKEY for m in modificatori) or len(set(modificatori)) != len(modificatori):
        raise ValueError("Modificatori validi: Ctrl, Alt, Shift, Win.")
    if tasto not in _TASTI_HOTKEY:
        raise ValueError("Tasto finale valido: Spazio, una lettera, un numero o F1-F12.")
    if modificatori == ["shift"]:
        raise ValueError("Solo Shift ruberebbe la scrittura: aggiungi Ctrl o Alt.")
    maschera = 0
    for m in modificatori:
        maschera |= _MODIFICATORI_HOTKEY[m]
    return "+".join(modificatori + [tasto]), maschera, _TASTI_HOTKEY[tasto]

def etichetta_tasto_globale(combinazione: str) -> str:
    nomi = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win", "spazio": "Spazio"}
    return "+".join(nomi.get(x, x.upper()) for x in combinazione.split("+"))


def ascolta_voce_vosk(timeout_secondi: int = 15, annulla=None) -> str:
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
            if annulla is not None and annulla.is_set():
                break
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


# --- Controllo completo supervisionato (0.8.0) ---
# Marco ha approvato pieno controllo anche dentro le app. Resta strutturato:
# niente shell libera, sessione temporanea a livelli attivata localmente,
# STOP immediato, registro, conferma separata per azioni sensibili.
LIVELLI_AZIONE_CONTROLLO = {
    "elenca_finestre": 1, "finestra_primo_piano": 1, "finestra_minimizza": 1,
    "finestra_massimizza": 1, "finestra_ripristina": 1, "finestra_sposta": 1,
    "finestra_ridimensiona": 1, "finestra_aggancia": 1, "finestra_chiudi": 1,
    "apri_programma": 1,
    "mouse_muovi": 2, "mouse_clic": 2, "mouse_doppio_clic": 2,
    "mouse_clic_destro": 2, "mouse_scorri": 2, "mouse_trascina": 2,
    "scrivi_testo": 2, "tasto": 2, "scorciatoia": 2, "attesa": 2,
    "screenshot_verifica": 2,
    "file_cerca": 3, "file_apri": 3, "file_copia": 3, "file_sposta": 3,
    "file_rinomina": 3, "file_crea_cartella": 3, "file_cestina": 3,
}
MAX_AZIONI_PIANO = 60
PAROLE_SENSIBILI = (
    "invia", "manda", "elimina", "cancella", "installa", "paga", "pagamento",
    "acquista", "compra", "password", "codice di verifica", "otp", "accedi",
    "autorizza", "uac", "formatta", "svuota cestino", "disinstalla",
)
TASTI_CONSENTITI = {
    "invio": 0x0D, "esc": 0x1B, "tab": 0x09, "spazio": 0x20,
    "backspace": 0x08, "canc": 0x2E, "su": 0x26, "giu": 0x28,
    "sinistra": 0x25, "destra": 0x27, "inizio": 0x24, "fine": 0x23,
    "pag_su": 0x21, "pag_giu": 0x22, "f5": 0x74,
}
SCORCIATOIE_CONSENTITE = {
    "ctrl+c", "ctrl+v", "ctrl+x", "ctrl+z", "ctrl+y", "ctrl+a", "ctrl+s",
    "ctrl+f", "ctrl+t", "ctrl+w", "ctrl+tab", "ctrl+shift+tab",
    "alt+tab", "win+d", "win+e", "win+l",
}

def _testo_sensibile(testo: str) -> bool:
    basso = " " + re.sub(r"[^a-z0-9 ]", " ", str(testo).lower()) + " "
    return any(f" {parola} " in basso or parola in basso for parola in PAROLE_SENSIBILI)

def valida_piano_controllo(azioni, programmi_id=(), cartella_autorizzata=None) -> tuple[list[dict], int, list[str]]:
    """Valida un piano strutturato Sara. Ritorna (azioni, livello, motivi_conferma).

    Nessun percorso libero: programmi solo per id consentito, file solo
    relativi alla cartella autorizzata da Marco. Le azioni sensibili non
    sono vietate in assoluto: richiedono conferma separata di Marco.
    """
    if not isinstance(azioni, list) or not azioni or len(azioni) > MAX_AZIONI_PIANO:
        raise ValueError(f"Piano controllo non valido: servono da 1 a {MAX_AZIONI_PIANO} azioni.")
    pulite, livello, motivi = [], 0, []
    for grezza in azioni:
        if not isinstance(grezza, dict):
            raise ValueError("Azione controllo non valida.")
        tipo = str(grezza.get("tipo", ""))
        if tipo not in LIVELLI_AZIONE_CONTROLLO:
            raise ValueError(f"Azione controllo non consentita: {tipo or 'vuota'}.")
        azione = {"tipo": tipo}
        livello = max(livello, LIVELLI_AZIONE_CONTROLLO[tipo])
        etichetta = str(grezza.get("etichetta", ""))[:120]
        if etichetta:
            azione["etichetta"] = etichetta
        if grezza.get("conferma_richiesta") is True:
            motivi.append(etichetta or tipo)
        if etichetta and _testo_sensibile(etichetta):
            motivi.append(f"azione sensibile: {etichetta}")
        if tipo.startswith("finestra_") and tipo != "finestra_chiudi" or tipo == "finestra_chiudi":
            titolo = str(grezza.get("titolo", ""))[:160].strip()
            if not titolo:
                raise ValueError("Per le finestre serve il titolo (o parte del titolo).")
            azione["titolo"] = titolo
        if tipo in ("finestra_sposta", "finestra_ridimensiona"):
            for campo in ("x", "y", "larghezza", "altezza"):
                if campo in grezza:
                    valore = int(grezza[campo])
                    if not -10000 <= valore <= 10000:
                        raise ValueError("Coordinate finestra fuori intervallo.")
                    azione[campo] = valore
        if tipo == "finestra_aggancia":
            lato = str(grezza.get("lato", ""))
            if lato not in ("sinistra", "destra", "centro", "pieno"):
                raise ValueError("Aggancio finestra: lato non valido.")
            azione["lato"] = lato
        if tipo == "finestra_chiudi":
            motivi.append("chiusura finestra (può chiedere di salvare)")
        if tipo == "apri_programma":
            pid = str(grezza.get("programma_id", ""))
            if pid not in set(programmi_id):
                raise ValueError("Programma non presente nell'elenco consentito da Marco.")
            azione["programma_id"] = pid
        if tipo.startswith("mouse_"):
            for campo in ("x_percento", "y_percento", "x2_percento", "y2_percento"):
                if campo in grezza:
                    valore = float(grezza[campo])
                    if not 0 <= valore <= 100:
                        raise ValueError("Coordinate mouse: percentuali 0-100.")
                    azione[campo] = valore
            if tipo != "mouse_scorri" and ("x_percento" not in azione or "y_percento" not in azione):
                raise ValueError("Azione mouse senza coordinate percentuali.")
            if tipo == "mouse_trascina" and ("x2_percento" not in azione or "y2_percento" not in azione):
                raise ValueError("Trascinamento senza punto di arrivo.")
            if tipo == "mouse_scorri":
                azione["righe"] = max(-30, min(30, int(grezza.get("righe", -5))))
        if tipo == "scrivi_testo":
            testo = str(grezza.get("testo", ""))
            if not testo or len(testo) > 2000:
                raise ValueError("Testo da scrivere vuoto o troppo lungo (max 2000).")
            if _testo_sensibile(str(grezza.get("scopo", ""))):
                raise ValueError("S.R.E. non scrive password, codici o dati di pagamento.")
            azione["testo"] = testo
        if tipo == "tasto":
            tasto = str(grezza.get("tasto", "")).lower()
            if tasto not in TASTI_CONSENTITI:
                raise ValueError(f"Tasto non consentito: {tasto}.")
            azione["tasto"] = tasto
            if tasto == "invio" and _testo_sensibile(str(grezza.get("scopo", "")) + " " + etichetta):
                motivi.append("invio/conferma con tasto Invio")
        if tipo == "scorciatoia":
            combo = str(grezza.get("combinazione", "")).lower().replace(" ", "")
            if combo not in SCORCIATOIE_CONSENTITE:
                raise ValueError(f"Scorciatoia non consentita: {combo}.")
            azione["combinazione"] = combo
            if combo in ("ctrl+w", "win+l"):
                motivi.append(f"scorciatoia {combo}")
        if tipo == "attesa":
            azione["millisecondi"] = max(100, min(10000, int(grezza.get("millisecondi", 500))))
        if tipo.startswith("file_"):
            if not cartella_autorizzata:
                raise ValueError("Nessuna cartella autorizzata per i file: sceglila nei Permessi.")
            for campo in ("percorso", "destinazione", "nuovo_nome", "cerca"):
                if campo in grezza:
                    valore = str(grezza[campo])[:300].strip()
                    if campo in ("percorso", "destinazione"):
                        if Path(valore).is_absolute() or ".." in Path(valore).parts:
                            raise ValueError("File: solo percorsi relativi dentro la cartella autorizzata.")
                    if campo == "nuovo_nome" and ("/" in valore or "\\" in valore or valore in ("", ".", "..")):
                        raise ValueError("Nuovo nome file non valido.")
                    azione[campo] = valore
            if tipo in ("file_apri", "file_copia", "file_sposta", "file_rinomina", "file_cestina") and not azione.get("percorso"):
                raise ValueError("Azione file senza percorso.")
            if tipo in ("file_copia", "file_sposta") and not azione.get("destinazione"):
                raise ValueError("Copia/spostamento senza destinazione.")
            if tipo == "file_rinomina" and not azione.get("nuovo_nome"):
                raise ValueError("Rinomina senza nuovo nome.")
            if tipo == "file_crea_cartella" and not azione.get("percorso"):
                raise ValueError("Creazione cartella senza percorso.")
            if tipo in ("file_sposta", "file_cestina"):
                motivi.append("spostamento/cestinazione file")
        pulite.append(azione)
    return pulite, livello, sorted(set(motivi))

def descrivi_piano_controllo(azioni: list[dict]) -> str:
    righe = []
    for i, a in enumerate(azioni, 1):
        dettaglio = a.get("etichetta") or a.get("titolo") or a.get("percorso") or a.get("tasto") or a.get("combinazione") or ""
        if a["tipo"] == "scrivi_testo":
            dettaglio = f"testo di {len(a['testo'])} caratteri (contenuto non registrato)"
        righe.append(f"{i}. {a['tipo'].replace('_', ' ')}" + (f" — {dettaglio}" if dettaglio else ""))
    return "\n".join(righe)

def didascalia_mini_sara(azione: dict, numero: int = 0, totale: int = 0) -> str:
    """Fumetto Mini Sara per un'azione reale, senza contenuti sensibili.

    Mai il testo scritto, mai percorsi completi: solo cosa sta facendo
    Sara in parole semplici, con etichetta se presente e non sensibile.
    """
    tipo = str(azione.get("tipo", ""))
    etichetta = str(azione.get("etichetta", "")).strip()
    if etichetta and _testo_sensibile(etichetta):
        etichetta = ""
    titolo = str(azione.get("titolo", "")).strip()
    prefisso = f"Passo {numero} di {totale}: " if numero and totale else ""
    if tipo == "scrivi_testo":
        return prefisso + "sto scrivendo per te, Marco."
    if tipo == "apri_programma":
        return prefisso + (f"sto aprendo {etichetta}." if etichetta else "sto aprendo il programma scelto.")
    if tipo == "elenca_finestre":
        return prefisso + "guardo quali finestre sono aperte."
    if tipo.startswith("finestra_"):
        verbi = {"finestra_primo_piano": "porto davanti", "finestra_minimizza": "riduco a icona",
                 "finestra_massimizza": "ingrandisco", "finestra_ripristina": "ripristino",
                 "finestra_sposta": "sposto", "finestra_ridimensiona": "ridimensiono",
                 "finestra_aggancia": "sistemo", "finestra_chiudi": "chiudo"}
        verbo = verbi.get(tipo, "sistemo")
        return prefisso + (f"{verbo} la finestra {titolo}." if titolo else f"{verbo} la finestra.")
    if tipo in ("mouse_clic", "mouse_doppio_clic", "mouse_clic_destro"):
        return prefisso + (f"clicco: {etichetta}." if etichetta else "clicco qui, Marco.")
    if tipo == "mouse_muovi":
        return prefisso + "sposto il mouse."
    if tipo == "mouse_trascina":
        return prefisso + (f"trascino: {etichetta}." if etichetta else "sto trascinando.")
    if tipo == "mouse_scorri":
        return prefisso + "scorro la pagina."
    if tipo == "tasto":
        return prefisso + f"premo il tasto {azione.get('tasto', '')}."
    if tipo == "scorciatoia":
        return prefisso + "uso una scorciatoia da tastiera."
    if tipo == "attesa":
        return prefisso + "aspetto un attimo che l'app sia pronta."
    if tipo == "screenshot_verifica":
        return prefisso + "controllo lo schermo per verificare."
    if tipo.startswith("file_"):
        verbi = {"file_cerca": "cerco il file nella cartella autorizzata.",
                 "file_apri": "apro il file scelto.", "file_copia": "copio il file.",
                 "file_sposta": "sposto il file.", "file_rinomina": "rinomino il file.",
                 "file_crea_cartella": "creo la cartella.", "file_cestina": "sposto nel Cestino, recuperabile."}
        return prefisso + verbi.get(tipo, "lavoro sui file autorizzati.")
    return prefisso + (f"sto facendo: {etichetta}." if etichetta else "sto lavorando per te, Marco.")


class EsecutoreControlloWindows:
    """Esegue azioni validate via Win32 ctypes. STOP controllato a ogni passo."""

    def __init__(self, fermato: Callable[[], bool], programmi: list[dict],
                 cartella_autorizzata: Optional[str], registra: Callable[[str], None]):
        self.fermato = fermato
        self.programmi = {p["id"]: p for p in programmi}
        self.cartella = Path(cartella_autorizzata) if cartella_autorizzata else None
        self.registra = registra
        self.ultima_operazione_file: Optional[dict] = None
        if sys.platform != "win32":
            raise RuntimeError("Controllo completo disponibile solo sul Vapex Windows.")
        import ctypes
        from ctypes import wintypes
        self.ctypes, self.wintypes = ctypes, wintypes
        self.user32 = ctypes.windll.user32
        try:
            self.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            pass

    def _controlla_stop(self):
        if self.fermato():
            raise RuntimeError("STOP: controllo interrotto subito.")

    def _finestre(self) -> list[dict]:
        ctypes, wintypes, user32 = self.ctypes, self.wintypes, self.user32
        trovate = []
        tipo_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visita(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                lunghezza = user32.GetWindowTextLengthW(hwnd)
                if lunghezza > 0:
                    buffer = ctypes.create_unicode_buffer(lunghezza + 1)
                    user32.GetWindowTextW(hwnd, buffer, lunghezza + 1)
                    class RECT(ctypes.Structure):
                        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                                    ("right", wintypes.LONG), ("bottom", wintypes.LONG)]
                    rett = RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(rett))
                    trovate.append({"hwnd": int(hwnd), "titolo": buffer.value,
                                    "x": rett.left, "y": rett.top,
                                    "larghezza": rett.right - rett.left,
                                    "altezza": rett.bottom - rett.top,
                                    "attiva": int(hwnd) == int(user32.GetForegroundWindow() or 0)})
            return True
        user32.EnumWindows(tipo_callback(visita), 0)
        return trovate[:60]

    def _trova_finestra(self, titolo: str) -> dict:
        cercato = titolo.casefold()
        candidate = [f for f in self._finestre() if cercato in f["titolo"].casefold()]
        if not candidate:
            raise RuntimeError(f"Finestra non trovata: {titolo}.")
        return candidate[0]

    def _area_lavoro(self) -> tuple[int, int, int, int]:
        ctypes, wintypes = self.ctypes, self.wintypes
        class RECT(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                        ("right", wintypes.LONG), ("bottom", wintypes.LONG)]
        rett = RECT()
        if self.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rett), 0):
            return rett.left, rett.top, rett.right - rett.left, rett.bottom - rett.top
        return 0, 0, self.user32.GetSystemMetrics(0), self.user32.GetSystemMetrics(1)

    def _schermo_virtuale(self) -> tuple[int, int, int, int]:
        u = self.user32
        return u.GetSystemMetrics(76), u.GetSystemMetrics(77), u.GetSystemMetrics(78), u.GetSystemMetrics(79)

    def _punto(self, azione, prefisso=""):
        x0, y0, larghezza, altezza = self._schermo_virtuale()
        return (int(x0 + larghezza * azione[prefisso + "x_percento"] / 100),
                int(y0 + altezza * azione[prefisso + "y_percento"] / 100))

    def _classi_input(self):
        """Strutture INPUT Win32 complete.

        SendInput richiede cbSize = sizeof(INPUT) nativo: l'unione deve
        contenere MOUSEINPUT (il membro piu grande), anche per la tastiera.
        Con la sola KEYBDINPUT la struttura risultava piu corta e Windows
        rifiutava l'input tastiera sul Vapex (0.8.0).
        """
        ctypes, wintypes = self.ctypes, self.wintypes
        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                        ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]
        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]
        class INPUT(ctypes.Structure):
            class _U(ctypes.Union):
                _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]
        return MOUSEINPUT, KEYBDINPUT, INPUT

    def _input_mouse(self, x, y, flag, dati=0):
        ctypes = self.ctypes
        x0, y0, larghezza, altezza = self._schermo_virtuale()
        MOUSEINPUT, _KEYBDINPUT, INPUT = self._classi_input()
        ingresso = INPUT()
        ingresso.type = 0
        ingresso.u.mi = MOUSEINPUT(
            int((x - x0) * 65535 / max(1, larghezza - 1)),
            int((y - y0) * 65535 / max(1, altezza - 1)),
            dati & 0xFFFFFFFF, flag | 0x0001 | 0x8000, 0, 0)
        if not self.user32.SendInput(1, ctypes.byref(ingresso), ctypes.sizeof(ingresso)):
            raise RuntimeError("Input mouse non riuscito (finestra amministratore/UAC?).")

    def _input_tasto(self, vk, rilascia=False):
        ctypes = self.ctypes
        _MOUSEINPUT, KEYBDINPUT, INPUT = self._classi_input()
        ingresso = INPUT()
        ingresso.type = 1
        ingresso.u.ki = KEYBDINPUT(vk, 0, 0x0002 if rilascia else 0, 0, 0)
        if not self.user32.SendInput(1, ctypes.byref(ingresso), ctypes.sizeof(ingresso)):
            raise RuntimeError("Input tastiera non riuscito (finestra amministratore/UAC?).")

    def _scrivi(self, testo: str):
        """Scrittura a blocchi con pausa proporzionale (0.9.1).

        Un SendInput per carattere a 12 ms perdeva/duplicava lettere in
        Blocco note su testi lunghi: la coda input arrivava piu in fretta
        di quanto l'app la smaltisse. Ora ogni blocco (max 24 caratteri)
        va in UN solo SendInput con tutti gli eventi premuto/rilasciato,
        poi una pausa di circa 20 ms a carattere lascia respirare l'app.
        Niente clipboard: non sovrascrive mai dati di Marco.
        """
        ctypes = self.ctypes
        _MOUSEINPUT, KEYBDINPUT, INPUT = self._classi_input()
        for inizio in range(0, len(testo), 24):
            self._controlla_stop()
            blocco = testo[inizio:inizio + 24]
            eventi = []
            for carattere in blocco:
                if carattere == "\n":
                    unita = [(0x0D, 0)]
                elif carattere == "\r":
                    continue
                else:
                    # Unita UTF-16: gestisce anche caratteri fuori BMP.
                    unita = [(0, int.from_bytes(
                        carattere.encode("utf-16-le")[i:i + 2], "little"))
                        for i in range(0, len(carattere.encode("utf-16-le")), 2)]
                for vk, scan in unita:
                    for rilascia in (False, True):
                        ingresso = INPUT(); ingresso.type = 1
                        flag = (0x0004 if scan else 0) | (0x0002 if rilascia else 0)
                        ingresso.u.ki = KEYBDINPUT(vk, scan, flag, 0, 0)
                        eventi.append(ingresso)
            if not eventi:
                continue
            array = (INPUT * len(eventi))(*eventi)
            inviati = self.user32.SendInput(len(eventi), array, ctypes.sizeof(INPUT))
            if inviati != len(eventi):
                raise RuntimeError("Scrittura non riuscita (finestra amministratore/UAC?).")
            time.sleep(max(0.25, 0.02 * len(blocco)))

    def _percorso_file(self, relativo: str) -> Path:
        if not self.cartella:
            raise RuntimeError("Nessuna cartella autorizzata.")
        base = self.cartella.resolve()
        destinazione = (base / relativo).resolve()
        if destinazione != base and base not in destinazione.parents:
            raise RuntimeError("Percorso fuori dalla cartella autorizzata: bloccato.")
        return destinazione

    def _cestina(self, percorso: Path):
        ctypes, wintypes = self.ctypes, self.wintypes
        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                        ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                        ("fFlags", wintypes.WORD), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
        operazione = SHFILEOPSTRUCTW(None, 3, str(percorso) + "\0\0", None,
                                     0x0040 | 0x0010 | 0x0400, False, None, None)
        if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operazione)) != 0:
            raise RuntimeError("Spostamento nel Cestino non riuscito.")

    def esegui(self, azione: dict) -> dict:
        self._controlla_stop()
        tipo, user32 = azione["tipo"], self.user32
        if tipo == "elenca_finestre":
            return {"finestre": [{k: v for k, v in f.items() if k != "hwnd"} for f in self._finestre()]}
        if tipo == "apri_programma":
            return {"messaggio": apri_programma_consentito(self.programmi[azione["programma_id"]])}
        if tipo.startswith("finestra_"):
            finestra = self._trova_finestra(azione["titolo"])
            hwnd = finestra["hwnd"]
            if tipo == "finestra_primo_piano":
                user32.ShowWindow(hwnd, 9); user32.SetForegroundWindow(hwnd)
            elif tipo == "finestra_minimizza":
                user32.ShowWindow(hwnd, 6)
            elif tipo == "finestra_massimizza":
                user32.ShowWindow(hwnd, 3)
            elif tipo == "finestra_ripristina":
                user32.ShowWindow(hwnd, 9)
            elif tipo in ("finestra_sposta", "finestra_ridimensiona"):
                user32.ShowWindow(hwnd, 9)
                user32.MoveWindow(hwnd, azione.get("x", finestra["x"]), azione.get("y", finestra["y"]),
                                  max(200, azione.get("larghezza", finestra["larghezza"])),
                                  max(150, azione.get("altezza", finestra["altezza"])), True)
            elif tipo == "finestra_aggancia":
                x, y, larghezza, altezza = self._area_lavoro()
                lato = azione["lato"]
                if lato == "pieno":
                    user32.ShowWindow(hwnd, 3)
                else:
                    user32.ShowWindow(hwnd, 9)
                    if lato == "sinistra":
                        user32.MoveWindow(hwnd, x, y, larghezza // 2, altezza, True)
                    elif lato == "destra":
                        user32.MoveWindow(hwnd, x + larghezza // 2, y, larghezza - larghezza // 2, altezza, True)
                    else:
                        user32.MoveWindow(hwnd, x + larghezza // 6, y + altezza // 10,
                                          larghezza * 2 // 3, altezza * 4 // 5, True)
            elif tipo == "finestra_chiudi":
                user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE: l'app può chiedere di salvare
            return {"finestra": finestra["titolo"]}
        if tipo.startswith("mouse_"):
            if tipo == "mouse_scorri":
                if "x_percento" in azione:
                    x, y = self._punto(azione); self._input_mouse(x, y, 0)
                x, y = self._punto(azione) if "x_percento" in azione else (0, 0)
                self._input_mouse(x, y, 0x0800, azione.get("righe", -5) * 120)
                return {"messaggio": "Scorrimento eseguito."}
            x, y = self._punto(azione)
            self._input_mouse(x, y, 0)
            time.sleep(0.15); self._controlla_stop()
            if tipo == "mouse_clic":
                self._input_mouse(x, y, 0x0002); time.sleep(0.05); self._input_mouse(x, y, 0x0004)
            elif tipo == "mouse_doppio_clic":
                for _ in range(2):
                    self._input_mouse(x, y, 0x0002); time.sleep(0.05); self._input_mouse(x, y, 0x0004); time.sleep(0.08)
            elif tipo == "mouse_clic_destro":
                self._input_mouse(x, y, 0x0008); time.sleep(0.05); self._input_mouse(x, y, 0x0010)
            elif tipo == "mouse_trascina":
                x0, y0, larghezza, altezza = self._schermo_virtuale()
                x2 = int(x0 + larghezza * azione["x2_percento"] / 100)
                y2 = int(y0 + altezza * azione["y2_percento"] / 100)
                self._input_mouse(x, y, 0x0002)
                for passo in range(1, 11):
                    self._controlla_stop()
                    self._input_mouse(int(x + (x2 - x) * passo / 10), int(y + (y2 - y) * passo / 10), 0)
                    time.sleep(0.03)
                self._input_mouse(x2, y2, 0x0004)
            return {"messaggio": f"{tipo.replace('_', ' ')} eseguito."}
        if tipo == "scrivi_testo":
            self._scrivi(azione["testo"])
            return {"messaggio": f"Scritti {len(azione['testo'])} caratteri."}
        if tipo == "tasto":
            vk = TASTI_CONSENTITI[azione["tasto"]]
            self._input_tasto(vk); time.sleep(0.05); self._input_tasto(vk, True)
            return {"messaggio": f"Tasto {azione['tasto']} premuto."}
        if tipo == "scorciatoia":
            modificatori = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}
            parti = azione["combinazione"].split("+")
            tasto = parti[-1]
            vk = ord(tasto.upper()) if len(tasto) == 1 else {"tab": 0x09, "d": 0x44, "e": 0x45, "l": 0x4C}.get(tasto, 0x09)
            premuti = []
            try:
                for parte in parti[:-1]:
                    self._input_tasto(modificatori[parte]); premuti.append(modificatori[parte]); time.sleep(0.04)
                self._input_tasto(vk); time.sleep(0.05); self._input_tasto(vk, True)
            finally:
                for codice in reversed(premuti):
                    self._input_tasto(codice, True)
            return {"messaggio": f"Scorciatoia {azione['combinazione']} eseguita."}
        if tipo == "attesa":
            fine = time.monotonic() + azione["millisecondi"] / 1000
            while time.monotonic() < fine:
                self._controlla_stop(); time.sleep(0.05)
            return {"messaggio": "Attesa completata."}
        if tipo == "screenshot_verifica":
            png, larghezza, altezza = cattura_screenshot_png()
            return {"screenshot": {"formato": "png", "larghezza": larghezza, "altezza": altezza,
                                   "immagine_base64": base64.b64encode(png).decode("ascii")}}
        if tipo.startswith("file_"):
            if tipo == "file_cerca":
                base = self.cartella.resolve()
                cerca = str(azione.get("cerca", "")).casefold()
                trovati = []
                for percorso in base.rglob("*"):
                    self._controlla_stop()
                    if cerca in percorso.name.casefold():
                        trovati.append(str(percorso.relative_to(base)))
                    if len(trovati) >= 100:
                        break
                return {"file_trovati": trovati}
            sorgente = self._percorso_file(azione["percorso"])
            if tipo == "file_crea_cartella":
                if sorgente.exists():
                    raise RuntimeError("Cartella già esistente: nessuna sovrascrittura.")
                sorgente.mkdir(parents=True)
                self.ultima_operazione_file = {"tipo": "crea_cartella", "percorso": str(sorgente)}
                return {"messaggio": f"Cartella creata: {azione['percorso']}"}
            if not sorgente.exists():
                raise RuntimeError(f"File non trovato nella cartella autorizzata: {azione['percorso']}")
            if tipo == "file_apri":
                os.startfile(str(sorgente))
                return {"messaggio": f"File aperto: {azione['percorso']}"}
            if tipo in ("file_copia", "file_sposta"):
                destinazione = self._percorso_file(azione["destinazione"])
                if destinazione.is_dir():
                    destinazione = destinazione / sorgente.name
                if destinazione.exists():
                    raise RuntimeError("Destinazione già esistente: nessuna sovrascrittura silenziosa.")
                destinazione.parent.mkdir(parents=True, exist_ok=True)
                if tipo == "file_copia":
                    if sorgente.is_dir():
                        shutil.copytree(sorgente, destinazione)
                    else:
                        shutil.copy2(sorgente, destinazione)
                    self.ultima_operazione_file = {"tipo": "copia", "percorso": str(destinazione)}
                else:
                    shutil.move(str(sorgente), str(destinazione))
                    self.ultima_operazione_file = {"tipo": "sposta", "da": str(destinazione), "a": str(sorgente)}
                return {"messaggio": f"{'Copiato' if tipo == 'file_copia' else 'Spostato'}: {azione['percorso']} → {azione['destinazione']}"}
            if tipo == "file_rinomina":
                destinazione = sorgente.with_name(azione["nuovo_nome"])
                if destinazione.exists():
                    raise RuntimeError("Nome già esistente: nessuna sovrascrittura.")
                sorgente.rename(destinazione)
                self.ultima_operazione_file = {"tipo": "sposta", "da": str(destinazione), "a": str(sorgente)}
                return {"messaggio": f"Rinominato in {azione['nuovo_nome']}."}
            if tipo == "file_cestina":
                self._cestina(sorgente)
                self.ultima_operazione_file = None
                return {"messaggio": f"Spostato nel Cestino (recuperabile): {azione['percorso']}"}
        raise RuntimeError(f"Azione non eseguibile: {tipo}.")

    def annulla_ultima_operazione_file(self) -> str:
        operazione = self.ultima_operazione_file
        if not operazione:
            raise RuntimeError("Nessuna operazione file da annullare.")
        if operazione["tipo"] == "sposta":
            shutil.move(operazione["da"], operazione["a"])
            messaggio = "Ultimo spostamento/rinomina annullato."
        else:
            self._cestina(Path(operazione["percorso"]))
            messaggio = "Ultima creazione/copia annullata (nel Cestino, recuperabile)."
        self.ultima_operazione_file = None
        return messaggio


class ApplicazioneSRE:
    """Stato dell'app e azioni consentite, tutte in sola lettura."""

    def __init__(self, percorso_stato: Optional[Path] = None, trasporto=None,
                 trasporto_ponte=None, trasporto_ollama=None,
                 apri_dialogo=None, chiudi_dialogo=None) -> None:
        self.controllo = ControlloSicurezza()
        self.blocco = threading.Lock()
        self.cartella_scelta: Optional[str] = None
        self.elementi: list[ElementoCartella] = []
        self.nota_elementi = ""
        self._righe_scritte = 0
        self.percorso_stato = percorso_stato or percorso_collegamento()
        self.trasporto = trasporto or richiesta_cloud
        self.trasporto_ponte = trasporto_ponte or richiesta_ponte
        self.trasporto_ollama = trasporto_ollama or chiama_aiutante_ollama
        self.collegamento = self._carica_collegamento()
        # Aiutante locale: interruttore persistente, default spento.
        self._aiutante_in_corso = False
        self._aiutante_generazione = 0
        self._filo_aiutante: Optional[threading.Thread] = None
        self._apri_dialogo = apri_dialogo or mostra_dialogo_aiutante
        self._chiudi_dialogo = chiudi_dialogo or chiudi_dialogo_aiutante
        self._dialogo_seq = 0
        self._dialogo_chiuso_seq = 0
        self._dialogo_aiutante = {
            "seq": 0, "stato": "nessuno", "titolo": "", "prompt": "",
            "risposta": "", "messaggio": "", "aggiornato_il": time.time(),
        }
        self._poll_attivo = False
        self._programmi_hash_pubblicato = None
        self._programmi_pubblicati_il = 0.0
        self._poll_attesa_secondi = INTERVALLO_POLL_SECONDI
        # Telefono ponte: stato runtime separato, backoff proprio.
        self._poll_ponte_attivo = False
        self._poll_ponte_attesa_secondi = INTERVALLO_POLL_PONTE_SECONDI
        self._ponte_ultimo_controllo: Optional[str] = None
        self._ponte_errore: Optional[str] = None
        # Compiti già visti (sorgente, id) -> quando: il ponte può
        # riproporre lo stesso compito a ogni poll finché non riceve il
        # risultato; senza dedupe lo stesso id riceverebbe un "occupata".
        self._compiti_visti: dict[tuple[str, str], float] = {}
        self._blocco_compiti_visti = threading.Lock()
        self.screenshot_png: Optional[bytes] = None
        self.screenshot_meta: dict = {}
        self.screenshot_task_remoto: Optional[str] = None
        self.screenshot_sorgente_remota: Optional[str] = None
        self.aggiornamento: dict = {"disponibile": False, "installata": installata()}
        # Avanzamento aggiornamento (0.7.8): fasi e percentuale reale,
        # cosi Marco vede se sta aggiornando o se si e fermato.
        self.progresso_aggiornamento: dict = {"fase": "nessuna", "percentuale": None,
                                              "messaggio": "", "versione": None}
        self._aggiornamento_in_corso = False
        # Esito dell'aggiornamento precedente, dal marcatore lasciato
        # prima del riavvio: successo con versione, o errore visibile.
        self.esito_aggiornamento: Optional[dict] = self._leggi_esito_aggiornamento()
        # Controllo completo 0.8.0: spento finche Marco non attiva una
        # sessione temporanea localmente (o a voce). STOP la revoca subito.
        self.sessione_controllo: Optional[dict] = None
        self._stop_controllo = threading.Event()
        self._controllo_in_corso = False
        self._ultimo_piano_controllo: dict = {"stato": "nessuno"}
        self._esecutore_controllo = None
        # Mini Sara 0.9.5: fumetto overlay aggiornato dalle azioni reali.
        self._blocco_mini_sara = threading.RLock()
        self._mini_sara = {"visibile": False, "messaggio": "Sono qui con te, Marco.",
                           "tipo": "", "aggiornato_il": time.time()}
        self._mini_sara_scadenza_gestita = False
        self._ascolto_attivo = False
        self._annulla_ascolto = threading.Event()
        self._richiesta_ascolto_id = 0
        self._tasto_globale_errore = None
        self._tasto_globale_attivo = False
        self._filo_tasto_globale = None
        self._id_filo_tasto_globale = None
        self.controllo.aggiungi_registro("Agente avviato. Controllo completo spento finché non attivi una sessione.")
        self._salva_registro()
        self._riavvia_tasto_globale()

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

    def _ponte_configurato(self) -> bool:
        return bool(str(self.collegamento.get("ponte_url", "")).strip()
                    and str(self.collegamento.get("ponte_token", "")).strip())

    def stato_ponte(self) -> dict:
        """Stato Telefono ponte per l'interfaccia: mai il token."""
        return {
            "configurato": self._ponte_configurato(),
            "url": str(self.collegamento.get("ponte_url", "") or ""),
            "token_salvato": bool(str(self.collegamento.get("ponte_token", "")).strip()),
            "ultimo_controllo": self._ponte_ultimo_controllo,
            "errore": self._ponte_errore,
        }

    def _aiutante_acceso(self) -> bool:
        return self.collegamento.get("aiutante_locale_attivo") is True

    def _mostra_dialogo_aiutante(self) -> bool:
        # Default acceso: solo un False esplicito di Marco la nasconde.
        return self.collegamento.get("aiutante_locale_mostra_dialogo") is not False

    def stato_dialogo_aiutante(self) -> dict:
        """Dialogo solo memoria per finestra locale token-protetta."""
        with self.blocco:
            if not self._mostra_dialogo_aiutante():
                return {"seq": self._dialogo_seq, "stato": "nessuno",
                        "titolo": "", "prompt": "", "risposta": "",
                        "messaggio": ""}
            return dict(self._dialogo_aiutante)

    def segna_dialogo_aiutante_chiusa(self, seq) -> dict:
        """Marco ha chiuso la finestra: non riaprirla per questo compito."""
        try:
            seq = int(seq)
        except (TypeError, ValueError):
            raise ValueError("Finestra dialogo non valida.") from None
        with self.blocco:
            if seq == self._dialogo_seq and seq:
                self._dialogo_chiuso_seq = seq
        return {"ok": True}

    def imposta_mostra_dialogo_aiutante(self, mostra: bool) -> dict:
        if not isinstance(mostra, bool):
            raise ValueError("Interruttore finestra dialogo non valido.")
        chiudi = False
        with self.blocco:
            precedente = self._mostra_dialogo_aiutante()
            self.collegamento["aiutante_locale_mostra_dialogo"] = mostra
            self._salva_collegamento()
            if not mostra:
                # Privacy immediata: via prompt/risposta dalla memoria.
                self._dialogo_aiutante.update(
                    prompt="", risposta="", messaggio="")
                chiudi = True
            if mostra != precedente:
                self.controllo.aggiungi_registro(
                    "Finestra dialogo Aiutante locale accesa da Marco."
                    if mostra else
                    "Finestra dialogo Aiutante locale spenta da Marco: "
                    "i compiti restano nascosti.")
                self._salva_registro()
        if chiudi:
            try:
                self._chiudi_dialogo()
            except Exception:
                pass
        return self.istantanea()

    def _avvia_dialogo_aiutante(self, titolo: str, prompt: str) -> int:
        """Registra dialogo in memoria e apre finestra; mai bloccante."""
        with self.blocco:
            self._dialogo_seq += 1
            seq = self._dialogo_seq
            mostra = self._mostra_dialogo_aiutante()
            self._dialogo_aiutante = {
                "seq": seq, "stato": "pensando", "titolo": titolo[:120],
                "prompt": prompt if mostra else "", "risposta": "",
                "messaggio": "", "aggiornato_il": time.time(),
            }
        if mostra and seq != self._dialogo_chiuso_seq:
            try:
                self._apri_dialogo()
            except Exception:
                pass  # finestra guasta non blocca il compito
        return seq

    def _aggiorna_dialogo_aiutante(self, seq: int, stato: str,
                                   risposta: str = "",
                                   messaggio: str = "") -> None:
        with self.blocco:
            if seq != self._dialogo_seq:
                return
            mostra = self._mostra_dialogo_aiutante()
            self._dialogo_aiutante.update(
                stato=stato,
                risposta=risposta if mostra else "",
                messaggio=messaggio if mostra else "",
                aggiornato_il=time.time())

    def stato_aiutante_locale(self) -> dict:
        ultimo = self.collegamento.get("aiutante_locale_ultimo_compito")
        if not isinstance(ultimo, dict):
            ultimo = None
        else:
            ultimo = {
                "stato": str(ultimo.get("stato", ""))[:40],
                "titolo": str(ultimo.get("titolo", ""))[:120],
                "quando": str(ultimo.get("quando", ""))[:30],
                "messaggio": str(ultimo.get("messaggio", ""))[:300],
            }
        return {
            "acceso": self._aiutante_acceso(),
            "mostra_dialogo": self._mostra_dialogo_aiutante(),
            "in_corso": self._aiutante_in_corso,
            "modello": MODELLO_AIUTANTE_LOCALE,
            "modelli_su": "Disco D",
            "percorso": "Sara → Telefono ponte → S.R.E. → Ollama locale",
            "ultimo_compito": ultimo,
        }

    def imposta_aiutante_locale(self, acceso: bool) -> dict:
        """Consenso persistente di Marco: default spento, STOP resta sopra."""
        if not isinstance(acceso, bool):
            raise ValueError("Interruttore Aiutante locale non valido.")
        with self.blocco:
            precedente = self._aiutante_acceso()
            self.collegamento["aiutante_locale_attivo"] = acceso
            if not acceso:
                # Un compito già partito non deve consegnare il risultato.
                self._aiutante_generazione += 1
            self._salva_collegamento()
            if acceso != precedente:
                self.controllo.aggiungi_registro(
                    "Aiutante locale acceso da Marco: Sara può assegnare compiti "
                    "solo via Telefono ponte; STOP blocca tutto."
                    if acceso else
                    "Aiutante locale spento da Marco: nessun nuovo compito accettato.")
                self._salva_registro()
            dialogo_da_fermare = (not acceso and self._aiutante_in_corso)
            dialogo_seq = self._dialogo_seq
        if dialogo_da_fermare:
            self._aggiorna_dialogo_aiutante(
                dialogo_seq, "fermato",
                messaggio="Aiutante locale spento da Marco: "
                          "risultato non consegnato.")
        return self.istantanea()

    def _registra_ultimo_aiutante(self, stato: str, titolo: str,
                                  messaggio: str = "") -> None:
        self.collegamento["aiutante_locale_ultimo_compito"] = {
            "stato": stato[:40],
            "titolo": titolo[:120],
            "quando": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
            "messaggio": messaggio[:300],
        }
        try:
            self._salva_collegamento()
        except OSError:
            pass

    def imposta_ponte(self, ponte_url: str, ponte_token: str) -> dict:
        """Salva URL/token ponte in collegamento.json (solo su questo PC).

        Token vuoto = tieni quello già salvato. Entrambi vuoti = scollega
        il ponte. Il token non finisce mai in istantanea né nel registro.
        """
        url = str(ponte_url or "").strip()
        token = str(ponte_token or "").strip()
        with self.blocco:
            if not url and not token:
                self.collegamento.pop("ponte_url", None)
                self.collegamento.pop("ponte_token", None)
                self._ponte_errore = None
                self._ponte_ultimo_controllo = None
                self._salva_collegamento()
                self.controllo.aggiungi_registro(
                    "Telefono ponte scollegato da Marco: resta solo Cloudflare.")
                self._salva_registro()
            else:
                if not url:
                    raise ValueError("Inserisci l'indirizzo del Telefono ponte, oppure lascia vuoti entrambi i campi per scollegarlo.")
                url_valido = valida_ponte_url(url)
                if token:
                    if len(token) > 512 or any(c.isspace() for c in token):
                        raise ValueError("Token ponte non valido: niente spazi.")
                else:
                    token = str(self.collegamento.get("ponte_token", "") or "").strip()
                    if not token:
                        raise ValueError("Inserisci il token del Telefono ponte.")
                self.collegamento["ponte_url"] = url_valido
                self.collegamento["ponte_token"] = token
                self._ponte_errore = None
                self._poll_ponte_attesa_secondi = INTERVALLO_POLL_PONTE_SECONDI
                self._salva_collegamento()
                self.controllo.aggiungi_registro(
                    "Telefono ponte configurato da Marco: seconda sorgente parallela a Cloudflare, token salvato solo su questo PC.")
                self._salva_registro()
        return self.istantanea()

    def prova_ponte(self) -> dict:
        """Prova subito il ponte salvato (controlla anche eventuali compiti)."""
        if self.controllo.fermato:
            raise RuntimeError("STOP attivo: riattiva S.R.E. prima di provare il Telefono ponte.")
        if not self._ponte_configurato():
            raise ValueError("Configura e salva prima indirizzo e token del Telefono ponte.")
        self.controlla_ponte_una_volta()
        if self._ponte_errore:
            raise RuntimeError(self._ponte_errore
                               + " Controlla che il telefono ponte sia acceso e raggiungibile.")
        with self.blocco:
            self.controllo.aggiungi_registro("Prova Telefono ponte riuscita.")
            self._salva_registro()
        return self.istantanea()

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



    def combinazione_tasto_globale(self) -> str:
        salvata = str(self.collegamento.get("tasto_globale", "") or "")
        try:
            return valida_tasto_globale(salvata)[0]
        except ValueError:
            return TASTO_GLOBALE_PREDEFINITO

    def stato_tasto_globale(self) -> dict:
        combinazione = self.combinazione_tasto_globale()
        return {"combinazione": combinazione,
                "etichetta": etichetta_tasto_globale(combinazione),
                "attivo": self._tasto_globale_attivo,
                "errore": self._tasto_globale_errore,
                "ascolto_attivo": self._ascolto_attivo,
                "richiesta_ascolto_id": self._richiesta_ascolto_id}

    def imposta_tasto_globale(self, combinazione: str) -> dict:
        pulita, _, _ = valida_tasto_globale(combinazione)
        with self.blocco:
            self.collegamento["tasto_globale"] = pulita
            self._salva_collegamento()
            self.controllo.aggiungi_registro(
                f"Tasto globale push-to-talk impostato da Marco: {etichetta_tasto_globale(pulita)}.")
            self._salva_registro()
        self._riavvia_tasto_globale()
        return self.istantanea()

    def _tasto_globale_premuto(self) -> None:
        with self.blocco:
            if self._ascolto_attivo:
                self._annulla_ascolto.set()
                self.controllo.aggiungi_registro("Tasto globale: ascolto interrotto.")
            else:
                self._richiesta_ascolto_id += 1
                self.controllo.aggiungi_registro("Tasto globale: avvio ascolto push-to-talk.")
            self._salva_registro()

    def _riavvia_tasto_globale(self) -> None:
        if sys.platform != "win32":
            self._tasto_globale_errore = "Tasto globale disponibile solo su Windows."
            return
        # Ferma il filo precedente (WM_QUIT) e ne avvia uno nuovo.
        if self._id_filo_tasto_globale:
            try:
                import ctypes
                ctypes.windll.user32.PostThreadMessageW(self._id_filo_tasto_globale, 0x0012, 0, 0)
            except Exception:
                pass
        combinazione = self.combinazione_tasto_globale()
        def ciclo():
            import ctypes
            from ctypes import wintypes
            self._id_filo_tasto_globale = ctypes.windll.kernel32.GetCurrentThreadId()
            _, maschera, vk = valida_tasto_globale(combinazione)
            # MOD_NOREPEAT: tenere premuto non ripete l'ascolto.
            if not ctypes.windll.user32.RegisterHotKey(None, 1, maschera | 0x4000, vk):
                self._tasto_globale_attivo = False
                self._tasto_globale_errore = (
                    f"{etichetta_tasto_globale(combinazione)} è già usata da un'altra app: "
                    "scegli un'altra combinazione nei Permessi.")
                with self.blocco:
                    self.controllo.aggiungi_registro("Tasto globale in conflitto: " + self._tasto_globale_errore)
                    self._salva_registro()
                return
            self._tasto_globale_attivo = True
            self._tasto_globale_errore = None
            class MSG(ctypes.Structure):
                _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT),
                            ("wParam", ctypes.c_size_t), ("lParam", ctypes.c_ssize_t),
                            ("time", wintypes.DWORD), ("pt_x", wintypes.LONG), ("pt_y", wintypes.LONG)]
            messaggio = MSG()
            try:
                while ctypes.windll.user32.GetMessageW(ctypes.byref(messaggio), None, 0, 0) > 0:
                    if messaggio.message == 0x0312:  # WM_HOTKEY
                        self._tasto_globale_premuto()
            finally:
                ctypes.windll.user32.UnregisterHotKey(None, 1)
                self._tasto_globale_attivo = False
        self._filo_tasto_globale = threading.Thread(target=ciclo, daemon=True, name="sre-tasto-globale")
        self._filo_tasto_globale.start()

    def aggiorna_mini_sara(self, messaggio: str, tipo: str = "",
                           visibile: Optional[bool] = None) -> None:
        with self._blocco_mini_sara:
            self._mini_sara = {
                "visibile": self._mini_sara["visibile"] if visibile is None else bool(visibile),
                "messaggio": str(messaggio)[:220], "tipo": str(tipo)[:30],
                "aggiornato_il": time.time()}

    def stato_mini_sara(self) -> dict:
        """Stato per overlay; gestisce una sola volta la scadenza Livello 3."""
        sessione = self.sessione_controllo
        scaduta = bool(sessione and sessione["scade_il"] <= time.time())
        if scaduta:
            # Riusa la revoca/registro esistenti, poi nasconde Mini e riapre.
            self.stato_sessione_controllo()
            sessione = None
            with self._blocco_mini_sara:
                gia = self._mini_sara_scadenza_gestita
                self._mini_sara_scadenza_gestita = True
            if not gia:
                self.aggiorna_mini_sara(
                    "Livello 3 scaduto, Marco: permessi revocati. Riapro S.R.E.",
                    "stop", visibile=False)
                nascondi_mini_sara()
                mostra_finestra_app()
        with self._blocco_mini_sara:
            mini = dict(self._mini_sara)
        compito = self.controllo.compito_in_attesa
        return {
            "versione": VERSIONE, "visibile": mini["visibile"],
            "messaggio": mini["messaggio"], "tipo": mini["tipo"],
            "attiva": bool(sessione), "livello": sessione["livello"] if sessione else 0,
            "secondi_restanti": max(0, sessione["scade_il"] - time.time()) if sessione else 0,
            "approvazione": compito is not None,
            "compito_titolo": compito.titolo if compito else "",
            "fermato": self.controllo.fermato,
            "posizione_richiesta": dict(RICHIESTA_POSIZIONE_MINI_SARA),
        }

    def stato_sessione_controllo(self) -> dict:
        sessione = self.sessione_controllo
        if sessione and sessione["scade_il"] <= time.time():
            self.sessione_controllo = None
            sessione = None
            self.controllo.aggiungi_registro("Sessione controllo scaduta: permessi revocati.")
            self._salva_registro()
        if not sessione:
            return {"attiva": False, "in_corso": self._controllo_in_corso,
                    "ultimo_piano": dict(self._ultimo_piano_controllo)}
        return {"attiva": True, "livello": sessione["livello"],
                "minuti_restanti": max(0, round((sessione["scade_il"] - time.time()) / 60, 1)),
                "screenshot_verifica": sessione["screenshot_verifica"],
                "foto_schermo_sara": bool(sessione.get("foto_schermo_sara")),
                "in_corso": self._controllo_in_corso,
                "ultimo_piano": dict(self._ultimo_piano_controllo)}

    def avvia_sessione_controllo(self, livello: int = 3, minuti: int = 15,
                                 screenshot_verifica: bool = False,
                                 foto_schermo_sara: bool = False) -> dict:
        # 0.9.11: foto schermo solo con autorizzazione esplicita di Marco,
        # solo Livello 3 e solo via Telefono ponte (Tailscale). Mai
        # Cloudflare, mai di default, STOP/chiusura revocano subito.
        foto_schermo_sara = bool(foto_schermo_sara) and int(livello) == 3
        screenshot_verifica = bool(screenshot_verifica) and foto_schermo_sara
        livello = int(livello); minuti = int(minuti)
        if livello not in (1, 2, 3):
            raise ValueError("Livello controllo non valido (1 finestre, 2 mouse/tastiera, 3 file).")
        if minuti not in (5, 15, 30, 60):
            raise ValueError("Durata sessione non valida: 5, 15, 30 o 60 minuti.")
        with self.blocco:
            if self.controllo.fermato:
                raise RuntimeError("STOP attivo: riattiva S.R.E. prima della sessione controllo.")
            self._stop_controllo.clear()
            self.sessione_controllo = {"livello": livello, "minuti": minuti,
                                       "scade_il": time.time() + minuti * 60,
                                       "screenshot_verifica": bool(screenshot_verifica),
                                       "foto_schermo_sara": foto_schermo_sara}
            self.controllo.aggiungi_registro(
                f"Sessione controllo attivata da Marco: livello {livello}, {minuti} minuti, "
                f"foto schermo per Sara {'autorizzate via Telefono ponte' if foto_schermo_sara else 'no'}. STOP revoca subito.")
            self._salva_registro()
        if livello == 3:
            # Idea di Marco: S.R.E. si riduce e Mini Sara vera resta
            # sempre in primo piano col fumetto in tempo reale.
            with self._blocco_mini_sara:
                self._mini_sara_scadenza_gestita = False
            self.aggiorna_mini_sara(
                f"Livello 3 attivo per {minuti} minuti, Marco. Resto qui con te: "
                "ti racconto tutto quello che faccio.", "", visibile=True)
            mostra_mini_sara()
            minimizza_finestra_app()
        return self.istantanea()

    def chiudi_sessione_controllo(self) -> dict:
        with self.blocco:
            self.sessione_controllo = None
            self._stop_controllo.set()
            self.controllo.aggiungi_registro("Sessione controllo chiusa da Marco: permessi revocati.")
            self._salva_registro()
        self.aggiorna_mini_sara("Sessione chiusa, Marco: permessi revocati.",
                                "stop", visibile=False)
        nascondi_mini_sara()
        mostra_finestra_app()
        return self.istantanea()

    def annulla_ultima_operazione_file(self) -> dict:
        with self.blocco:
            if not self._esecutore_controllo:
                raise RuntimeError("Nessuna operazione file da annullare.")
            messaggio = self._esecutore_controllo.annulla_ultima_operazione_file()
            self.controllo.aggiungi_registro(messaggio)
            self._salva_registro()
        return self.istantanea()

    def _esegui_piano_controllo(self, azioni: list[dict], compito_remoto: Optional[Compito],
                                screenshot_verifica: bool) -> None:
        """Thread separato: STOP resta premibile mentre Sara lavora."""
        esiti = []
        try:
            esecutore = EsecutoreControlloWindows(
                fermato=lambda: self._stop_controllo.is_set() or self.controllo.fermato,
                programmi=self.programmi_consentiti(),
                cartella_autorizzata=self.collegamento.get("cartella_autorizzata"),
                registra=lambda m: None)
            self._esecutore_controllo = esecutore
            if screenshot_verifica:
                # Foto "prima": solo in memoria, torna solo via Ponte e
                # il Ponte la cancella dopo la prima lettura di Sara.
                self.aggiorna_mini_sara("Guardo lo schermo prima di agire, Marco.")
                esiti.append({"azione": 0, "tipo": "screenshot_verifica",
                              "momento": "prima",
                              **esecutore.esegui({"tipo": "screenshot_verifica"})})
            for numero, azione in enumerate(azioni, 1):
                if self._stop_controllo.is_set() or self.controllo.fermato:
                    raise RuntimeError("STOP: piano interrotto.")
                with self.blocco:
                    self._ultimo_piano_controllo = {"stato": "in corso", "azione": numero,
                                                    "totale": len(azioni), "tipo": azione["tipo"]}
                    self.controllo.aggiungi_registro(
                        f"Controllo {numero}/{len(azioni)}: {azione['tipo'].replace('_', ' ')}"
                        + (f" — {azione['etichetta']}" if azione.get("etichetta") else ""))
                    self._salva_registro()
                self.aggiorna_mini_sara(
                    didascalia_mini_sara(azione, numero, len(azioni)))
                esito = esecutore.esegui(azione)
                esiti.append({"azione": numero, "tipo": azione["tipo"], **esito})
                time.sleep(0.25)
            if screenshot_verifica and not any(a["tipo"] == "screenshot_verifica" for a in azioni):
                self.aggiorna_mini_sara("Controllo lo schermo per verificare, Marco.")
                esiti.append({"azione": len(azioni) + 1, "tipo": "screenshot_verifica",
                              "momento": "dopo",
                              **esecutore.esegui({"tipo": "screenshot_verifica"})})
            with self.blocco:
                self._ultimo_piano_controllo = {"stato": "completato", "azioni": len(azioni)}
                self.controllo.aggiungi_registro(f"Piano controllo completato: {len(azioni)} azioni.")
                self._salva_registro()
            self.aggiorna_mini_sara("Fatto, Marco! ^_^")
            if compito_remoto:
                self._invia_risultato_remoto(compito_remoto, "completato",
                                             {"azioni_eseguite": esiti},
                                             f"Piano controllo completato: {len(azioni)} azioni.")
        except Exception as errore:
            fermato = "STOP" in str(errore)
            with self.blocco:
                self._ultimo_piano_controllo = {"stato": "fermato" if fermato else "errore",
                                                "messaggio": str(errore)[:300]}
                self.controllo.aggiungi_registro(f"Piano controllo {'fermato' if fermato else 'interrotto'}: {errore}")
                self._salva_registro()
            self.aggiorna_mini_sara(
                "Mi sono fermata subito, Marco." if fermato else
                "Qualcosa non è riuscito, Marco: guarda il Registro in S.R.E.",
                "stop" if fermato else "errore")
            if compito_remoto:
                self._invia_risultato_remoto(compito_remoto, "fermato" if fermato else "errore",
                                             {"azioni_eseguite": esiti}, str(errore)[:500])
        finally:
            self._controllo_in_corso = False

    def _avvia_piano_controllo(self, azioni, compito_remoto, screenshot_verifica):
        if self._controllo_in_corso:
            raise RuntimeError("Un piano controllo è già in corso: premi STOP o aspetta.")
        self._stop_controllo.clear()
        self._controllo_in_corso = True
        threading.Thread(target=self._esegui_piano_controllo,
                         args=(azioni, compito_remoto, screenshot_verifica),
                         daemon=True, name="sre-controllo").start()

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
            self.screenshot_sorgente_remota=None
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
            # Screenshot chiesto da remoto: torna alla sua sorgente.
            # Screenshot locale: Cloudflare se accoppiata, altrimenti ponte.
            sorgente=self.screenshot_sorgente_remota or (
                "cloudflare" if self.collegamento.get("accoppiato")
                else "ponte" if self._ponte_configurato() else None)
            if sorgente is None or (sorgente == "cloudflare" and not self.collegamento.get("accoppiato")) \
                    or (sorgente == "ponte" and not self._ponte_configurato()):
                raise RuntimeError("Sara non è collegata: accoppia S.R.E. o configura il Telefono ponte nei Permessi.")
            task_id=self.screenshot_task_remoto or ("locale-"+secrets.token_hex(12))
            compito=Compito("Screenshot", "", lambda: "", origine="Sara",
                            sorgente=sorgente, id_remoto=task_id)
            dati={"formato":"png","larghezza":self.screenshot_meta.get("larghezza"),
                  "altezza":self.screenshot_meta.get("altezza"),
                  "immagine_base64":base64.b64encode(self.screenshot_png).decode("ascii")}
            self._invia_risultato_remoto(compito, "completato", dati, "Screenshot approvato separatamente da Marco.", solleva=True)
            self.controllo.aggiungi_registro("Screenshot inviato a Sara dopo seconda approvazione locale.")
            self.screenshot_png=None; self.screenshot_meta={}; self.screenshot_task_remoto=None
            self.screenshot_sorgente_remota=None
            self._salva_registro()
        return self.istantanea()

    def scarta_screenshot(self) -> dict:
        with self.blocco:
            task=self.screenshot_task_remoto
            sorgente=self.screenshot_sorgente_remota or "cloudflare"
            self.screenshot_png=None; self.screenshot_meta={}; self.screenshot_task_remoto=None
            self.screenshot_sorgente_remota=None
            self.controllo.aggiungi_registro("Screenshot scartato localmente, non inviato.")
            if task:
                compito=Compito("Screenshot", "", lambda: "", origine="Sara",
                                sorgente=sorgente, id_remoto=task)
                self._invia_risultato_remoto(compito, "rifiutato", None, "Marco ha scartato lo screenshot dopo l'anteprima.")
            self._salva_registro()
        return self.istantanea()

    def _invia_risultato_remoto(self, compito: Compito, stato: str, risultato=None, messaggio: str = "", solleva: bool = False) -> None:
        """Risultato solo alla sorgente del compito: ponte o Cloudflare."""
        if not compito.id_remoto:
            return
        try:
            if compito.sorgente == "ponte":
                self.trasporto_ponte(
                    str(self.collegamento.get("ponte_url", "")),
                    str(self.collegamento.get("ponte_token", "")),
                    PERCORSO_PONTE_RISULTATI, "POST", {
                        "task_id": compito.id_remoto, "id": compito.id_remoto,
                        "mittente": "vapex", "stato": stato,
                        "risultato": risultato, "messaggio": messaggio[:500],
                    })
            else:
                self.trasporto("/sre/device/result", "POST", {
                    "task_id": compito.id_remoto, "stato": stato,
                    "risultato": risultato, "messaggio": messaggio[:500],
                }, self.collegamento.get("device_id", ""), self.collegamento.get("segreto", ""))
        except Exception:
            dove = "Telefono ponte" if compito.sorgente == "ponte" else "Cloudflare"
            self.controllo.aggiungi_registro(
                f"Risultato compito Sara non inviato ({dove}): rete non disponibile.")
            if solleva:
                raise RuntimeError("Invio screenshot non riuscito: controlla il collegamento e riprova dall'anteprima.")

    def _rifiuta_aiutante_locale(self, compito: Compito, titolo: str,
                                 stato: str, messaggio: str) -> None:
        with self.blocco:
            self._registra_ultimo_aiutante(stato, titolo, messaggio)
            self.controllo.aggiungi_registro(
                f"Aiutante locale {stato}: {messaggio}")
            self._salva_registro()
        self.aggiorna_mini_sara(messaggio, "stop" if stato == "fermato" else "errore")
        self._invia_risultato_remoto(compito, stato, None, messaggio)

    def _esegui_aiutante_locale(self, compito: Compito, prompt: str,
                                titolo: str, generazione: int,
                                dialogo_seq: int = 0) -> None:
        risultato = None
        errore = ""
        try:
            grezzo = self.trasporto_ollama(prompt)
            if isinstance(grezzo, str):
                grezzo = {"risposta": grezzo, "modello": MODELLO_AIUTANTE_LOCALE,
                          "troncata": False}
            if not isinstance(grezzo, dict) \
                    or not isinstance(grezzo.get("risposta"), str) \
                    or not grezzo["risposta"].strip():
                raise RuntimeError("Ollama non ha restituito una risposta valida.")
            risposta = grezzo["risposta"]
            troncata = bool(grezzo.get("troncata")) \
                or len(risposta) > MAX_RISPOSTA_AIUTANTE_CARATTERI
            risultato = {
                "risposta": risposta[:MAX_RISPOSTA_AIUTANTE_CARATTERI],
                "modello": MODELLO_AIUTANTE_LOCALE,
                "troncata": troncata,
            }
        except Exception as exc:
            errore = str(exc)[:500] or "Aiutante locale non riuscito."
        try:
            with self.blocco:
                annullato = (
                    generazione != self._aiutante_generazione
                    or self.controllo.fermato
                    or not self._aiutante_acceso())
                if annullato:
                    stato = "fermato"
                    messaggio = ("Aiutante locale fermato da STOP o interruttore "
                                 "spento: risultato non consegnato.")
                    risultato = None
                elif errore:
                    stato = "errore"
                    messaggio = errore
                else:
                    stato = "completato"
                    messaggio = "Aiutante locale completato."
                self._registra_ultimo_aiutante(stato, titolo, messaggio)
                self.controllo.aggiungi_registro(
                    f"Aiutante locale {stato}: {titolo}"
                    + (f" — {messaggio}" if stato != "completato" else ""))
                self._salva_registro()
            self._aggiorna_dialogo_aiutante(
                dialogo_seq, stato,
                risposta=(risultato or {}).get("risposta", "")
                if stato == "completato" else "",
                messaggio="" if stato == "completato" else messaggio)
            self.aggiorna_mini_sara(
                "Aiutante locale finito, Marco." if stato == "completato"
                else messaggio,
                "" if stato == "completato" else stato)
            self._invia_risultato_remoto(compito, stato, risultato, messaggio)
        finally:
            with self.blocco:
                self._aiutante_in_corso = False

    def _compito_aiutante_locale(self, dati: dict, sorgente: str,
                                 task_id: str) -> None:
        titolo_grezzo = dati.get("titolo", "Compito per l'aiutante locale")
        titolo = titolo_grezzo.strip() if isinstance(titolo_grezzo, str) \
            and titolo_grezzo.strip() else "Compito per l'aiutante locale"
        compito = Compito(
            f"Sara chiede all'aiutante locale: {titolo[:120]}", "",
            lambda: "", origine="Sara", sorgente=sorgente, id_remoto=task_id)
        if sorgente != "ponte":
            self._rifiuta_aiutante_locale(
                compito, titolo, "errore",
                "Aiutante locale accettato solo dal Telefono ponte, mai da Cloudflare.")
            return
        if self.controllo.fermato:
            self._rifiuta_aiutante_locale(
                compito, titolo, "fermato",
                "STOP attivo: Aiutante locale bloccato.")
            return
        if not self._aiutante_acceso():
            self._rifiuta_aiutante_locale(
                compito, titolo, "errore",
                "Aiutante locale spento in S.R.E.: Marco deve accendere "
                "l'interruttore in Permessi.")
            return
        errore_envelope = valida_envelope_aiutante_locale(dati)
        if errore_envelope:
            self._rifiuta_aiutante_locale(
                compito, titolo, "errore", errore_envelope)
            return
        if not isinstance(titolo_grezzo, str) or len(titolo_grezzo) > 120:
            self._rifiuta_aiutante_locale(
                compito, titolo, "errore",
                "Titolo Aiutante locale non valido: massimo 120 caratteri.")
            return
        try:
            scade = datetime.fromisoformat(
                str(dati.get("scade_il", "")).replace("Z", "+00:00"))
            if scade.tzinfo is None:
                raise ValueError
        except ValueError:
            self._rifiuta_aiutante_locale(
                compito, titolo, "errore",
                "Scadenza Aiutante locale mancante o non valida.")
            return
        adesso = datetime.now(timezone.utc)
        if scade <= adesso or scade > adesso + timedelta(minutes=15):
            self._rifiuta_aiutante_locale(
                compito, titolo, "errore",
                "Compito Aiutante locale scaduto o con scadenza troppo lontana.")
            return
        prompt = dati.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            self._rifiuta_aiutante_locale(
                compito, titolo, "errore",
                "Prompt Aiutante locale vuoto o non valido.")
            return
        prompt = prompt.strip()
        if len(prompt) > MAX_PROMPT_AIUTANTE_CARATTERI:
            self._rifiuta_aiutante_locale(
                compito, titolo, "errore",
                f"Prompt Aiutante locale troppo lungo: massimo "
                f"{MAX_PROMPT_AIUTANTE_CARATTERI} caratteri.")
            return
        with self.blocco:
            # Ricontrollo atomico: STOP/spento possono essere arrivati ora.
            if self.controllo.fermato:
                stato, messaggio = "fermato", "STOP attivo: Aiutante locale bloccato."
            elif not self._aiutante_acceso():
                stato, messaggio = ("errore",
                    "Aiutante locale spento in S.R.E.: Marco deve accendere "
                    "l'interruttore in Permessi.")
            elif self._aiutante_in_corso:
                stato, messaggio = ("fermato",
                    "Aiutante locale occupato con un altro compito: riprova tra poco.")
            else:
                stato = messaggio = ""
                self._aiutante_in_corso = True
                generazione = self._aiutante_generazione
                self._registra_ultimo_aiutante("in corso", titolo, "")
                self.controllo.aggiungi_registro(
                    f"Aiutante locale avviato via Telefono ponte: {titolo}")
                self._salva_registro()
        if stato:
            self._rifiuta_aiutante_locale(compito, titolo, stato, messaggio)
            return
        dialogo_seq = self._avvia_dialogo_aiutante(titolo, prompt)
        self.aggiorna_mini_sara("Aiutante locale al lavoro, Marco.")
        self._filo_aiutante = threading.Thread(
            target=self._esegui_aiutante_locale,
            args=(compito, prompt, titolo, generazione, dialogo_seq),
            daemon=True, name="sre-aiutante-locale")
        self._filo_aiutante.start()

    def _compito_remoto(self, dati: dict, sorgente: str = "cloudflare") -> None:
        """Compito da Cloudflare o Telefono ponte: stessa approvazione locale,
        risultato solo alla sorgente. Dedupe per (sorgente, id): il ponte
        ripropone lo stesso compito finché non riceve il risultato."""
        if sorgente not in ("cloudflare", "ponte"):
            return
        task_id = str(dati.get("id", ""))
        tipo = str(dati.get("tipo", ""))
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", task_id) or tipo not in TIPI_COMPITO_SARA:
            return
        adesso = time.time()
        with self._blocco_compiti_visti:
            self._compiti_visti = {chiave: quando for chiave, quando
                                   in self._compiti_visti.items()
                                   if adesso - quando < 900}
            if (sorgente, task_id) in self._compiti_visti:
                return
            self._compiti_visti[(sorgente, task_id)] = adesso
        if tipo == "aiutante_locale":
            self._compito_aiutante_locale(dati, sorgente, task_id)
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
                lambda: "Stato PC inviato a Sara.", origine="Sara", sorgente=sorgente, id_remoto=task_id,
                scade_il=scade, risultato_dati=stato_sistema)
        elif tipo == "apri_programma":
            programma_id=str(dati.get("programma_id", ""))
            programma=self._programma_per_id(programma_id)
            if not programma:
                compito = Compito("Sara chiede: apri programma",
                    "Programma non presente nell'elenco consentito scelto da Marco. Rifiuta: Sara non può indicare percorsi liberi.",
                    lambda: "Programma non consentito.", origine="Sara", sorgente=sorgente, id_remoto=task_id, scade_il=scade)
            else:
                compito = Compito(f"Sara chiede: apri {programma['nome']}",
                    "Apre solo questo programma consentito, senza argomenti. Approva solo se vuoi avviarlo ora.",
                    lambda programma=programma: apri_programma_consentito(programma),
                    origine="Sara", sorgente=sorgente, id_remoto=task_id, scade_il=scade,
                    risultato_dati=lambda programma=programma: {"programma": programma["nome"]})
        elif tipo == "screenshot":
            def azione_screenshot(task_id=task_id, sorgente=sorgente) -> str:
                png,larghezza,altezza=cattura_screenshot_png()
                self.screenshot_png=png; self.screenshot_task_remoto=task_id
                self.screenshot_sorgente_remota=sorgente
                self.screenshot_meta={"larghezza":larghezza,"altezza":altezza,"byte":len(png),
                                      "creato_il":datetime.now().strftime("%d/%m/%Y %H:%M:%S"),"in_attesa_invio":True}
                return "Screenshot catturato: controlla l'anteprima e approva separatamente l'invio a Sara."
            compito = Compito("Sara chiede: screenshot",
                "Prima approvazione: cattura e anteprima solo locale. Non viene inviato nulla finché non premi separatamente Invia a Sara.",
                azione_screenshot, origine="Sara", sorgente=sorgente, id_remoto=task_id, scade_il=scade,
                risultato_dati=lambda: {"stato":"anteprima_locale","messaggio":"In attesa seconda approvazione Marco"})
        elif tipo == "controllo_pc":
            try:
                azioni, livello, motivi = valida_piano_controllo(
                    dati.get("azioni"), [p["id"] for p in self.programmi_consentiti()],
                    self.collegamento.get("cartella_autorizzata"))
            except ValueError as errore:
                compito = Compito("Sara chiede: controllo PC non valido", str(errore),
                                  lambda: "Piano rifiutato dalla validazione.",
                                  origine="Sara", sorgente=sorgente, id_remoto=task_id, scade_il=scade)
                with self.blocco:
                    self._invia_risultato_remoto(compito, "errore", None, str(errore))
                return
            sessione = self.stato_sessione_controllo()
            # 0.9.11: foto schermo SOLO se Marco le ha autorizzate in
            # questa sessione Livello 3, SOLO via Telefono ponte
            # (Tailscale), mai Cloudflare. Senza autorizzazione anche
            # le azioni screenshot_verifica del piano vengono tolte.
            foto_autorizzate = bool(
                sessione.get("attiva") and sessione.get("livello") == 3
                and sessione.get("foto_schermo_sara")
                and sorgente == "ponte"
                and dati.get("screenshot_verifica", True) is not False)
            screenshot_verifica = foto_autorizzate
            if not foto_autorizzate:
                azioni = [a for a in azioni
                          if a["tipo"] != "screenshot_verifica"]
            titolo_piano = str(dati.get("titolo", "controllo PC"))[:120]
            compito = Compito(f"Sara chiede: {titolo_piano}",
                              descrivi_piano_controllo(azioni)
                              + (f"\n\n⚠️ Conferma separata richiesta: {', '.join(motivi)}." if motivi else "")
                              + f"\n\nLivello richiesto: {livello}."
                              + ("\n📷 Foto schermo autorizzate: prima e dopo, solo via Telefono ponte, cancellate dopo la lettura."
                                 if screenshot_verifica else "\nFoto schermo: no."),
                              lambda: "Piano controllo avviato.",
                              origine="Sara", sorgente=sorgente, id_remoto=task_id, scade_il=scade)
            dentro_sessione = (sessione.get("attiva") and sessione.get("livello", 0) >= livello
                               and not motivi)
            with self.blocco:
                if self.controllo.fermato or self._controllo_in_corso:
                    self._invia_risultato_remoto(compito, "fermato", None,
                                                 "S.R.E. fermata con STOP o piano già in corso.")
                    return
                if dentro_sessione:
                    self.controllo.aggiungi_registro(
                        f"Piano Sara dentro sessione livello {sessione['livello']}: "
                        f"{titolo_piano} ({len(azioni)} azioni, nessuna sensibile).")
                    self._salva_registro()
                    self.aggiorna_mini_sara(f"Ricevuto, Marco: {titolo_piano}. Comincio.")
                    try:
                        self._avvia_piano_controllo(azioni, compito, screenshot_verifica)
                    except RuntimeError as errore:
                        self._invia_risultato_remoto(compito, "errore", None, str(errore))
                    return
                if self.controllo.compito_in_attesa is not None:
                    self._invia_risultato_remoto(compito, "fermato", None, "S.R.E. occupata.")
                    return
                # Fuori sessione, livello insufficiente o azioni sensibili:
                # approvazione separata di Marco per questo piano esatto.
                def azione_approvata(azioni=azioni, compito=compito,
                                     screenshot_verifica=screenshot_verifica):
                    self._avvia_piano_controllo(azioni, compito, screenshot_verifica)
                    return "Piano controllo approvato e avviato. STOP resta attivo."
                compito.azione = azione_approvata
                self.controllo.proponi(compito)
                self._salva_registro()
            self._avvisa_approvazione(compito)
            return
        else:
            cartella_testo = self.collegamento.get("cartella_autorizzata")
            if not cartella_testo:
                compito = Compito("Sara chiede: elenco cartella",
                    "Prima scegli la cartella autorizzata nei Permessi, poi rifiuta e chiedi a Sara di riproporre.",
                    lambda: "Nessuna cartella autorizzata.", origine="Sara", sorgente=sorgente, id_remoto=task_id, scade_il=scade)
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
                    azione, origine="Sara", sorgente=sorgente, id_remoto=task_id, scade_il=scade,
                    risultato_dati=lambda: esito)
        with self.blocco:
            if self.controllo.fermato or self.controllo.compito_in_attesa is not None:
                self._invia_risultato_remoto(compito, "fermato", None, "S.R.E. occupata o fermata con STOP.")
                return
            self.controllo.proponi(compito)
            self._salva_registro()
        self._avvisa_approvazione(compito)

    def _mini_sara_in_primo_piano(self) -> bool:
        """Mini visibile E processo overlay vivo: decide da sola."""
        with self._blocco_mini_sara:
            visibile = bool(self._mini_sara.get("visibile"))
        return visibile and mini_sara_attiva()

    def _avvisa_approvazione(self, compito) -> None:
        """Avviso immediato + promemoria dopo 25 s se ancora in attesa.

        0.9.9 (richiesta Marco): se Mini Sara e attiva resta SOLO lei in
        primo piano col fumetto Approva/Rifiuta; la finestra principale
        non viene aperta ne portata davanti, solo suono e lampeggio
        discreto in taskbar. Clic su Sara la apre solo se Marco vuole.
        Se Mini non e attiva (overlay guasto/chiuso), fallback sicuro:
        finestra principale davanti come prima, Mini spostata a sinistra
        per non coprire Approva/Rifiuta.
        """
        solo_mini = self._mini_sara_in_primo_piano()
        if solo_mini:
            self.aggiorna_mini_sara(
                "Marco, serve la tua approvazione: approvi da qui, "
                "resto solo io.", "approvazione")
        else:
            self.aggiorna_mini_sara(
                "Marco, serve la tua approvazione: te la mostro davanti, "
                "Mini Sara non la copre.", "approvazione")
            sposta_mini_per_approvazione()
        def avvisa():
            try:
                # Rivaluta al momento dell'avviso: se Mini muore nel
                # frattempo si torna al fallback finestra principale.
                avvisa_approvazione_in_attesa(
                    solo_mini=self._mini_sara_in_primo_piano())
            except Exception: pass
        threading.Timer(0.1, avvisa).start()
        def promemoria():
            with self.blocco:
                ancora = self.controllo.compito_in_attesa is compito
            if ancora:
                avvisa()
        threading.Timer(25, promemoria).start()

    def controlla_cloud_una_volta(self) -> int:
        """Un giro di poll; ritorna i secondi da aspettare prima del prossimo.

        STOP ferma anche il polling Cloudflare. Su errore o HTTP 429 l'attesa
        raddoppia fino a 5 minuti, poi torna a 15 secondi al primo successo.
        """
        c = self.collegamento
        if not c.get("device_id") or not c.get("segreto"):
            return INTERVALLO_POLL_SECONDI
        try:
            if self.controllo.fermato and not c.get("accoppiato"):
                return INTERVALLO_POLL_SECONDI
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
            compito = risposta.get("compito")
            if self.controllo.fermato:
                # Con STOP si legge solo per rifiutare subito l'Aiutante
                # locale alla sorgente; nessun altro compito viene toccato.
                if isinstance(compito, dict) and compito.get("tipo") == "aiutante_locale":
                    self._compito_remoto(compito)
            else:
                self.pubblica_programmi_sara()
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

    def controlla_ponte_una_volta(self) -> int:
        """Un giro di poll Telefono ponte; ritorna l'attesa prima del prossimo.

        Parallelo e indipendente da Cloudflare: ogni pochi secondi, backoff
        proprio su errore/429. STOP ferma anche questo polling, come quello
        Cloudflare. Senza configurazione non parte nessuna richiesta.
        """
        if not self._ponte_configurato():
            return INTERVALLO_POLL_PONTE_SECONDI
        try:
            risposta = self.trasporto_ponte(
                str(self.collegamento.get("ponte_url", "")),
                str(self.collegamento.get("ponte_token", "")),
                PERCORSO_PONTE_COMPITI, "GET", None)
            self._ponte_ultimo_controllo = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            self._ponte_errore = None
            self._poll_ponte_attesa_secondi = INTERVALLO_POLL_PONTE_SECONDI
            for compito in _estrai_compiti_ponte(risposta):
                if self.controllo.fermato and compito.get("tipo") != "aiutante_locale":
                    continue
                try:
                    self._compito_remoto(compito, sorgente="ponte")
                except Exception:
                    with self.blocco:
                        self.controllo.aggiungi_registro(
                            "Compito Telefono ponte non accettato: formato non valido.")
                        self._salva_registro()
        except Exception as errore:
            codice = getattr(errore, "code", None)
            if codice == 429:
                self._ponte_errore = "Telefono ponte chiede di rallentare (429); riprovo tra poco."
            elif codice in (401, 403):
                self._ponte_errore = "Token Telefono ponte rifiutato: controlla il token nei Permessi."
            else:
                self._ponte_errore = "Telefono ponte non raggiungibile; riprovo da sola."
            self._poll_ponte_attesa_secondi = min(
                INTERVALLO_POLL_PONTE_MAX_SECONDI,
                max(INTERVALLO_POLL_PONTE_SECONDI * 2,
                    self._poll_ponte_attesa_secondi * 2))
        return self._poll_ponte_attesa_secondi

    def avvia_poll_ponte(self) -> None:
        if self._poll_ponte_attivo:
            return
        self._poll_ponte_attivo = True
        def ciclo():
            while self._poll_ponte_attivo:
                attesa = self.controlla_ponte_una_volta()
                time.sleep(attesa)
        threading.Thread(target=ciclo, daemon=True, name="sre-ponte-poll").start()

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
                    "sorgente": compito.sorgente,
                },
                "sistema": stato_sistema(),
                "metriche": metriche_hud(),
                "cartella": self.cartella_scelta,
                "elementi": [e.come_dizionario() for e in self.elementi],
                "nota_elementi": self.nota_elementi,
                "registro": self.controllo.registro[-80:],
                "collegamento": self.stato_collegamento(),
                "ponte": self.stato_ponte(),
                "aiutante_locale": self.stato_aiutante_locale(),
                "screenshot": dict(self.screenshot_meta) if self.screenshot_png else None,
                "controllo": self.stato_sessione_controllo(),
                "mini_sara": {"visibile": self._mini_sara["visibile"],
                              "messaggio": self._mini_sara["messaggio"],
                              "tipo": self._mini_sara["tipo"]},
                "tasto_globale": self.stato_tasto_globale(),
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
        self._ascolto_attivo = True
        self._annulla_ascolto.clear()
        try:
            try:
                testo = ascolta_voce_vosk(annulla=self._annulla_ascolto)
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
        finally:
            self._ascolto_attivo = False
        with self.blocco:
            self.controllo.aggiungi_registro("Voce: comando riconosciuto in italiano.")
            self._salva_registro()
        return {"testo": testo, **self.istantanea()}


    def _percorso_marcatore_aggiornamento(self) -> Path:
        return self.percorso_stato.parent / "aggiornamenti" / "aggiornamento-atteso.json"

    def _percorso_stato_helper(self) -> Path:
        return self._percorso_marcatore_aggiornamento().with_name("stato-helper.json")

    def _leggi_esito_aggiornamento(self) -> Optional[dict]:
        """Dopo il riavvio: successo, fallimento o installazione in corso.

        0.8.1: se Marco riapre manualmente la vecchia versione mentre
        helper/installer lavorano ancora, NON dichiarare fallimento e NON
        cancellare il marcatore: periodo di grazia di 3 minuti e stato
        helper atomico (in-attesa/installazione) vincono.
        """
        marcatore = self._percorso_marcatore_aggiornamento()
        try:
            dati = json.loads(marcatore.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        da = str(dati.get("da", "")); a = str(dati.get("a", ""))
        if not re.fullmatch(r"[0-9]+(\.[0-9]+){1,3}", a):
            return None
        cartella_log = str(marcatore.parent)
        if _versione_tuple(VERSIONE) >= _versione_tuple(a):
            for percorso in (marcatore, self._percorso_stato_helper()):
                try: percorso.unlink()
                except OSError: pass
            return {"successo": True, "da": da, "a": a, "versione": VERSIONE,
                    "messaggio": f"Aggiornamento effettuato con successo: ora sei alla versione {VERSIONE}."}
        stato_helper = ""
        try:
            stato_helper = str(json.loads(
                self._percorso_stato_helper().read_text(encoding="utf-8")).get("stato", ""))
        except (OSError, ValueError):
            pass
        try:
            eta = time.time() - float(dati.get("quando_epoch") or 0)
        except (TypeError, ValueError):
            eta = 999999
        if stato_helper in ("avvio-helper", "in-attesa", "installazione") or eta < 180:
            return {"successo": False, "in_corso": True, "da": da, "a": a,
                    "versione": VERSIONE, "log": cartella_log,
                    "messaggio": (f"Installazione della versione {a} ancora in corso: "
                                  "chiudi S.R.E. e aspetta, non riaprirla manualmente "
                                  "per 2 minuti. Si riaprira da sola.")}
        try: marcatore.unlink()
        except OSError: pass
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
                     "quando": time.strftime("%Y-%m-%d %H:%M:%S"),
                     "quando_epoch": time.time()}), encoding="utf-8")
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
                "Non riaprirla manualmente per 2 minuti e non chiudere il PC.",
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
            self.aggiorna_mini_sara("Grazie Marco, approvato: vado avanti.")
            ripristina_posizione_mini_sara()
            piano_controllo = bool(compito and compito.titolo.startswith("Sara chiede:") and self._controllo_in_corso)
            if compito and not piano_controllo and not (compito.id_remoto and self.screenshot_task_remoto == compito.id_remoto):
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
        self.aggiorna_mini_sara("Va bene Marco, non lo faccio.")
        ripristina_posizione_mini_sara()
        return self.istantanea()

    def stop(self) -> dict:
        self._stop_controllo.set()
        self.sessione_controllo = None
        with self.blocco:
            self._aiutante_generazione += 1
            if self.screenshot_task_remoto:
                compito_shot=Compito("Screenshot", "", lambda: "", origine="Sara",
                                     sorgente=self.screenshot_sorgente_remota or "cloudflare",
                                     id_remoto=self.screenshot_task_remoto)
                self.screenshot_png=None; self.screenshot_meta={}; self.screenshot_task_remoto=None
                self.screenshot_sorgente_remota=None
                self._invia_risultato_remoto(compito_shot, "fermato", None, "Marco ha premuto STOP: screenshot scartato.")
            compito = self.controllo.compito_in_attesa
            self.controllo.stop()
            if compito:
                self._invia_risultato_remoto(compito, "fermato", None, "Marco ha premuto STOP localmente.")
            self._salva_registro()
            dialogo_da_fermare = self._aiutante_in_corso
            dialogo_seq = self._dialogo_seq
        if dialogo_da_fermare:
            self._aggiorna_dialogo_aiutante(
                dialogo_seq, "fermato",
                messaggio="STOP premuto da Marco: risultato non consegnato.")
        self.aggiorna_mini_sara("STOP, Marco: tutto fermo e permessi revocati.",
                                "stop", visibile=False)
        nascondi_mini_sara()
        mostra_finestra_app()
        return self.istantanea()

    def riattiva(self) -> dict:
        with self.blocco:
            self.controllo.riattiva()
            self._salva_registro()
        self.aggiorna_mini_sara("Riattivata, Marco. Attiva Livello 3 quando vuoi vedermi qui.")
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
            elif percorso.path == "/mini-sara":
                self._invia(200, PAGINA_MINI_SARA.encode("utf-8"),
                            "text/html; charset=utf-8")
            elif percorso.path == "/mini-sara-avatar.webp":
                self._invia(200, base64.b64decode(AVATAR_MINI_SARA_BASE64),
                            "image/webp")
            elif percorso.path == "/api/mini-sara":
                self._invia_json(200, app.stato_mini_sara())
            elif percorso.path == "/api/dialogo-aiutante":
                self._invia_json(200, app.stato_dialogo_aiutante())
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
                    risultato["finestra_mostrata"] = mostra_finestra_app()
                elif percorso.path == "/api/mini-sara-sposta":
                    sposta_mini_sara(int(dati.get("dx", 0)), int(dati.get("dy", 0)))
                    risultato = app.stato_mini_sara()
                elif percorso.path == "/api/chiudi-istanza":
                    risultato = app.istantanea()
                    threading.Timer(0.3, chiudi_finestra_app).start()
                elif percorso.path == "/api/riavvia":
                    risultato = app.istantanea()
                    RIAVVIO_RICHIESTO.set()
                    threading.Timer(0.6, chiudi_finestra_app).start()
                elif percorso.path == "/api/ascolta-voce":
                    risultato = app.ascolta_voce()
                elif percorso.path == "/api/avvia-sessione-controllo":
                    risultato = app.avvia_sessione_controllo(
                        int(dati.get("livello", 3)), int(dati.get("minuti", 15)),
                        bool(dati.get("screenshot_verifica", False)),
                        bool(dati.get("foto_schermo_sara", False)))
                elif percorso.path == "/api/chiudi-sessione-controllo":
                    risultato = app.chiudi_sessione_controllo()
                elif percorso.path == "/api/annulla-operazione-file":
                    risultato = app.annulla_ultima_operazione_file()
                elif percorso.path == "/api/imposta-tasto-globale":
                    risultato = app.imposta_tasto_globale(str(dati.get("combinazione", "")))
                elif percorso.path == "/api/imposta-ponte":
                    risultato = app.imposta_ponte(
                        str(dati.get("ponte_url", dati.get("url", ""))),
                        str(dati.get("ponte_token", dati.get("token", ""))))
                elif percorso.path == "/api/prova-ponte":
                    risultato = app.prova_ponte()
                elif percorso.path == "/api/imposta-aiutante-locale":
                    if not isinstance(dati.get("acceso"), bool):
                        raise ValueError("Interruttore Aiutante locale non valido.")
                    risultato = app.imposta_aiutante_locale(dati["acceso"])
                elif percorso.path == "/api/imposta-dialogo-aiutante":
                    if not isinstance(dati.get("mostra"), bool):
                        raise ValueError("Interruttore finestra dialogo non valido.")
                    risultato = app.imposta_mostra_dialogo_aiutante(dati["mostra"])
                elif percorso.path == "/api/dialogo-aiutante-chiusa":
                    risultato = app.segna_dialogo_aiutante_chiusa(dati.get("seq"))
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


def _forza_ridisegno_finestra(hwnd) -> None:
    """Forza il ridisegno completo finestra + figli WebView2 (0.9.2).

    Bug 0.9.1: suono ok, ma andando su S.R.E. la schermata non si
    vedeva finche Marco non riduceva a icona e riapriva: WebView2 non
    ridisegnava dopo il bring-to-front. Invalidate+RedrawWindow su
    finestra e figli, piu un nudge di 1 px e ritorno (saltato se
    massimizzata), equivalgono a quel minimizza/riapri senza farlo fare
    a Marco. Niente reload: stato interfaccia intatto.
    """
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    # 0.9.6: solo invalidazione ASINCRONA, niente chiamate sincrone GUI.
    RDW_INVALIDATE, RDW_ALLCHILDREN, RDW_ERASE = 0x0001, 0x0080, 0x0004
    bandiere = RDW_INVALIDATE | RDW_ALLCHILDREN | RDW_ERASE
    try:
        user32.InvalidateRect(hwnd, None, True)
        user32.RedrawWindow(hwnd, None, None, bandiere)
        # Figli espliciti: il contenuto WebView2 vive in una finestra figlia.
        procedura = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _figlio(figlio, _extra):
            try:
                user32.InvalidateRect(figlio, None, True)
                user32.RedrawWindow(figlio, None, None, bandiere)
            except Exception:
                pass
            return True
        user32.EnumChildWindows(hwnd, procedura(_figlio), 0)
    except Exception:
        pass
    try:
        if not user32.IsZoomed(hwnd):  # massimizzata: niente nudge
            rettangolo = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rettangolo)):
                larghezza = rettangolo.right - rettangolo.left
                altezza = rettangolo.bottom - rettangolo.top
                # SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
                opzioni = 0x0002 | 0x0004 | 0x0010 | 0x0020
                user32.SetWindowPos(hwnd, None, 0, 0, larghezza + 1, altezza, opzioni)
                user32.SetWindowPos(hwnd, None, 0, 0, larghezza, altezza, opzioni)
                user32.RedrawWindow(hwnd, None, None, bandiere)
    except Exception:
        pass

def _hwnd_finestra_app():
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        return ctypes.windll.user32.FindWindowW(None, f"{NOME_APP} v{VERSIONE}") or None
    except Exception:
        return None

def _sicuro_finestra(finestra, metodo: str) -> None:
    try:
        getattr(finestra, metodo)()
    except Exception:
        pass

def mostra_finestra_app() -> bool:
    """Riporta S.R.E. davanti con ShowWindowAsync: mai bloccante.

    0.9.7: True solo se una finestra vera esiste ed e stata mostrata;
    False se il processo e residuo senza finestra (icona cliccata dopo
    aggiornamento): la seconda istanza puo chiedere la chiusura e
    prendere il suo posto invece di sparire in silenzio.
    """
    hwnd = _hwnd_finestra_app()
    if hwnd:
        try:
            import ctypes
            user32 = ctypes.windll.user32
            user32.ShowWindowAsync(hwnd, 9 if user32.IsIconic(hwnd) else 5)
            user32.BringWindowToTop(hwnd)
            _forza_ridisegno_finestra(hwnd)
            return True
        except Exception:
            return False
    finestra = FINESTRA_APP
    if finestra is not None and sys.platform != "win32":
        def _mostra() -> None:
            for metodo in ("restore", "show"):
                _sicuro_finestra(finestra, metodo)
        threading.Thread(target=_mostra, daemon=True).start()
        return True
    return False

def minimizza_finestra_app() -> None:
    """Riduce S.R.E. a icona senza toccare pywebview da altri thread."""
    hwnd = _hwnd_finestra_app()
    if hwnd:
        try:
            import ctypes
            ctypes.windll.user32.ShowWindowAsync(hwnd, 6)  # SW_MINIMIZE
            return
        except Exception:
            pass
    finestra = FINESTRA_APP
    if finestra is not None and sys.platform != "win32":
        threading.Thread(target=lambda: _sicuro_finestra(finestra, "minimize"),
                         daemon=True).start()

def mini_sara_attiva() -> bool:
    """True solo se il processo overlay Mini Sara e vivo."""
    with BLOCCO_PROCESSO_MINI_SARA:
        processo = PROCESSO_MINI_SARA
    try:
        return processo is not None and processo.poll() is None
    except Exception:
        return False

def mostra_mini_sara() -> None:
    """Avvia Mini Sara in processo separato; ritorna subito, sempre.

    Fallback 0.9.6: se l'overlay non parte, S.R.E. continua senza
    Mini e non riprova in loop (cooldown 60 secondi).
    """
    global PROCESSO_MINI_SARA
    with BLOCCO_PROCESSO_MINI_SARA:
        processo = PROCESSO_MINI_SARA
        if processo is not None and processo.poll() is None:
            return
        if time.time() < MINI_SARA_RIPROVA_DOPO[0]:
            return
        indirizzo = INDIRIZZO_MINI_SARA[0]
        if not indirizzo:
            return
        if in_exe():
            comando = [sys.executable, "--mini-sara-overlay", indirizzo]
        else:
            comando = [sys.executable, str(Path(__file__).resolve()),
                       "--mini-sara-overlay", indirizzo]
        opzioni = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, close_fds=True)
        if sys.platform == "win32":
            opzioni["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            PROCESSO_MINI_SARA = subprocess.Popen(comando, **opzioni)
        except Exception:
            PROCESSO_MINI_SARA = None
            MINI_SARA_RIPROVA_DOPO[0] = time.time() + 60

def nascondi_mini_sara() -> None:
    """Termina l'overlay senza aspettarlo nel thread chiamante."""
    global PROCESSO_MINI_SARA
    with BLOCCO_PROCESSO_MINI_SARA:
        processo, PROCESSO_MINI_SARA = PROCESSO_MINI_SARA, None
    if processo is None:
        return
    def _termina() -> None:
        try:
            if processo.poll() is None:
                processo.terminate()
                try:
                    processo.wait(timeout=2)
                except Exception:
                    processo.kill()
        except Exception:
            pass
    threading.Thread(target=_termina, daemon=True,
                     name="mini-sara-chiudi").start()

def dialogo_aiutante_attiva() -> bool:
    with BLOCCO_PROCESSO_DIALOGO_AIUTANTE:
        processo = PROCESSO_DIALOGO_AIUTANTE
    try:
        return processo is not None and processo.poll() is None
    except Exception:
        return False

def mostra_dialogo_aiutante() -> bool:
    """Apre/riusa finestra dialogo separata; ritorna subito, sempre."""
    global PROCESSO_DIALOGO_AIUTANTE
    with BLOCCO_PROCESSO_DIALOGO_AIUTANTE:
        processo = PROCESSO_DIALOGO_AIUTANTE
        if processo is not None and processo.poll() is None:
            return True
        indirizzo = INDIRIZZO_DIALOGO_AIUTANTE[0]
        if not indirizzo:
            return False
        if in_exe():
            comando = [sys.executable, "--dialogo-aiutante", indirizzo]
        else:
            comando = [sys.executable, str(Path(__file__).resolve()),
                       "--dialogo-aiutante", indirizzo]
        opzioni = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, close_fds=True)
        if sys.platform == "win32":
            opzioni["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            PROCESSO_DIALOGO_AIUTANTE = subprocess.Popen(comando, **opzioni)
            return True
        except Exception:
            PROCESSO_DIALOGO_AIUTANTE = None
            return False

def chiudi_dialogo_aiutante() -> None:
    """Termina finestra dialogo senza aspettarla nel thread chiamante."""
    global PROCESSO_DIALOGO_AIUTANTE
    with BLOCCO_PROCESSO_DIALOGO_AIUTANTE:
        processo, PROCESSO_DIALOGO_AIUTANTE = PROCESSO_DIALOGO_AIUTANTE, None
    if processo is None:
        return
    def _termina() -> None:
        try:
            if processo.poll() is None:
                processo.terminate()
                try:
                    processo.wait(timeout=2)
                except Exception:
                    processo.kill()
        except Exception:
            pass
    threading.Thread(target=_termina, daemon=True,
                     name="dialogo-aiutante-chiudi").start()

def sposta_mini_sara(dx: int, dy: int) -> None:
    """Delta trascinamento: aggiorna solo la richiesta di posizione.

    L'overlay la applica da solo al prossimo poll (coalescing); nessun
    thread azioni aspetta mai la finestra Mini.
    """
    dx = max(-500, min(500, int(dx))); dy = max(-500, min(500, int(dy)))
    if POSIZIONE_MINI_SARA[0] is None:
        POSIZIONE_MINI_SARA[0] = max(0, (LARGHEZZA_SCHERMO[0] or 1920) - 348)
        POSIZIONE_MINI_SARA[1] = 462
    _vai_mini_sara(POSIZIONE_MINI_SARA[0] + dx, POSIZIONE_MINI_SARA[1] + dy)

def _vai_mini_sara(x: int, y: int) -> None:
    POSIZIONE_MINI_SARA[0], POSIZIONE_MINI_SARA[1] = int(x), int(y)
    RICHIESTA_POSIZIONE_MINI_SARA.update(
        x=int(x), y=int(y), seq=RICHIESTA_POSIZIONE_MINI_SARA["seq"] + 1)

def sposta_mini_per_approvazione() -> None:
    """Mini Sara non copre mai Approva/Rifiuta: si sposta a sinistra."""
    if POSIZIONE_MINI_SARA[0] is None:
        return
    larghezza = LARGHEZZA_SCHERMO[0] or 1920
    if POSIZIONE_MINI_SARA[0] > larghezza // 2:
        POSIZIONE_MINI_PRIMA_APPROVAZIONE[0] = POSIZIONE_MINI_SARA[0]
        POSIZIONE_MINI_PRIMA_APPROVAZIONE[1] = POSIZIONE_MINI_SARA[1]
        _vai_mini_sara(16, POSIZIONE_MINI_SARA[1])

def ripristina_posizione_mini_sara() -> None:
    if POSIZIONE_MINI_PRIMA_APPROVAZIONE[0] is None:
        return
    x, y = POSIZIONE_MINI_PRIMA_APPROVAZIONE
    POSIZIONE_MINI_PRIMA_APPROVAZIONE[0] = None
    POSIZIONE_MINI_PRIMA_APPROVAZIONE[1] = None
    _vai_mini_sara(x, y)

def avvisa_approvazione_in_attesa(solo_mini: bool = False) -> bool:
    """Avviso approvazione; con solo_mini la finestra NON si apre.

    Marco puo stare guardando altro: senza avviso non capisce che S.R.E.
    aspetta la sua approvazione (0.9.1). Niente toast WinRT: da app non
    impacchettata richiede registrazione AppUserModelID e spesso non
    compare; suono, primo piano e FlashWindowEx sono nativi e affidabili.
    0.9.2: dopo il primo piano forza il ridisegno WebView2, cosi la
    schermata Approva si vede subito senza minimizza/riapri.
    0.9.9: solo_mini=True (Mini Sara attiva col fumetto Approva/Rifiuta)
    = solo suono + lampeggio discreto in taskbar, MAI ShowWindow/
    BringWindowToTop/SetForegroundWindow sulla finestra principale.
    """
    if sys.platform != "win32":
        return False
    try:
        import winsound
        winsound.Beep(880, 180)
        winsound.Beep(1175, 240)
    except Exception:
        pass
    # 0.9.6: niente restore/show pywebview sincroni da thread poll.
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, f"{NOME_APP} v{VERSIONE}")
        if not hwnd:
            return False
        if not solo_mini:
            # SW_RESTORE se ridotta a icona, SW_SHOW altrimenti (non
            # stravolge una finestra massimizzata). Con Mini attiva
            # (solo_mini) la finestra resta com'e: decide Marco col
            # clic su Sara se aprirla.
            user32.ShowWindowAsync(hwnd, 9 if user32.IsIconic(hwnd) else 5)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            _forza_ridisegno_finestra(hwnd)
        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND),
                        ("dwFlags", wintypes.DWORD), ("uCount", wintypes.UINT),
                        ("dwTimeout", wintypes.DWORD)]
        # FLASHW_ALL | FLASHW_TIMERNOFG: lampeggia finche non torna in primo piano.
        info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x00000003 | 0x0000000C, 0, 0)
        user32.FlashWindowEx(ctypes.byref(info))
        return True
    except Exception:
        return False


def chiudi_finestra_app() -> None:
    """Chiude la finestra in modo pulito: WebView2 rilascia le DLL temporanee
    e PyInstaller rimuove la cartella _MEI senza errore."""
    nascondi_mini_sara()
    chiudi_dialogo_aiutante()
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
param([string]$Setup, [string]$ExeAttuale, [string]$Log, [string]$HelperLog, [string]$Stato)
$ErrorActionPreference = 'Stop'
function Scrivi-Log([string]$Testo) {
  try { Add-Content -LiteralPath $HelperLog -Encoding UTF8 -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $Testo) } catch {}
}
function Scrivi-Stato([string]$Valore, [int]$Codice = -1) {
  try {
    $temporaneo = $Stato + '.tmp'
    $json = @{ stato = $Valore; codice = $Codice; quando = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') } | ConvertTo-Json -Compress
    Set-Content -LiteralPath $temporaneo -Encoding UTF8 -Value $json
    Move-Item -LiteralPath $temporaneo -Destination $Stato -Force
  } catch {}
}
function Internal-Libera([string]$CartellaApp) {
  $internal = Join-Path $CartellaApp '_internal'
  foreach ($p in (Get-Process -Name msedgewebview2 -ErrorAction SilentlyContinue)) {
    try { if ($p.Path -and $p.Path.StartsWith($CartellaApp, [StringComparison]::OrdinalIgnoreCase)) { return $false } } catch {}
  }
  # 0.9.1: NON aprire ogni DLL con condivisione nessuna: file mappati o
  # controllati dall'antivirus facevano risultare _internal sempre occupata
  # e l'helper andava in timeout senza installare. Bastano i processi:
  # l'installer rinomina exe/_internal aspettando fino a 300 secondi.
  return $true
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
  Scrivi-Stato 'in-attesa'
  Scrivi-Log 'Helper avviato: aspetto uscita completa S.R.E. e sblocco _internal/WebView2.'
  $limite = (Get-Date).AddMinutes(10)
  $libero = $false
  while ((Get-Date) -lt $limite) {
    $vivo = $false
    foreach ($p in (Get-Process -Name SRE -ErrorAction SilentlyContinue)) {
      try {
        if ($p.Path -ieq $ExeAttuale) {
          # 0.9.7: Mini Sara e lo stesso SRE.exe con --mini-sara-overlay:
          # non deve tenere bloccato l'aggiornamento ne la riapertura.
          $cmd = ''
          try { $cmd = (Get-CimInstance Win32_Process -Filter ("ProcessId=" + $p.Id)).CommandLine } catch {}
          if ($cmd -notlike '*--mini-sara-overlay*') { $vivo = $true }
        }
      } catch {}
    }
    if (-not $vivo) {
      if (-not (Test-Path -LiteralPath $ExeAttuale)) { $libero = $true; break }
      try {
        $fs = [IO.File]::Open($ExeAttuale, 'Open', 'ReadWrite', 'None')
        $fs.Close()
        if (Internal-Libera (Split-Path -Parent $ExeAttuale)) { $libero = $true; break }
      } catch {}
    }
    Start-Sleep -Milliseconds 500
  }
  if (-not $libero) {
    Scrivi-Log 'Timeout: S.R.E. ancora aperta o file bloccati; setup NON lanciato.'
    Scrivi-Stato 'fallita' 2
    Ripristina-Pendente
    exit 2
  }
  Scrivi-Stato 'installazione'
  Scrivi-Log 'S.R.E. chiusa e file liberi: lancio installer silenzioso nella cartella attuale.'
  $cartellaApp = Split-Path -Parent $ExeAttuale
  $argomenti = @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/CLOSEAPPLICATIONS',('/DIR="' + $cartellaApp + '"'),('/LOG="' + $Log + '"'))
  $processo = Start-Process -FilePath $Setup -ArgumentList $argomenti -Wait -PassThru
  Scrivi-Log ('Installer terminato, codice uscita ' + $processo.ExitCode + '.')
  if ($processo.ExitCode -ne 0) {
    Scrivi-Stato 'fallita' $processo.ExitCode; Ripristina-Pendente
    # Mai lasciare Marco senza S.R.E.: riapri la versione precedente.
    if (Test-Path -LiteralPath $ExeAttuale) { Start-Process -FilePath $ExeAttuale }
    exit $processo.ExitCode
  }
  # 0.9.1: riapertura esplicita, non solo affidata alla sezione Run
  # dell'installer (non si riapriva: 0.8.1->0.9.0 installata a mano).
  # 0.9.7: riapertura verificata. Se il processo lanciato muore subito
  # o resta solo l'overlay Mini Sara, riprova una volta e registra.
  for ($tentativo = 1; $tentativo -le 2; $tentativo++) {
    $giaAperta = $false
    foreach ($p in (Get-Process -Name SRE -ErrorAction SilentlyContinue)) {
      try {
        if ($p.Path -ieq $ExeAttuale) {
          $cmd = ''
          try { $cmd = (Get-CimInstance Win32_Process -Filter ("ProcessId=" + $p.Id)).CommandLine } catch {}
          if ($cmd -notlike '*--mini-sara-overlay*') { $giaAperta = $true }
        }
      } catch {}
    }
    if ($giaAperta) { Scrivi-Log 'S.R.E. risulta aperta dopo installazione.'; break }
    $proc = Start-Process -FilePath $ExeAttuale -PassThru
    Scrivi-Log ('S.R.E. riaperta dall helper dopo installazione, tentativo ' + $tentativo + '.')
    Start-Sleep -Seconds 4
    if (-not $proc.HasExited) { break }
    Scrivi-Log ('Processo S.R.E. uscito subito, codice ' + $proc.ExitCode + '.')
  }
  Scrivi-Stato 'riuscita' 0
} catch {
  Scrivi-Log ('Errore helper: ' + $_.Exception.Message)
  Scrivi-Stato 'fallita' 1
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
        # Stato scritto PRIMA del lancio: se l'helper muore subito, alla
        # riapertura si distingue "mai partito" da "ancora al lavoro".
        stato_helper = setup.with_name("stato-helper.json")
        try:
            stato_helper.write_text(json.dumps(
                {"stato": "avvio-helper", "codice": -1}), encoding="utf-8")
        except OSError:
            pass
        # Niente DETACHED_PROCESS con CREATE_NO_WINDOW: la combinazione
        # annulla il no-window e il figlio resta senza console.
        bandiere = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        processo = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-File", str(helper),
             "-Setup", str(applicato),
             "-ExeAttuale", str(Path(sys.executable).resolve()),
             "-Log", str(log), "-HelperLog", str(helper_log),
             "-Stato", str(stato_helper)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, cwd=str(Path.home()),
            env=_ambiente_senza_pyinstaller(), creationflags=bandiere,
            close_fds=True)
        # Verifica che l'helper sia davvero partito (stato in-attesa):
        # se muore subito, ripiego diretto sull'installer, che aspetta
        # da solo la chiusura rinominando exe/_internal (PrepareToInstall).
        for _ in range(15):
            time.sleep(0.2)
            try:
                stato = json.loads(stato_helper.read_text(encoding="utf-8")).get("stato")
            except (OSError, ValueError):
                stato = ""
            if stato in ("in-attesa", "installazione", "riuscita"):
                return True
            if processo.poll() is not None:
                break
        if processo.poll() is None:
            return True  # vivo ma lento a scrivere lo stato: non duplicare
        scrivi_registro(["Aggiornamento: helper morto subito, lancio diretto installer."])
        subprocess.Popen(
            [str(applicato), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
             "/CLOSEAPPLICATIONS",
             f'/DIR="{Path(sys.executable).resolve().parent}"',
             f'/LOG="{log}"'],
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

def _messaggio_errore_finestra(dettaglio: str) -> None:
    """Messaggio chiaro in italiano se WebView2 non parte (0.9.7).

    Mai ripiego silenzioso in Chrome: Marco deve vedere S.R.E. come app
    oppure un errore comprensibile, non una pagina con token in URL.
    """
    testo = ("S.R.E. non e riuscita ad aprire la sua finestra.\n\n"
             "Non ho aperto Chrome al suo posto. Riprova dall'icona S.R.E.; "
             "se succede ancora, riavvia il PC e riprova.\n\n"
             f"Dettaglio tecnico: {dettaglio}")
    try:
        scrivi_registro([f"Avvio finestra app fallito: {dettaglio}"])
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, testo, "S.R.E. - Sara Radiance Entity", 0x10)
            return
        except Exception:
            pass
    print(testo)


def apri_finestra_propria(indirizzo: str) -> bool:
    """Finestra S.R.E. senza browser (WebView2 via pywebview). True se usata.

    0.9.7: eccezioni mai inghiottite in silenzio. Primo tentativo col
    profilo WebView2 abituale; se fallisce prima di mostrare la finestra,
    secondo tentativo con profilo pulito (profilo bloccato/corrotto da un
    processo residuo era la causa del ripiego in Chrome). Se fallisce
    anche quello: messaggio chiaro, nessun browser.
    """
    try:
        import webview
    except Exception as errore:
        _messaggio_errore_finestra(f"pywebview non disponibile ({type(errore).__name__}: {errore})")
        return False
    global FINESTRA_APP
    base_profilo = percorso_registro().parent
    profili = [base_profilo / "webview",
               base_profilo / f"webview-pulito-{int(time.time())}"]
    ultimo_errore = ""
    for indice, profilo in enumerate(profili):
        try:
            FINESTRA_APP = webview.create_window(
                f"{NOME_APP} v{VERSIONE}", indirizzo,
                width=1280, height=800, min_size=(900, 560),
                background_color="#1a0f08",
            )
            # Mini Sara: NESSUNA seconda finestra WebView2 qui.
            # L'overlay parte solo col Livello 3, in processo separato.
            try:
                schermo = webview.screens[0]
                larghezza_schermo, altezza_schermo = int(schermo.width), int(schermo.height)
            except Exception:
                larghezza_schermo, altezza_schermo = 1920, 1080
            LARGHEZZA_SCHERMO[0] = larghezza_schermo
            POSIZIONE_MINI_SARA[0] = max(0, larghezza_schermo - 330 - 18)
            POSIZIONE_MINI_SARA[1] = max(0, altezza_schermo - 560 - 58)
            INDIRIZZO_MINI_SARA[0] = indirizzo.replace("/?", "/api/mini-sara?", 1)
            INDIRIZZO_DIALOGO_AIUTANTE[0] = indirizzo.replace(
                "/?", "/api/dialogo-aiutante?", 1)
            icona = cartella_risorse() / "SRE.ico"
            profilo.mkdir(parents=True, exist_ok=True)
            inizio = time.time()
            webview.start(icon=str(icona) if icona.exists() else None,
                          storage_path=str(profilo), private_mode=False)
            # Uscita immediata senza errore = finestra mai apparsa:
            # riprova col profilo pulito invece di dare tutto per fatto.
            if time.time() - inizio < 2 and indice == 0 and not RIAVVIO_RICHIESTO.is_set():
                ultimo_errore = "finestra chiusa subito senza errore (profilo WebView2 bloccato?)"
                try:
                    scrivi_registro([f"Avvio finestra: {ultimo_errore}; riprovo con profilo pulito."])
                except Exception:
                    pass
                continue
            return True
        except Exception as errore:
            ultimo_errore = f"{type(errore).__name__}: {errore}"
            try:
                scrivi_registro([f"Avvio finestra tentativo {indice + 1} fallito: {ultimo_errore}"])
            except Exception:
                pass
            FINESTRA_APP = None
    _messaggio_errore_finestra(ultimo_errore or "errore sconosciuto")
    return False

def main() -> int:
    if "--dialogo-aiutante" in sys.argv:
        indice = sys.argv.index("--dialogo-aiutante")
        if indice + 1 >= len(sys.argv):
            return 2
        return esegui_dialogo_aiutante(sys.argv[indice + 1])
    if "--mini-sara-overlay" in sys.argv:
        # Processo separato Mini Sara (0.9.6): mai istanza singola/server.
        indice = sys.argv.index("--mini-sara-overlay")
        if indice + 1 >= len(sys.argv):
            return 2
        return esegui_overlay_mini_sara(sys.argv[indice + 1])
    if "--prova-avvio" in sys.argv:
        pagina = _leggi_risorsa("interfaccia.html")
        if b"Sara Radiance Entity" not in pagina:
            return 2
        if TITOLO_FINESTRA_DIALOGO != "Aiutante locale — dialogo Sara":
            return 4
        if "Mini Sara" not in PAGINA_MINI_SARA or len(AVATAR_MINI_SARA_BASE64) < 10000:
            return 3
        base64.b64decode(AVATAR_MINI_SARA_BASE64, validate=True)
        base64.b64decode(AVATAR_MINI_SARA_PNG_BASE64, validate=True)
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
                    # 0.9.7: se il processo residuo non ha finestra vera
                    # (dopo aggiornamento/blocco), chiedigli di chiudersi e
                    # prendi il suo posto con una finestra nuova.
                    base_url, _, query = indirizzo.partition("?")
                    mostrata = False
                    try:
                        richiesta = urllib.request.Request(base_url + "api/mostra-finestra?" + query, data=b"{}", method="POST")
                        richiesta.add_header("Content-Type", "application/json")
                        risposta = json.loads(urllib.request.urlopen(richiesta, timeout=3).read() or b"{}")
                        mostrata = bool(risposta.get("finestra_mostrata"))
                    except Exception:
                        mostrata = False
                    if mostrata:
                        return 0
                    try:
                        richiesta = urllib.request.Request(base_url + "api/chiudi-istanza?" + query, data=b"{}", method="POST")
                        richiesta.add_header("Content-Type", "application/json")
                        urllib.request.urlopen(richiesta, timeout=3).read()
                    except Exception:
                        pass
                    for _ in range(40):
                        time.sleep(0.25)
                        try:
                            blocco_istanza.bind((HOST_LOCALE, 47833)); blocco_istanza.listen(1); break
                        except OSError:
                            continue
                    else:
                        return 0
                else:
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
    app.avvia_poll_ponte()  # parallelo: senza configurazione non chiama nulla
    threading.Thread(target=app.controlla_aggiornamenti, daemon=True, name="sre-update-check").start()
    token = secrets.token_urlsafe(24)
    coda: queue.Queue = queue.Queue()
    server = crea_server(app, token, coda)
    porta = server.server_address[1]
    indirizzo = f"http://{HOST_LOCALE}:{porta}/?token={token}"
    INDIRIZZO_MINI_SARA[0] = indirizzo.replace("/?", "/api/mini-sara?", 1)
    INDIRIZZO_DIALOGO_AIUTANTE[0] = indirizzo.replace(
        "/?", "/api/dialogo-aiutante?", 1)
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
            if in_exe():
                # 0.9.7: MAI Chrome silenzioso con token in URL. Il
                # messaggio chiaro e gia stato mostrato; uscita pulita
                # (overlay Mini Sara compreso) cosi l'icona riparte da zero.
                nascondi_mini_sara()
                chiudi_dialogo_aiutante()
            else:
                # Solo sviluppo: browser predefinito.
                webbrowser.open(indirizzo)
                while filo.is_alive():
                    time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        nascondi_mini_sara()
        chiudi_dialogo_aiutante()
        server.shutdown()
        server.server_close()
        try:
            (percorso_registro().parent / "sessione.txt").unlink(missing_ok=True)
        except OSError:
            pass
    if RIAVVIO_RICHIESTO.is_set():
        time.sleep(0.5)  # lascia rilasciare le DLL a WebView2
        riavvia_con_aggiornamento_exe()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
