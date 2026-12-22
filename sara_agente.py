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


VERSIONE = "0.7.9"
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
    "eNrtfdtyI0eW2Ht/RaqkHgESUARAghewSbnVas20Q5feZkuzdqtXXQQSZE0XqjBVBXa3SEboxX702uFdr70xG96wHRPj2H1w+MUO"
    "z8NGSH+iH7A/weeSmZVZlQWC0jjWDzMbqyaqMk+ezDz3PCfr3lsfff7g6T97/FCcl4vk+M49/EckUXp2FMRlgA9kNIN/FrKMxPQ8"
    "ygtZHgWrct7fD/TjNFrIo+Ailq+WWV4GYpqlpUyh2at4Vp4fzeRFPJV9+tETcRqXcZT0i2mUyKMhAinjMpHHJ+GT8GEofvj2L8RJ"
    "lEfiSTSLo3QqxcMUGry5t8XN7twryjf4rxDvXZ5mr/tF/E2cnk1Os3wm8z48uYZXkzzLykv4Q4h+P1qc5tHk7fn8dH9ndtjvZ3mG"
    "v2YH+xH8muZyQW/nu3IffhfR6WkMD+T+dPcgOlQwllGayiTJJvnZadTZ2e6NRr39Xngw6B5WL0f8dnzQ297uDXd64f5+VwNA/FTv"
    "0XjcG+7v9Pb2euF4jAAuJCA/eXt/LrejAfzOs6IAHOVge2d0ihBwTrg1vdNs9uZyEeVncToZHC7itH8u47PzcjIcDO4enkbTl2d5"
    "tkpnk7eHu4PTwc7hNEuyfHIR5R01VYXRHDapP48WcfJmEpzIs0yKLx4FveJNUcpFfxX3iigt+oXM4zkOTuPO4mKZRG8mZ3k8O4S/"
    "YFdjaF1MprDdMq+hc3F+mMHE5kn2anIez2YyRUBb74nHUTLNCugTTzMx3J0cTETybrxYRDApKaLlMs8uIqCr738HlChOo0KKi7iI"
    "LyIRiXJVlpkopucyX2QhzUQ8hWexiMVFBFOFfwBnIeE30mGeJUkschnBf4ssha7ZRQ5DZEWJjaYZDJZmDMdAmMGrQi6WcQZ/FvIs"
    "jaAx7vC7EcxzmceLKBTvbUGvcIlzuQRwQNVZOsllAm0v5CFR+wQWpIMr8ao33NsL9/YvzruHUbGU07KfQ7tsMtzdOuD9QGQjmH/e"
    "L98s5SROE/iBxC3rq+js8iiCfd5nENXzPmB4JtWuF7DVs6xrdSOwRDGiRjZ9MxO1pQwY2ew8mgEKAzEQu4Pla0GUPOjh/4W74y7R"
    "CO5NeomUBfjDDsXlIZHZK6aJvcHgULFpDsy9Kibh3vTXr9SzyRCgFlkSzwTjTRyjqHUZzWbI5cAv0EOE+9hvusoLoO1lFhOqHkqn"
    "NdQUGY7G9XWaYIMo758hPjDhznB/MJNnPZrcwaA3HvWGu8Dl4y4/2h32tnd6wxE9suY8Occ9mqRZ2ZkAxUSniZx1L+dxAnhNTnMc"
    "P5VF0RmGw3272zybroo+Ejf0uMxWJeIz2a4tBMir7qF62c/mcxDBk9HytQVHj3mZLaMpCMtJuDPSywNI9SMQTq/k7JoploVVRbTR"
    "KYy2KqVNWDyybtvdZI/crR3iDpltO8BdG/JmW7SET8Qo3MF/bILaGXV7BDNOYbJAcjjuQBjpORru9YbbIH9HA6brWZ4t+3q9k1Xe"
    "GS9fdyvGiVZl5kxenI+MFAXATFZMrMQb0yRaLDtDGLYHbAvvekOCmMgShugXuMw4r+G+XPDsS/m67Jc5CM15li8mq+VS5lMQXQ5Z"
    "4k4SHqUsyuzSfsVqp06yO+MWpPZHhNQuIEUAo29gJ2MjoeeJfH2I/+m/Amk3wf8cnsEfaqI89X6ZLZkFLRCGi6HzZCiGYmd0d1Mc"
    "WHJf3sxfb08P5uPpqPf2npztHAy7apHeHu5tj4dTLSTUw9MDOT8d0AigjOJVudEIu3K0M9zvvb2zNxwPZmYEVPuzEQE7RVrI+9HZ"
    "WZzlaMOkpY8pEjkvJ2OQkrhaw+0QlqPaZvoLRL78004f2nQPv+nH6QxWbmfIZKE3JM1SCcv+ms2gyXj3bpOltP63ZscUv9Pb3UHB"
    "g1LHx2ssDg2z7RlmqxFT2z6OzT565D3zaINDARPQqWepawEQje1rivKtcCjzPMvlpbvH8/l+tBc1Zj4EK2v7oDdCGbzTVTDzPKpt"
    "mpohSRnXCFm+vr3kOjiAXmt0Lu/JoDcc9NDEG7fidTyLLy5t84z3fnD30DPgTZrpgMmajdieMl+7TIpMsQRdhDuFkCB3CKl5VMS1"
    "tbpRQux4JeGAJCETyo5m+CZ4AZIxvVy/5J7JG9IdsnrfRRyMLhuP140Gz0sQCbr1sCY9FE+pXyh3FPu3gQNoYGq2wlNehCVOwIuo"
    "WTksDS9Ar/8BBcpgvUAZ+QTKRmz1/49Eub7DDsKHyEuiWIEKhd2REzLTpSjKqMy2sjzKyTCvbHS0zI3/wHY5syP1aNuCvUG4x5sw"
    "BoQ1d472gAjvHqop7tAbvQej2h4QD3mk4K9W4F3M3/SVIzxBc0H2T2X5SoIoIS4jw7fO87Qc2+gc9sA1PBjdZHbVOcnIEbNx28pc"
    "3tC8sel4dzzw+W/2yoI9tUprdgy5st16y3AO/hr6dJ4e5Ow2eohiAVar10SysRyDT/HqHFafbDIJbIGSjIChkziTbbs/GoWKBXfD"
    "QbX7QxByP3H3aX9JkN20wbueDW5ECHbGLVrKEZyjEYlMz37xMjTMOg4eKI2k0XBsDxJFyyiHWW1CacTQ4GOtUR8joz4OfftKAJub"
    "2dDFZGqbh8D88bKIi+ZktSjfwFrci3bAkQZrcTaaVtZiM2piyTHtmgyUe2JzphZkj3OQUek3GLgo4jQuYEm1MDvDgESJgYW6JDMx"
    "Bh1iUEAuiW7RjVWqY4/+5C2EH7uGbnf3kbY13Q7Hfjqsgli7Sp3nYDdc2oGhn8sMHIWoFzyNF7IQn8lX4km2iNKgR4EhK5Jkb/Ye"
    "bPaQPY3e9oDcJkdrDPeVAwJki0QzYIVPOIDIRE+ZnJkEFqxP0T6t7bjTPnUytD84dOJSlpvjR481lBF69WFFUnOjNpDmuxWz6zAk"
    "EOCC2HoGf0oPX4/2u3oKujnwumcdyCyZJBEsxvQ8TmYeccssQbJoQtEGhhGX5NPJy5ulDGLjMwFcJt8zzF0jECaHxlKPcKkPmO33"
    "m4SwPdaM8lk2q6J0S1D+sUjxUS38VlPy0MSn3Q3hjxRzHKCN5cbdapNFc4zd+KYlRoZYj62xpvU8i3MASxEzGH2R+jQCQa6TkXpn"
    "7Zx64q52g3UxLJ5UEmwa59NEiqgUgKDYHt/tNfZ2e0eFryqOH3XF3uiuo1h81GHiLPttcZaR38SjoAobHxU6u7u9XTD0Bnvd3oBD"
    "eGLI/9h24DZHyGhzOa522QS9UwOtqXiAoAdiFI68Q4/HFWwRxrAV0WWDaHdJfNEIvVGTav0BHYJ4emkHVkZrjK59lj97HuE4ruCR"
    "M1UHcID9d5mnRm2qtBH4dBDTQgYHCZdTVizbQ/JEoMH2INy5a7FO1RZ2XnLr3YFuPdq3W+9arfE/QO6g2cDiY6NrHB4ok3sfNsMo"
    "ryGCcPwsng6d3FQLHF5kUz3+mAw1AjUKD8YVBtsWBrk8Q6WrRt/eQR2JXfZG0Mz0GFg9wOVYoNzlHuM9bSRCjx23BwuuB4Btmkag"
    "uVG5kwgz/oqaumDPBRCJwTqx1T1LMdXMBFsvc7Vt47HxES0LdYeeq73dHgOXWap+9yZVv6f1HY9Zwn9gxAaRjokHBkSlo2HdNdgD"
    "16AmyQnqTIInDoZN5vAB6+KNYp3rFHYVbDQGIYcuovTNq3OZS603wVgCv7spV7X5sDtmo4PddLAcQVRH7au/c0AOoXf1d+nXrVdf"
    "jXnZtFt2rPDsxEFQYDDplnbJ8MeYJWOPWXI7Y8pgXPrct2urwaw6yqxbMNZ4HofUs/N47Oczjfy+yC7jvO0L6g9uDOq7gYo4nXOg"
    "wmV/eUFBJSlOnn7+uMn2ytfFJW7zUUnEMT0aabe/a8cnDlwC3Hc9VKYr+E8flnuJtkyfjZQCTyYX0WvQucN53hV4PlL9p6KdNlum"
    "3aXdu13MYti0MZk9+ayo7WSHNnyVlPECRE3lxlqPVfhAr8Rpkk1fNjS3/zin9STHywENdaxEn+adkTHpFWLIxz/ayd1QQjIbArls"
    "4vvOBzs7YOO9fboz2h7ua3uCUGwZjs16y4KpLyOsYu3ElvbTM21bOtXOApreiDoDUm79Bqug8w1gQ5BNAUn4d5lnc3atgFmVu5FE"
    "4hfZQgpgjjjNimjCGQFFPJPAp6KQdDbWE6fA4bNpvlqcAl8vV0mBzjpAhhUFM0MnBQC1FLI0Rk9ouJj+JKWCfygSob81C29X3iz5"
    "vA5vDG48loB9HA1I1ehzCY1LGAEZW/H/NbJhuHdXgFhQspxW4HIDx8dSYBphMGcpKnRQV0RKybb7o9sm6rXZYT0Y+DD34dg6rN8Z"
    "oNo9qM7q9WRECDwKrnR2eQtXli2iIXsF28braYoU1/JuiANNxnVcvALLxs/JqFgngBp4GXOrzqY766Rdw5Vx0FbhxI1ioWwAWgoe"
    "2aKxu81wo0Uf7bFIy0uuVAgR3V6b2bn2zGKvsmLsmWpPtH4MaJHscODr+BOCkI2NVJFIj6Okw442YcF6fQOyEg9bOerrvobpoAyU"
    "/SRqSUVoieJWQVybo8lRWWNXbg8qu5Joard5nDRWORoorvtKXG8ieexItnX8O3AEYB9zLqIy2oxmD5pUtc+KjFj4sGlQtwmyQddv"
    "M41Hve0B5RKZI+Qy7WtVctlyqFEpoMtbkHblOt0IVriATYCjvox2Bs3G0rJhaXskEKm9JtX7kQhBdK5msfY3Sd/qZJ+3desH5CDB"
    "00snIaiupcCLreUPqKQTHUTA01b1BpFkjHj8ZjRR+YtMLaqX+lWRK0bH7QHpt9H2OECJeV2XKkwyGNhRkiRaFnKi/7j5dI/AnffK"
    "2WVdFBsS57AaB+42J/GhznKF1S3jaZQo2MDmaxy28rxBaDfrtoYKG61RYa27x4dzLjHYqhYIBqYaFb1FBsYg8kqLIdx0JV15Nvbq"
    "H5sHwVHsGy6sgk+1k4/KANRBjB0+A/GcfBjB9QfMLsO4G6ZWeyIWu8Y0oEZ84n7zeQPadzemHPgFpw1msL/5nMaeOfHhdFTAWhm0"
    "a5kjteDz0MpWHFJkZw+ADmhGnNqXA7g85oMXi7dHIQq7Bm47HGljSTmox3Mt2Uf4gt0cbZrk11RtLpzGkTDYIZxVarWJ0+Wq5CYj"
    "aDLa0RJL61sn27f12HRN9tSt4gU+a89KCa4hn0SnMnGXy3JSPKq/9VR6o7iXCVHfiqBGbQS1pwjKnAdDr6z0xIroJHqyc1fsVX7k"
    "bs2PXOOy7elQiz+iYw4GMefY2SGOztcjOqzjjG5t5vySiBKNnN9d73TZbXVp3tPMsUZuVCt4FtljPPiA2gcxXpwp1nBMgkNLF2en"
    "v8IjxXlcTlT6vpObP2jmuxsirQ2m83edyG+alVHfNLwpk+yAA4MbpJINVcmByhzbv+s5hFwb4bvh1NA2fW9OHBntWxn9G5i0DZug"
    "Laq0edoIneMgna1yKTDxD49poIEUKMnB4rCjt3hKEIk5sHhs5aiZsxwGE607lj44vMkFuSHIur9J3pCJoPgWtb42LW6BmY4+KFIB"
    "LR2MtvPmKIyl7Vg85vOlFY6d8NBAWBkF69KFasjgKulDvZ1tc1JjYTMcIQYNbFrO4NdlVqnklHUG4J6FJzT7J6aUR3SqBM2DAQoa"
    "LkmzTndtIX3NL3W+j53A4WnWzJXzNFI5cPU3161o7u5YaJrMIw/k+qllr3mSpnycnbu6ixsW1Xu1O9IN/mhm/tHM/KOZ+Y9kZtas"
    "jabIuLelKm/vbamiYCwKhX9m8YUAfIviKKByyEDEM/NnlMdRn1boKFAlvr7y3gALem1IRtqLuhIKdKnwd//DC4pKiJMM64vvbQHE"
    "TSCzRgmOf/jNb8Un1FXgn78EjZ29KiowaWTAsGitTZDPiQQjSHOCTswAuh/HgwMxi3C9YbGPgkW0XEbB8af4j7iAt/e2uI8LwOqh"
    "oxrB8X0EF5ff/+2NfTB5Jzj+OMZluaGpDkQEx48WWCrL1qnd7d4WLMXxndrSWjqJiYD/VOOgwjum/xpywWRwWPW/+nMgLnzLjaqu"
    "T7FOTk0ywg1XRWq6SFiqfuofNQ5qw+OLCpQOdQfHg3Av3NZjAbiqzTTJVjM1HFFViluWgRF4ButSDUOwaQGIJmoLwEUfPHf9d54l"
    "En4lQGrBsZcifXVSDIPf3HdfMEBcn1Vhr21bDzUrZ43UnlOPMn1AUcwPPYMd/yIT0wg1vbv7ZvIFe5SVAFAFltp2cBlEJ0RrtM9H"
    "x/oRSJWRerrU0CgjOTj+IgUhuwIGR8Nc7Unv3ml+zHu0iNJZFN7bWta7l2o7WVx8/zuFVCl7IgNTJAeSkngcvATaCBHe0xXY/dN4"
    "FvcEWvu5tKCukkqAmNxcNQ94ncRM2kjM4vEDTTD03weKjDJDRtDa25G50+p6AgIPNiAvyesopjKxiLENypegHBwoj1fFeR/D5lHy"
    "8sbejxXzuxDyrATbLb6x9xMlmZzexL83zx75zu7HjAmrjS+C48+8HNkG7IHKvotTASJXFn7IqhUAhymv0iaO97ZWSZ2ujF0Oouvb"
    "33x+ltJdA4omJBLaKtWbha4j0m74w7d/006in2YzsBNAiosinqJqiozEY0M7ZlVXEDnAOpSrSAtBwkSBBvSZH5k5Xc1DXsdy6qge"
    "/Gkz6H14yoVWGM2nigSgZkfKKGiUPQsL8O/+s16z02Ok+1O1B3+ywqlRLhK5wrD/wGEfYS43pmpV0sgRLB6MSW81FFkTa3yMu42h"
    "ezppWuXRWsT/S4W40oqaX11+g7EFaBrA/v50CpucmZslKpbeYB52OqwzH/PMntKXEWi5xOSQGipeN6N//2+qGXnIX0/vSTw9j7FM"
    "JomIjhypssFE0PZk9YQ/v6RfjpCP8iQiKnXtIA/K/+c//qv/UOHMckuj+TSbTklAIzhcfVQDpBFgYWCAi+xWWBuTyWtHNclJv2JW"
    "RN5cu/T/rZpGJQLNVPJoOo2j05h4nCiJ7Rgqedh8DsYu8xprzTlUdlw75n/9Dxb/GtFvWCErIrFcff/fxTzKiQdqmsDBep1BUA8Y"
    "aC+Bfz3w8cCDNuIHS6HxDmUl5V9ahoRj9dsZz4FSAPTsqXIrWAU0Wc7YbC5Ek+3sAPtIGrccLI+pxDovAsoSI6tLqIliEkE2E5gi"
    "eQ5aAEi8WNJZJ/xQbGqL+7AFJzaPK6vENfNO2Bp/TBZPbOHEAp+kt+UYNM1EJRfNxIxhAhJSJjKdIo2sh3ECDrtMMehdIVKYZzXP"
    "5FaT1G95mQI94H31G3y7fyvUjzYcFQh1zYQB8UT9BhB/KdSPdkxd3S50RrqxQ9FojUBCgD3Lcb44gf2tGoZ+Xd7GV/WwW80jdVW5"
    "amzxETew3rlSAlV1cAysNaspbpvLjGWswbMDp8eCxUluMSEdJlRsZX65KsZJ6XT1jO2kc7bTBl66S2IqKU/vmXIp/feS8TuLArwu"
    "tfLxMargZJq2kaJro6GZJU5u4NKGrw8mjmj6+94OpNNJHSvv4WasjG4BFWKcBpRclgMZbwCoimWAFjX+Q6V2GyCsfapy3ILaDliN"
    "nEy34PhL9VM0AwSfUIMfvv0LoxJzDVAIrxcqXBe0kgIcH6mj4ua2eUmvnuMUVBjUxJSdL2Zk1SP94PiHf/mvhf5VX8OaLVClf6HD"
    "D9T5w7f/C0ZjmOYd8w2s9EdK85GZYEUVlExx+FYr16qPlhueGXE2VeCGJR54JcBTJDE2BBFjks0NSmlQhI2ZSQtzSKcK0KyVVu75"
    "rQr46Gcn9MixxkxNd2Hpv0oIm4cg/cgsQMeiGQ9hb7E5mIrwPNBuibCqyCdEouCTcsZcnF4Aw9jhknhx1oT4aHEGM0hKP+oqvBr8"
    "VN38CJGh1TqmP+0hIhUOuJWmPkGLREHkv1uNi5YgGPflv4VZkhZtb9GIuwxuMB3DqI3bDafIZ3S5IWhXdfGgtO4stC8qpJsLla9g"
    "Im/zDAzxvBZ6xWQ9z7Zw7Um1LayzvuCKFFWopIxnE+F0mIYBPLzgoOD9iwu+gkWpRw/7eLZKR76NVaUeHOu/BIjRVZSg4miJUbfB"
    "4v0y+6bRWgMCq2MqssEfxz/8/X+iWi030snLjKcevPL30L5flsd30F4rRZm9lKk4Eql8Jb548smJRMsBPOBoUXSQS5A6woKedsMz"
    "WXYC6hF0xdWVCIJDBeYdABHPxNGxmGXTFa4ANn6YSPzzwzePZp0YM8LBaSBL7AG4CaheceBVkvALrlKR9yljBt4om0O9NGzwaYal"
    "qrDhRzT+HTOg/kONGtJxD+Beop0OMN90YEECfaFk0BMvVnnSCbb4d7/IZfir5dkHNL+jdy7BHchm8osnj9BVA7zSskOvutdB9wXM"
    "5c58lbJMXRBGD+lisA6aEWRC0Ck0rw6H0gHhdzo6rE4nZvx3iJkdLM1LaGMAWC14KupMy24jPhAB1VoEYiICPOyCJbm+cycq3qRT"
    "YTAExRQtog4mlmZ5kfUAQAkO+VHw84dPYSHg4TLD0NYR7oaFeE7RL9qN6FUUl2Iuy+m5BYdP2gHaeTabKKh89SGesYFZMhGXwZ/2"
    "T5487D8lupkwxfVEoGbcf/pmKeExCtckZoLb+hVIjOC6p1IwZm80aHF0BLv++POTpwHM/J+efP4ZLE0ep2fx/E3HzAJJ8/K6Cyuy"
    "SmdyDnJrhieAtOQ8L/IG9Jz0JEMctdMNAQeYY6eL1NwBONQvnnfeMg2zl11RnufZK2Ib2vgOglSXwxFr/MmKronlg5jzCPcCyRsP"
    "0sEHIykaMhXkEjQmmZQx7Z3ZNZl0wOboCVKbPeZ8ae2OZEJHwjJMAGwSlVKxAHbX2LM39xasn1mUroFQI0Fqq/qpUaum9OAzMI+h"
    "Ib+0JqFbuRMp0YpIohP2qGiprGmA/3WEcw1mCdCiwQ5IRLtgNIc5LDJ3eIbkfCF7rHbkc5HNxeeUyxbiOWgsC94N1b2r8kE0SZ9F"
    "7QsWgJAM1Gk2tsRLIWU66xB6JbIKDd3tMcKzQCPRVZ1mie6C3bv68mO9xwktDAq00+ybb6IHZHnzCZeSZxXPavtOG5AdJSB7oraA"
    "p9nrTWYEm6kgMBuBX6ZWBgDYE13CrAKKfyvVHVfuM8V9YpHlFDT5NQfJHz/o1eNCIcJge0/dhWr9z0cPvFQyAYOijih5g+2o0l6b"
    "UA7yHkfCovrBk42TSS7DBeSljtEP06RYkYH1UslhnX2GO4bJ90Fbw0X0+heU1oItKWs/sIdVy7Bm76h8InBw1aUjazqh6HU7IS0+"
    "vbljHphEDs1rKZp5wF/Pgs/QTcGrlJagO4OPYujDp9K94NNsBobsFL3P51212daQ9oaV50GPgOodKN02VrfaFoFwX4c7qgmNPgpr"
    "lsf8Og4TmZ6V54qGNhQF1XIYJNR20USQ9xWlcfAQfH74D5C+MHHTyA4xJsLEiB6YqzWUQR1aQ2HzEBz0E/Rwj8TOobWiepmokYUd"
    "LE5D7ih20nOu9tToDdhXZ5nM+vyIFbIHmEZgMTHVpEw1JVPNzKaahYdqfHKXVlrj/IxgP+9a47bNniWv/q9iNt1OkZ2yfTysrttx"
    "t+qSILMDVduK6mg10Xn62ixpq8RymtUEk18OUpDLkoO2Jg508qEjYTgwXok0GAb/v0rq0/vHGX5owfNbDrU7csdK2HMgkmsVPbVf"
    "owzm46/v/o5P04Atvvu9wETkd/k4gfQeC2Srp0bHfmZhZQ8S2Ihb63sKMOkhxgFBT9ugqo0yLe5zDlpXAaIl/QT0UhjNZmCs89um"
    "MHVXwDJZTFqd24cOAVUn9s5sNBUSaMxTHgFeZEGPcJF++Pa3ZNxTcNOsZmBulocHId65j4ukQNuvePXASaSuzit97To0aKACWwj2"
    "7hQLyKYxcd7Jaonfx4jYMtQwYJnIq8Y1k6nMO8EUrPiXMDt0XSK9vPZaSLpIqFyriiju5C4hBR1znCBp6baelIppFIHVxywSDD59"
    "WXGK04be0YooY19+iaGi2NPUM/PzKD0DySbYd7g0ctuGhI6yZ0Qtsiw/Q3f42c/AEl5KOT0/eZOCcgezNkBz6xVl9wHluu/AFEpB"
    "PXS0DlD/mlXXzGJj0asv51PwBz4D97cTPFHI4LE5YGMsJ1tKEyn0qiG8tkd2W55hLbLhTlNjRexTy6oO7Nf0zY/zLAHHFNt9vlxi"
    "xQSKh4t4UmVF4InW4wdOTzDyV0g8DavdbtSkCEbREITX6LcGODS7xQ/B7L9fgkMDbA07UQVkA3KfCYoq8cgw2IkxeUxU0fkFU1nn"
    "IIxR1oRQ8LCQZ6tYi2QNz9NTj3hUo+/KLq1NJwTUF52uRdrUqHvZ5vzUFhufnKEXAiJINVYQDrVq13wJ6K0RRTb63fU79lK+AabC"
    "hVFhRWuiMAF+GEIrVskPkYmCrjNCnfMMAxjTAcdWWDUNCzUYSeSeZfrpv42HxsMB4X73dzXS/e73PXhYuIfc/BDPrMT9fLaK00w3"
    "05E1/h3XItm6H9mp/EOFrVX/MlvqxxzW/O73oVBZZWzm5mhsWakOwPjT8+//K4VGZvEU3ElRgrlwHusD7kO+dOr734l4sZAzPCLz"
    "OZRmKR4DB0fTNxOc/iKe5tmcvpWDibbI4Jh1NstAmOijaqALzMwBMUCZbui3UmZOTyyimBBVahAXNk5XWSgeJcLVh4jdl1nxUsQl"
    "yMUoRYN3jlUWoNhXifgyWsrXh8I6NFcHhZgThD+LKMFPAq1mMUD/hPkVY9Im5gbwwb8m3yHWqdx8YKe4m3Pq4OWnq0L61sdQHv1e"
    "Y1maw1AnVIJl3FperOqxmapL3WUk1ND4V1gEmLmgD38bGW49u9VD9qNmNd/JzmPrWdtpp5S4gGhlKO9HJaVIkyTS096aAY8+PFiI"
    "35A/EOnseuh4lkeLRaQyGzDzRmQWYxyq8WOgKdgpsOEjpixAjKWvi5LpOKkOZtRJFN6xKGGYmZsmAw9BtaLTzo35pvgUDy/4eMkd"
    "wU59jqtcS8JJv+uJ86g4p1AO+149KjtZLQEFlCD4w4b6l6JKK2L9cA5I4BTzs4z5IIlPZZ75OkVC+3iwa0TUyu8UbKMkapozzn6s"
    "QJCt+2nFyD4G7hn+JdY9xHc1DsW0kNMc2AYaEjGsiggoAWaD2dPoE9hNAhr9eZfp3vYpwOzp0Y52m+KaGtdCFQlGNDksxefsjA6F"
    "pR33THrcqbphhJaq9tK4vY3a+YhVgTWMIo1u5e0gFmE0nWbLJYpS4+Z74JE4RWLSSd+RggcS0OTyRjnKW9gYoHqkGxTvqZ3LNiO+"
    "amR9NeNvRhwRilOglqm8Cb0XD6iZwNstVkWGYgErwxWegkphxHAAiiBdlaAe37m0gF+/aLicvmBJ28r8HK2EiF1YBwlcCSP2gTQz"
    "vPwZQz0KqxgPYaIy1OwERlcukXlW6VkmLqoGzTXS1HLGY9ftN4WSwkfvMpc/GAjcd42JxCadJFuwE2xFy3iL+/QZsIVNbW24mV7E"
    "O2tWj7dBSd2vLamrAH8AW+uRycTnuIjVVnpgXL9QUCae+K8PWms0WNlN9XWu5wz6YBpGpba3W24Dr6+HMHjV1pOh19ibj566a9ee"
    "2zSmbUkz1duNXShFGH9I5wybiSq7U1NePdZvK91aeZZtXYkBqaDEtGDLIGbLAHkw9Gp+7ENHFVQYgzmL6gQzZuUVW/osPsTsE0oQ"
    "yHWiORfTaOO0lXAqtI54vasHIPqfPa+C0+aFDkyvn7SSGV6LRMecUcGDLKGkaVPsrwz9nnhwnlMgX3wIBscUk/lLnziujLhqLLDk"
    "DHL+APqGXn0zsoupV9DLjBXaBwPm8Bw9ljoz6tRbba1VY2Dz2zEeV1DFfYMGNLs0P76OZxMLw3h2XUcQTLMVWoF1HJ/wc3v69OB2"
    "2KlOPwI7e7VxVXoaAXCffeRmHxxYVB1pwqrPr6I4D13qWevet5SFqpc163XSQTdvyjO7tSvkwQ6/jTxT7ZuizEoI79YOAipXoTJp"
    "mmDIpLlfdwjeuayBCBOQUOcS9MP193/VfIvhH3wXCpNFl7Tlzr1oNTEwl25NwG1xVhEz/AiLfArNX9CWVbhUiWMb5NL8rITXH8Eo"
    "wPuvOt3rFzZ8mBSGgdal8B0yIvq49Zf0ETk8bR0M7jovucj8CRXIYwMqSw8O/fsC3RpMfjtRty7i1pIraK0txbOc4x2deug2uRVT"
    "UZd+0aRXV1TYYanKJIryMvKYRLUUxWoK3ON2CHKfmzHkdiDFarvWdvLZwnTBA85VtdxLpeF7loNOL5nYQvGJ4303DAQKJq3z49dY"
    "90oLYf5mq7bzLbTV78epPe9y15bMGsTRELblyD0cIbtazrQj7H6psOEJo5yGptCBjSYqU2y0gte3kdncvCmy3TiJKqNwTTn8uiKM"
    "8+xZYKqMgl4wNMI1C573ngUYKU6yaAavRuIj/eN5I98F/vcs0CEXaLwtvtQ/EEwMI0Y6GAKvd8Qj50kLwDwmMxU6jMUT9ffz527Y"
    "Hl23jzFJ94imFMJSzR7hNU6dzjM0tp4TXVCSBwYCce3xy5LWSal5hOdQ1Q9MJAtS9rMCj1n4MS+gf6Oa366s6JnRzPKHESbhEZLW"
    "ydLznoidwwc9JgUdeTxlVXZicc9egQ84rkFnqUFXvN84rmpMmEKj7DPBFPEdghx1aTBXPNNHPAN9LMGxaQ5suFis6evpiQis76vy"
    "iKvOeu011VPUyuRDmL9c1tCdaiKJcrJbN9HzxdigoTTRDbkhR9HOtTLiANwzeLdCS8iiSmdHYEMHZtoT0cHjXeWrhE5/otTVAvw8"
    "7FN/b7PWRDwb98R40BMHI/j/vR5+X/75s0+j8hyNi061Fz0x6D63lJOZp7I2Xik7xEbkfRHcNTtFq1etv+kPWs3dG2rYsm9Kk5kp"
    "MO1WycGUog2kXmtQLaURYMjcmyygtVofiBei885lvfn13e4LZjGPqlvDXo3MI1KfHqeKn7fQndAd11tPVbNbuyU4aGCnH9VZieB6"
    "U5DQ80cNp+U9SJ7LdfuKlqKlB/gQKU4k1l9MMJYtMK/6RJarZShfy+osi0rLQ/E4iwWVSePnnV6W2bInUryxXYp//uix+fvD+0/N"
    "3yoSvi5Q6+iDt54ZHdDTW/kc5jdNVjBk1bZ700SdW1soFor55ey/UFWVBPNKnaXZp4cFnpdRpgnGgHDy63BX5gUM8bVSnrfDKzNH"
    "JILBhErx6hJOPpIoojzJDumUTtfqgXU4BUMR15gPQ+n0b61BqOfV5ABnxCx3Aiz07rYRBupkIVAnaXrvW0y6HSONT4Eob1jJFx9V"
    "TTXq71wiDL1G1/oBxqZYdF3raHntO9cAA5PpkUCWGCutzrrcA97kXTrsOvnF/f5ovCsugMildfQVghk2y6NYKTosmLqI0m/UKFTM"
    "RN/9RYpD87/db9b41TfrhaYf8Bhqs31RRaxUm/Uiy7T6qRLL3R/dwOc3+XcSZ2HVOXh3yKKLKiDBX2dagDcw1Ud6MsGaqXgOi6qP"
    "3m2BZzbay9W1HKMvyNm4XYaRSZuoM1lViuiUA9s54fT6drthuvVrUN2EKS1j6khZNaMewWLKFlT3WwoBffZr53fBktrproR6zwzQ"
    "MFVUl2YUjputyT8wNdRuqYaupba3lbxJ/Sb8VRanneCrlKyNCkoDA/1KT07SccD9NF5QwdHHOeyEKvkxsMExhpk+zZaYDeg+5Kz+"
    "enUHjEflHSohCiuH4xNzxIszW07BMjKpEPa1BGTF4SE4NMCad3zZyJNAMob3mKeJ75fWtVj0XudkQJu2gnZqp2cD7Zr16sGda13V"
    "B85X/GEuL9bNArbEQludkyskN0dqA5SqypgCi0rLFaWF3VQbQzAc7yMCIBfa+1B1MaoVWDT8FyUSHtVTCRVxbm2JT6N8SteOcPIg"
    "UFhGuUdLLH1Nz1SuSWdcdDnHSV5IDBaB35NLDQMzOZYrkHtRgnlyFItQlV5zwLVABbQCIwgPsOhUZ5alWagIu5k+pxDnPEJF5EiV"
    "mkatnMov5ZQ+2UT1iO4MddGX1azbnrWoWlSDIrxGeXoX2JUyLx/g559zmXZuKm3quuVjeHihKNAcUOJW1AtG1W9ExOw28Hn+5kQm"
    "clpm+f0ExIj7kfVe/YNHgK6OPtCnQ5Dqj9Wq008rR7zMzs4SzMxkL7xnmuD1EDCxkM+ujgxqXW8hFte5ojZ1Hut7tRTZWWsLOFZI"
    "5HKRXSAS9IE0qwTGDwzhWNfK4GyB2Drgx1Fu4wnJt0mZr6TJX3ToyEJD3Y3QrVcP2oLvmcLiORkL+haFQBFL83KGOrC6CFoDTx27"
    "6Nri7s1ywjSt0a6zvlwIYBZXle8p/8HxDyiuT9wxjxIsi6woWDWrSh9rVdBc/GnFOT+KzPO22GkVOVWNVTdfBFUHdPCGTOZ739Wc"
    "mjo1IFnEJlvI30WJDXfTlPnoggmLlbp9jgJx/4IDcT/89d/+7//554LicW5zpwxaKNQ9vKe8zp54yz9c1+lfL6QO8LrjwBgml2vb"
    "prrs5PqOCWXQiFU4Q8dkyTleQyNqUddTETKhTgApn4KKyFZlZ50D1xPD0WBgzBKnLj0INJWb62TrvEbEpt/WGtPVMpt0UGVFnp0i"
    "X6qMtA3HP7Ou3c9LTk5zpJ6PGRBf0ff088dESe137AYVA2BWxlEjMe/qipmEtKG6rbOOQy2FDtEwGXI4vp3Axi/pr1lkvEgMWWJu"
    "kn0LqNkT6/reDUamw6epPXzQvPM3sKakr6fzrqzO0gbAQ0QYtXlp0OV7RStg9pVzN4Czf4Z8cV0F0nM1pDuGfRPduoHucDDSGWxW"
    "9b2jwsM2Ed2pYpjB/TOKyqg3oXgM+jQWP3z7G9+tHj98+zcU4lFp4bBIYWDHoD3iGgRB86kdOHHOdj6oQgbc3YRKPEBMLMH2tyec"
    "MGOZ2kuakYlEkOcN8upilcXhC2f0iclyW6XvKh/cpHRYV/1Ft7nqT3mUyOK6nL9hEIZh6KsJx8/TUQMNwbnGxUsUxlHjxCqbOPSr"
    "Z76Goi+Gzy3qNJfKcM4+1h8c3qm8ChIxlEsFAqYuokDrfphliYzSjk2VehLmJsOuXYHngqyamksLN2ptZ6Ns0r4yA63Gbzl8DLOx"
    "Z1f11dcKtve12yob2dPYAL5jJ+foRbXy7SsxTpcwqKNyagx8884lJcLQ4VL2dZxc99WT0zelvOYzCW19YxdgTAsOnmc275hRatp7"
    "+UzV+VAbSI0rqLr/D1Nk6uP5tYcvs8iTTnT7HCKDhHMPVrdpNQV+dFtsbBOha0K+wVFRRtlbnG/l2bMjrCdbi4bjSiEmGmibb6C+"
    "QVNUDgIXsq/xPNhbVY4uuRMq2PLEqV34kjfrSFV5hidU5PlETrOzlD7MhHyp3r2Spy/jstFCR3Hayni1hYnBCIznyXSmy4wEFxIq"
    "T8epqXBubKpXDRvPhzvW6l7ZnsVXnppxphQHKj57jOcsUSi4nDxO6BpquuNRZG51+cQUbbk1XWhg6BKtnq7RImlu3LM0AwmUxFWU"
    "QxcqVrE9egCm7CfZK5nDnspON9TdgGI++/ijSq11tp59tRpsDwZ9/Gd3/nzrDAvvmTSsRn8W9b8Z9A8Evxc2gK+K981DXUXphESU"
    "NseF+OJRxwp40fqQh2dut9ZuHT7oUgNfDEOVujfL0q17k/R9AugYmFsCTEyjtCRmrZp+w1FMMSkbi6ou3Q3iYIl/FeTgll3Voyb8"
    "zBhuEKx2lYGazNPGPQQI3r49oHk1gTvcT7oJwfLSddhJyUAu3NcYqbfmGggVcPpJpfwaSsvq/ZjrCXjFbZKN+VMsJxpqRwU7FUkc"
    "keTguJ4lAMxVVB5Zo3rSPWk1fnC5herTLZ4u8zeXd7y19rhWnXXV9l0rHLau8F6lkeWce4XXhJ24rb9Akxk76JJmjP9jc9DMKebC"
    "BXHZf/Q0qJ7nbGoOK/BAtihX63icyfLLDLzPwkZFiUCEgN3CeYwF4x3Omzrm1CIaGewi86Mm8GAP8rL4ZVyedwA7ZdirmcrFIk5j"
    "Ull6KMo20yNw2FsmRXSFtIom7RU0m8qruZxJoM/o6ixeQb+rZQSyG56CbJVXM/Beo604xEUiUCF6P11ruS5wqqh5DAawiRqFZwMK"
    "FLLKau4Y/I5edggO2xB899vXYD9svYdFuaYY94L1sYnm42FlPTHhvS0m+drle94S9s/z+IxOlS3RrUvoW9RR1QVR9arQF9/93TuX"
    "bmOlPq6/+z2ZbHYsPaiuCGjyD/PH1lenHSzwvuKD8BJD5Px3GV+dRlj6+NXpFu8O07ESTHy1npvei7dUasldFwYBFXxz+zKb0EhS"
    "wIqraA7dQ3aq/JfQuf0E+gJk0xdshY36umFtNVddwn6FeTxgEMX4BxB9vPk0zeWe7VNlctENSyfE0JibeCIeWm3X46887ysddLoq"
    "YjTJkuzqIhKnEvSGfx76xiwTkkZBaD8wTqy5DKExLYpsvQueQuoGeKpk6Fxa91yp+d2yVzVrnQHg2QKdO9G6A/r+LR0j5GyPxRLM"
    "z6jMmnfZuVuyvvdNBEZO81WUokyKroAyE/UtVoy5/eNsj0Lqltvj67XR9uhbj2/cHtUQeRrxOM8E5spmJM5bd6Xq1L4RXD3xXuUj"
    "XvEN6NaTDbm9WVTRyvVVvUesQvyqjIBKD/THbDzlAw2R0AYJG3pmq2ox7Onq+vsfMWNPlcYGU+ZeaO+hClVoE77NSem2rdMx05hn"
    "0Oo9PNDNF9mVunvcPNhwQr5CiA1mRN3QKRQfgSlv3ZDCEWLGJU9QOFxIMhOsW811RUn7ztrgNTXUILesz59RANiZPB1Hbem64it9"
    "Oh5fYeqGb5mqyx8fnMfKLGEX2LioahjybJ2bfprFsM65rI6IW6LLurxg3cuqnrZrF9TWC1aPqrHZAl1yjUPdqFpyuSkd3FkzRdie"
    "egun9nATuFUabA24PZjdqAWOVVVo6oajNXL+sVkI5DT9yUD67ve7+uYTU6ZZ1Q1TWTVSJig/fXjQVAcu8NvA2Uw13LoWt4VRX9zX"
    "17i8c+mWF19rzor8jEtHqchcLxzW3BSgudDzhZc3qzy6Kw6XhO91ltMr1KorcMe6V8spiC98c1vhZd/mWMuE8DDVTcbCg8a3ldbI"
    "u4zvUSspznG/caGp0c9rQToyjqeoRJxFMZ4F5csQrvjzTVcok3BNW0Rd90q/8FpZHnFPp2GJdZVESv/FxFK6y6m6mqkpy39EX6++"
    "RTjWpRB/sD2u3Y7sZQf1WawkajWKqw1uwnM3VYOqNtXONvZYrP5rnIX5GBsLITrwWU8oXmP4XH8aFg99AcnbXqS2/kI0Ck9bN6Ix"
    "fpZVXR++fv9gT9TG7enV7GkbF6Oo4Plmxj0MVYZSLQJhX8XJseKWMID3ZtRqLTFuhm1+3HWUVnTFuylrydlK/6BIAac7ojbA0trM"
    "ufjth29/a26LOo2XYrmi23hARLk7gmHLxy39+cJWCwpmoOMBRvewCiB6PyegvrWgPFGOk/b5OjD16YIefp1gje9D92zl8VRerCzC"
    "1rcKKIuOB6vHlqwWVjxL3Q3TIuXUa5VxxTFrir7y9XxVJj9laQU62sV1LHxUNjH1Wpm6ThNXTV8ZRncjYYhZzeWa6imSN9ZRgfcQ"
    "yS57qAJTdsq1otkffT1q82xLvvIexPmaewK1tQb69kC6ccBMqtaI7mGNF09ksUrKwkr7qrVbRK/vmzs+ZaEjwXhipha6kX/Ib3l7"
    "T+QZLHrtdW0IJGYQNvqGzxYKfRrryDsxWuNGZ8MlDeg5zRHT+Wt3ayKawHHfxHzmqc+M8THX3lgP8Y4afBEbOCHDpbrmQ4EFt87z"
    "QqV4wKv332+UKmMLdUm20+lZ/NyqWjTtwrj4GDHqasTeP6qAPBs8B08oSvkTO4d3rHpeM7ub2rP+ao/udtS4wKUaZrcW4/VzDc1j"
    "bseEySt0acdanhpJVcmIt5JaoiGi5lUMm2d77aUVoloPqTSpucKM91RnjqpqBbpQMMWcC7A9X8lZUBUiZNZloSl94ZxSH8inca8S"
    "RftFfeyiIMMDFLLU68BRZusmwZ42idfKQnPbIV1GOJX9GpKPqssLzyMdv8481xxeqNspqqKl6tO5XGOl53FLxOhyUrA8lyBr6Rs9"
    "1ZWMqBtKFf3MGprCQiXBMob5PJa3HDvN+iy5A5U0eY5Za3znFcf/hP9gVWsiWNI4xbuQq+nb4GX5KstfqnWuroOM190hyQW4OM2Z"
    "NF/xuUnlVat5moEhR1urVR3fwU3tvLP59YqgYaqenpdJObxusSA0+T9T8owY5nkV1Ahc/aYmtYLf1qeJNtPjfsZNZ7Uroj1WpUf0"
    "0KMad3dbBY6GA9IEKYJvddNKyLuWyMLWGupr0UE41yosHVPDmL21eZKi7KgMIWPX3mkPveNnifATITOyvYENbPlyy3X3mPjKZay+"
    "zOX5ptcGVmvVX5uqBk7XVS2dWfXM+YKV3+p0ctFdg9N88wFW2UD32NIqxAFrvhZYzc0w2OkzYFq9NfVBz8y3XZ9btUDVt7bQLDIf"
    "w7qpxtL2s0wnuzqIwnsq09P9XGj3VsBVEVEFzXxI9afAqVKINv/Qg5vh+uOuJNI7faeRA3vLC6VqoZMKPTtP9g9xbVIzXfGn382l"
    "UTXfBO3+Ie7TsoltQ6i3Spo0Q1S5xbcrWdfdDKAq0fiW9xqobrVJrydmEqv6ew10uWo6j/MFmLjY2STkm7t+PxCPsxIvEchjEuz8"
    "qafkq9VoMDxwbt/ATPhLX4SPPxvcx4ukQYthrNyIJ/yqFXiIgOIvnn76CXpB95aCUmyPvgqA47J88vZ8Lg+mO4egR8r+PFrEyZtJ"
    "AT5Fv8CLDg6XMNc4PZuMYJ++Mh9xxyELvCIELQuTx0IWLobZzuWMP7GLVxpdW0yNGRy3JELqY+2lSQS/7SUVqh/mpvyoQJSdFuUo"
    "CZs4PvSVxbWjCrrAV+fPG0qFaPUbkgB9n1YLAcm0uo0htFUowl+n8gDk1haQoVV7PBGYBaxOk8GIXeXIwHgCaWOD2r34/u/V/RcS"
    "odgX/4D3gPeFork/AyEv8+zQLlamEcZqjDi806ny7WK81CGeRoiTnZyqrnlbG+lzMLTqN/wNrGLHiVHx+vazB2jKqPPAW11XQ7li"
    "9Zo7ZTttvHmd7tHx5XU3VNGujrMqbMj1DJIf4FVTA5jDeEAVfNddNEDvbemv9d7bQlGA/56Xi+T4zv8FLhOsXA=="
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
