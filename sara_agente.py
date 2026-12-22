#!/usr/bin/env python3
"""S.R.E. - Sara Radiance Entity, agente locale personale, versione 0.8.1.

Interfaccia HTML/CSS/JS locale sull'immagine calda approvata da Marco,
servita solo su 127.0.0.1 da Python standard library. I valori veri e
i controlli reali sono sovrapposti all'immagine e coprono i valori di
esempio dell'anteprima. Protezioni:
- controllo completo supervisionato (0.8.0): sessione temporanea a livelli, finestre, mouse/tastiera, file autorizzati;
- interfaccia solo loopback con token; rete in uscita solo HTTPS verso cimice-cloud per compiti Sara approvati localmente;
- nessun comando shell;
- file solo nella cartella autorizzata, cancellazione solo nel Cestino, nessuna sovrascrittura silenziosa;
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


VERSIONE = "0.8.1"
NOME_APP = "S.R.E. — Sara Radiance Entity"
FRASE_APP = "Una luce che collega, non comanda."
MAX_ELEMENTI_CARTELLA = 500
HOST_LOCALE = "127.0.0.1"
URL_CLOUD = "https://cimice-cloud.macanitho.workers.dev"  # solo postino compiti Sara
# Aggiornamenti: GitHub Releases, repo pubblico senza segreti, niente Actions.
URL_MANIFEST_GITHUB = "https://github.com/smollox86x/sre-releases/releases/latest/download/manifest.json"
PREFISSO_PACCHETTO_GITHUB = "https://github.com/smollox86x/sre-releases/releases/download/"
TIPI_COMPITO_SARA = {"stato_pc", "elenco_cartella", "apri_programma", "screenshot", "controllo_pc"}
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
    "eNrtfV1zI8d22Pv+itZIewVIwBAACX6AS8orSvJVoo/1ciU7Wa21Q2AAzt3BDO5gwN0VySq9JI9x"
    "UrHjxGWXXU7K5ZT9kMpLUrkPqZL+if5A/BNyPvpzpgcEVjflPPi6rCVmuk+f7j59vvvMg7c++vLs"
    "yb949LG4LOfp6b0H+I9Io2x2EiRlgA/iaAL/zOMyEuPLqFjG5UmwKqfdw0A9zqJ5fBJcJfHLRV6U"
    "gRjnWRln0OxlMikvTybxVTKOu/SjI5IsKZMo7S7HURqf9BFImZRpfHoePg4/DsVP3/+xOI+KSDyO"
    "JkmUjWPxcQYNXj/Y4Wb3HizL1/ivEO9dX+SvusvkuySbjS7yYhIXXXhyC69GRZ6X1/CHEN1uNL8o"
    "otHb0+nF4d7kuNvNixx/TY4OI/g1LuI5vZ3ux4fwexldXCTwID4c7x9FxxLGIsqyOE3zUTG7iFp7"
    "u53BoHPYCY967WPzcsBvh0ed3d1Of68THh62FQDET/YeDIed/uFe5+CgEw6HCOAqBuRHbx9O492o"
    "B7+LfLkEHOPe7t7gAiHgnHBrOhf55PX1PCpmSTbqHc+TrHsZJ7PLctTv9e4fX0TjF7MiX2WT0dv9"
    "/d5Fb+94nKd5MbqKipacqsRoCpvUnUbzJH09Cs7jWR6Lrz4NOsvXyzKed1dJZxlly+4yLpIpDk7j"
    "TpLlIo1ej2ZFMjmGv2BXE2i9HI1hu+Oigs7V5XEOE5um+cvRZTKZxBkC2nlPPIrScb6EPsk4F/39"
    "0dFIpO8m83kEk4pFtFgU+VUEdPXj3wIliotoGYurZJlcRSIS5aosc7EcX8bFPA9pJuIJPEtEIq4i"
    "mCr8AziLGH4jHRZ5miaiiCP47zLPoGt+VcAQ+bLERuMcBstyhqMhTODVMp4vkhz+XMazLILGuMPv"
    "RjDPRZHMo1C8twO9wgXO5RrAAVXn2aiIU2h7FR8TtY9gQVq4Ei87/YOD8ODw6rJ9HC0X8bjsFtAu"
    "H/X3d454PxDZCOZfdMvXi3iUZCn8QOKOq6vo7PIggn0+ZBDmeRcwnMVy15ew1ZO8bXUjsEQxokI2"
    "XT0TuaUMGI/ZZTQBFHqiJ/Z7i1eCKLnXwf8L94dtohHcm+waKQvwhx1KymMis5dMEwe93rE8pgUc"
    "7tVyFB6Mf/1SPhv1AeoyT5OJYLzpxEhqXUSTCZ5yOC/QQ4SH2G+8KpZA24s8IVQ9lE5rqCgyHAyr"
    "6zTCBlHRnSE+MOFW/7A3iWcdmtxRrzMcdPr7cMqHbX603+/s7nX6A3pkzXl0iXs0yvKyNQKKiS7S"
    "eNK+niYp4DW6KHD8LF4uW/2wf2h3m+bj1bKLxA09rvNVifiMdisLAfyqfSxfdvPpFFjwaLB4ZcFR"
    "Y17ni2gMzHIU7g3U8gBS3QiY08t4cssUy8zKEG10AaOtytgmLB5ZtW1vskfu1vZxh/S2HeGu9Xmz"
    "LVrCJ2IQ7uE/NkHtDdodgplkMFkgORy3JzT3HPQPOv1d4L+DHtP1pMgXXbXe6apoDRev2ubgRKsy"
    "dyYvLgeaiwJgJismVjob4zSaL1p9GLYDxxbedfoEMY1LGKK7xGXGefUP4znPvoxfld2yAKY5zYv5"
    "aLVYxMUYWJdDlriThEcZL8v82n7FYqdKsnvDBqQOB4TUPiBFAKPvYCcTzaGnafzqGP/TfQncboT/"
    "OZ7BH3KiPPVumS/4CFog9CmGzqO+6Iu9wf1NcWDOfX33+Xp7fDQdjgedtw/iyd5Rvy0X6e3+we6w"
    "P1ZMQj68OIqnFz0aAYRRsio3GmE/Huz1Dztv7x30h72JHgHF/mRAwC6QFopuNJsleYE6TFb6DkUa"
    "T8vRELgkrlZ/N4TlMNtMfwHLj/+g1YU27ePvukk2gZXb6zNZqA3J8iyGZX/FatBouH+/fqSU/Ldm"
    "xxS/19nfQ8aDXMd31pgd6sN2oA9bhZia9nGo99HD7/mM1k4oYAIydZa5GgDR2KGiKN8Kh3FR5EV8"
    "7e7xdHoYHUS1mfdBy9o96gyQB++1JcyiiCqbJmdIXMZVQhavtudcR0fQa43M5T3pdfq9Dqp4w0a8"
    "TifJ1bWtnvHe9+4fewa8SzIdMVmzEtuR6mubSZEplqCLcG8pYuA7hNQ0WiaVtbqTQ+x5OWGPOCET"
    "yp468HXwAjhjdr1+yT2T16TbZ/G+jzhoWTYcrhsNnpfAElTrfoV7yDMlfyHfkce/CRxAA1WzEZ60"
    "Iix2AlZERcthbngFcv23yFB66xnKwMdQNjpW//9wlNt7bCB8iGdJLFcgQmF34hGp6bFYllGZ7+RF"
    "VJBibnR01My1/cB6OR9H6tG0BQe98IA3YQgIq9M5OAAivH8sp7hHb9QeDCp7QGfIwwV/tQLrYvq6"
    "Kw3hEaoLcfciLl/GwErolJHiWz3ztBy7aBx2wDQ8GtyldlVPkuYjeuN2pbq8oXpj0/H+sOez3+yV"
    "BX1qlVX0GDJl29WW4RTsNbTpPD3I2K31EMs5aK1eFcnGcgg2xctLWH3SyWI4FsjJCBgaiZO4afcH"
    "g1Aewf2wZ3a/D0zuZ+4+7S8xsrs2eN+zwTUPwd6wQUo5jHMwIJbp2S9ehppax84DKZEUGo7uQaxo"
    "ERUwq00ojQ402FhrxMdAi49j374SwPpm1mQxqdr6IRz+ZLFMlvXJKla+gbZ4EO2BIQ3a4mQwNtpi"
    "3Wti8TFlmvSkeWKfTMXIHhXAo7Lv0HGxTLJkCUuqmNkMHRIlOhaqnEz7GJSLQQK5JrpFM1aKjgP6"
    "k7cQfuxrut0/RNpWdNsf+unQOLH2pTgvQG+4th1DvxvnYChEneBJMo+X4ov4pXicz6Ms6JBjyPIk"
    "2Zt9AJvdZ0ujs9sjs8mRGv1DaYAA2SLR9FjgEw7AMtFSJmMmhQXrkrdPSTvudEidNO33jh2/lGXm"
    "+NFjCaWZXnVYkVbMqA24+b457MoNCQQ4p2M9gT9jz7keHLbVFFRzOOuedSC1ZJRGsBjjyySdeNgt"
    "HwniRSPyNjCMpCSbLr6+m8sgNj4VwD3kB/pwVwiEyaG21ANc6iM+9od1QtgdqoPyRT4xXroFCP9E"
    "ZPio4n6rCHlo4pPumvAH8nAcoY7l+t0qk0V1jM34uiZGiliHtbG69jxJCgBLHjMYfZ75JAJBrpKR"
    "fGftnHzirnbt6KJbPDUcbJwU4zQWUSkAQbE7vN+p7e3unnRfmRM/aIuDwX1HsPioQ/tZDpv8LAO/"
    "ikdOFVY+DDr7+519UPR6B+1Oj114os//2HrgLnvIaHPZr3ZdB71XAa2ouIege2IQDrxDD4cGtggT"
    "2Irouka0+8S+aITOoE61focOQby4th0rgzVK1yHznwMPcxwaeGRMVQEcYf99PlODJlFac3w6iCkm"
    "g4OEizELlt0+WSLQYLcX7t23jo5pCzsfc+v9nmo9OLRb71ut8T9A7iDZQONjpWsYHkmV+xA2Qwuv"
    "PoJw7CyeDkVuzAKHV/lYjT8kRY1ADcKjocFg18KgiGcodOXou3soI7HLwQCa6R49qweYHHPku9xj"
    "eKCUROix5/ZgxnUG2GZZBJIbhTuxMG2vyKkLtlwAkQS0E1vcMxeTzbSz9bqQ2zYcahvR0lD36Lnc"
    "290hnDJL1O/fJeoPlLzjMUv4D4xYI9IhnYEeUemgXzUNDsA0qHBygjqJwRIHxSZ3zgHL4o18nesE"
    "tnE2aoWQXRdR9vrlZVzESm6CsgR2d52vKvVhf8hKB5vpoDkCq46aV3/viAxC7+rv06+tV1+OeV3X"
    "W/Ys9+zIQVCgM2lLvaT/JmrJ0KOWbKdMaYxLn/l2azWYmFBmVYOxxvMYpJ6dx7CfTzXy2yL7jPOu"
    "z6nfu9Op7zoqkmzKjgr3+MdX5FSKxfmTLx/Vj720dXGJm2xUYnFMj5rbHe7b/okjlwAPXQuV6Qr+"
    "04XlXqAu02UlZYmRyXn0CmRuf1q0BcZHzH8M7TTpMs0m7cF2Pot+Xcfk48mxoqbIDm34Ki2TObAa"
    "Y8Zaj6X7QK3ERZqPX9Qktz+c0xjJ8Z6AmjiWrE+dnYFW6SVieI7f2MjdkEPyMQRy2cT2nfb29kDH"
    "e/tib7DbP1T6BKHYMByr9ZYGU11GWMVKxJb20zNtmztVYgF1a0TGgKRZv8EqqHwD2BA8poAk/Lso"
    "8imbVnBYpbmRRuKX+TwWcDiSLF9GI84IWCaTGM6pWMYUG+uICzjhk3Gxml/AuV6s0iUa6wAZVhTU"
    "DJUUANSyjEut9IT6FNOfJFTwD0ki9Lc6wrvGmiWb1zkbvTvDErCPgx6JGhWXULiEEZCx5f9fwxv6"
    "B/cFsAXJy2kFrjcwfCwBphAGdZa8QkdVQSSFbLM9uqu9XpsF60HBh7n3h1awfq+HYvfIxOrVZEQI"
    "ZxRM6fx6C1OWNaI+WwW72uqpsxRX866xA0XGVVy8DMvGz8moWMeAanhpdat6TPfWcbuaKeOgLd2J"
    "G/lCWQG0BDwei9ru1t2NFn00+yItK9mIECK6gya1c23M4sBoMfZMlSVaDQNaJNvv+Tr+DCdkbSOl"
    "J9JjKCm3o01YsF7fAa/EYCt7fd3XMB3kgXE3jRpSERq8uMaJa59oMlTW6JW7PaNXEk3t18NJQ5mj"
    "gey6K9n1JpzH9mRb4d+ewwC7mHMRldFmNHtUp6pDFmR0hI/rCnUTI+u1/TrTcNDZ7VEukQ4hl1lX"
    "iZLrhqCGEUDXW5C2MZ3uBCtcwNrBUV1GO4NmY25Z07Q9HIjEXp3q/UiEwDpXk0TZmyRvVbLP26r1"
    "GRlI8PTaSQiqSimwYiv5AzLpRDkRMNoq3yCSjBGPX/cmSnuRqUX2kr8MuaJ33B6QfmtpjwOUmNd1"
    "Ld0kvZ7tJUmjxTIeqT/uju4RuMtOObmusmJN4uxWY8fd5iTeV1musLplMo5SCRuO+RqDrbysEdrd"
    "sq0mwgZrRFjj7nFwziUGW9QCwcBUo2VnnoMyiGelQRGum5IuPxt65Y99BsFQ7OpTaJxPlciHUQCV"
    "E2OPYyCeyIdmXL/F7DL0u2Fqtcdjsa9VA2rEEfe74w2o392ZcuBnnDaY3uHmcxp65sTB6WgJa6XR"
    "rmSOVJzPfStbsU+enQMA2qMZcWpfAeCKhAMv1tkehMjsarjtsaeNOWWv6s+1eB/hC3pztGmSX120"
    "uXBqIWHQQzir1GqTZItVyU0G0GSwpziWkrdOtm9j2HRN9tRW/gKftmelBFeQT6OLOHWXyzJSPKK/"
    "MSq9kd9Lu6i3IqhBE0EdSILS8WDolZceXxFFokd798WBsSP3K3bkGpPtQLla/B4dHRjEnGNnh9g7"
    "X/XosIzTsrWe80ssStRyfve902Wz1aV5TzNHG7lTrGAsssN4cIDaBzGZz+TRcFSCY0sW5xe/wpDi"
    "NClHMn3fyc3v1fPdNZFWBlP5u47nN8vLqKsb3pVJdsSOwQ1SyfryyoHMHDu87wlCrvXw3RE1tFXf"
    "uxNHBodWRv8GKm1NJ2jyKm2eNkJxHKSzVRELTPzDMA00iAVyctA4bO8tRgkiMYUjnlg5ajqWw2Ci"
    "dWHpo+O7TJA7nKyHm+QNaQ+Kb1Gra9NgFujpqECRdGgpZ7SdN0duLKXHYpjPl1Y4dNxDPWFlFKxL"
    "F6ogg6ukgnp7uzpSY2HTHyAGNWwaYvDrMqtkcso6BfDAwhOa/Y6+yiNaJkHzqIeMhq+kWdFdm0nf"
    "8kuV72MncHia1XPlPI1kDlz1zW0jmvt7Fpo688gDuRq17NQjadLG2buvurhuUbVX+wPV4J/UzH9S"
    "M/9JzfxHUjMr2oaPZYTonRqTS7Grxr5LK9k0vX3oSW9vcs7tW7cGG5TSOwPxdS3xblVFhrLIXVRL"
    "iFgXJTtsypKqJSqZa8ENCy4zqPX68wFhf2XtHowShq6XiX57pPPQvUFcUfIr7Inwri95lAHxED1Q"
    "dExj3edbKbDb3XxVYsgcL4ITZf3Oi/j1tIgwwdTpcw34mAuNu0OLjOjyeCs8bN/e3nuwIy+EP9iR"
    "d9XxrjL8M0muBGzFcnkS0C3dQCQT/WdUJFGXDu5JIG+e+26dB3jP3IaklRBR1Y0CdYP9h//hBUU3"
    "29McMX+wAxA3gcyKTnD605//jfiMugr88/eBLPKXSwMmizQYlviVCXL4UjCCNCfoxHxZ9eMwRSAm"
    "EbIB4AEnwTxaLKLg9HP8R1zB2wc73McFYPVQzrbg9CGCS8of/+rOPphTFpx+kuCy3NFU+ceC00/n"
    "eIObjSa724MdWIrTe5WltVQlJgL+U46Detgp/VeTC54wWPU//SMgLnzLjUzXJ3h9U04ywg2XdyfV"
    "3fVY9pP/yHFQSTu9MqBUBCY47YUH4a4aC8CZNuM0X03kcERVGW5ZDrbJDNbFDEOwaQGIJioLwHeR"
    "eO7q7yJPY/iVAqkFp16KrDMfhmCeP1SPGRiuzWoZeBZTA1BLYmZYgyZn+w9/+W/+kzjHlBR6HAHJ"
    "//T93wAzLsD8muSLXCSpuEgWeg08M/BdQOQ58JuH7gt3FoY6mnpITJ1dllRLPcrsjMIDH3oGO/1l"
    "LsYRqtAu/ertW7KrxrAweXNZKeXuEVc3DRTal4NT9Qj44kA+XSholOofnH6VgfayAhaFFq+kqs6D"
    "i+KUqWwOix6FD3YW1e6lJEhmeD/+rUSqjDsiBx2/gEMRY57FAqg7RHhPVmBQj5NJ0hFoRhexBXWV"
    "Ghaok97lPOB1mjCx4HEUj85s+jk9kwch10QArb0dmb9YXc+BZcMGFCWZ88txnFrHqQnK16B1OVAe"
    "rZaXXYxHRemLO3s/kuzLhVDkJRhFyZ29H0ve6vQmDnT37JFz1A4erja+CE6/8PKUJmBnMq01yQQI"
    "jXjphyxbAXCY8iqr4/hgZ5VW6UobvMB8v//zL2cZFfGQNBEjoa0ytVnok0HaDX/6/i+aSfTzfAJa"
    "JMghsUzGKFwjzbPZgk1YWC+JHGAdylWk2DhhIkED+nwe+XC6spPM+cXYEZ740z6gD+Ep32DEMBld"
    "9QFqdriMYruYlg4L8B/+s1qzi1Ok+wu5B7+3wqmRpky6N+w/nLCP8JIE5kAabuQwFg/GJHlroriO"
    "NT7G3caYGIVwV0W0FvH/YhCXcl2dV/e8wdgCZCVg/3A8hk3OdckWc6Q3mIedZ+7MRz+zp/R1BHI6"
    "1cnZmorXzeg//jszIw/5q+k9TsaXCd4/SyOiI4erbDARNOpYPOHPr+mXw+RJ9iGVupqcB2WUngZn"
    "5lsKzSf5eEwMGsHh6qMYIIkACwMDXOVbYa2VPq8mWCcn9YqPIp7NtUv/38w0DAvUUymi8TiJLhI6"
    "40RJrInRXaLN56A1S6+6WZ+D0USbMf+z/22dX8369VHIlxHYOz/+dzGNCjoDFUngYL1OIah64pSd"
    "w7/OfGfgrIn4QVOovUNeSYnNliLh2C32VYJACgB69kQaRiwC6kdO62wuRH2NwAH2Uaz9XaB5jGO8"
    "QElAmWPkVQ41kodEkM4EqkhRgBQAEl8uKIkAfshjarP7sAEnVvCNVuKqeedsTzwijSexcGKGT9zb"
    "Mm3qaqLki3piWjEBDhmncTZGGlkP43xcxHGG0SSDyFI/q9hWW01SveVlCtSAD+VvsE7/vZA/mnCU"
    "IGT9Fg3isfwNIP5EyB/NmLqyXairHloPRaU1Ag4B+iw70MFAKFemYeiX5U3nqurPrtjUriiXja1z"
    "xA2sdy6XQFEdnMLRmlQEt33KtGaswLMJqsaCxUm3mJDyv8tjpX+5IsbJlXbljO1m4DTCDfwMLonJ"
    "bFe1Z9Io9hf843cWBXidAtJLgX4RJ4W7iRRdHQ3VLHF+xymteStAxRF1j4W3A8l0NmalFL4TKy1b"
    "QIRoowE5l2VAJhsAMt4YkKLafjBitwbC2ieTPBpUdsBq5KSQBqdfy5+i7uL4jBr89P0fa5FYKIBC"
    "eK1Q4Zqghguwh6eKips06iW9avJgYDCosCk7EVPzqk/Vg9Of/vW/FepXdQ0ruoDJq0SDH6jzp+//"
    "F4zGMPU7Pjew0h9JyUdqguVVkDzFObdKuJo+im94ZsRpioHrljjzcoAnSGKsCCLGxJtrlFKjCBsz"
    "nW/pkI5x0KzlVm5ihHRZqWfn9MjRxnSxhKUl/wwT1g+B+5FagIZF3R/C1mJ9MOnhOVNmibDKM4yI"
    "RMEm5VTUJLuCA2O7S5L5rA7x0/kMZpCWftSlgzj4ubL5U0SGVuuU/rSHiKQ7YCtJfY4aiYTIfzcq"
    "Fw1OMO7Lfwu9JA3S3qIRdxncKBU6gmtlQ8d4zqhqKEhXWdEztoqB2hVAqSSotBW0522agyJeVJzH"
    "mAXr2Ra+1GW2hWXWV3zVS94AlMqz9tE6h4YBfHzFTsGHV1dc20iKR8/x8WyV8t1rrUo+OFV/CWCj"
    "qyhFwdHgZW+Cxful902htQYEXjszZIM/Tn/6+7+mS5Cup5OXGeM2vPIPUL9flKf3UF8rRZm/iDNx"
    "IrL4pfjq8WfnMWoOYAFH82ULTwlSR7ikp+1wFpetgHoEbXFzI4LgWIJ5B0AkE3FyKib5eIUrgI0/"
    "TmP888PXn05aCV61AKOBNLEzMBNQvOLAqzTlF3z9K35IqWjwRuoc8qU+Bp/neAccNvyExseXtLsR"
    "+wWATUgPNzToHd+7pxFSf0isQgpowdxK1ONhzNctWLBAVXINOuL5qkhbwQ7/7i6LOPzVYvYBzf/k"
    "nWswF/JJ/NXjT9GUA7yzskWv2rdB+znM9d50lTHPnRPGH1NFvhaqGaRiUPoHrx4HCwDfd1oqcECB"
    "Pv47xJQq5vYltNEArBY8FRnVtduID0RAl5wCMRIBhnthyW7v3YuWr7Ox0BjCwkXzqIUZ3XmxzDsA"
    "oASD/ST43Y+fwELAw0WOrq8T3C0L8YK8Y7Rb0csoKcU0LseXFhxOcQFol/lkJKFyzVGMIoLaMhLX"
    "wR90zx9/3H1CdDViiuyIQM64++T1IobHyHzThAly51fAUYLbjoyuTl4r0OLkBKji0ZfnTwKY+T87"
    "//ILWJoiyWbJ9HVLzwJJ9/q2DSuyyibxFPjaBEPvtOQ8L7IW1JzUJEMctdUOAQeYY6uN1N4CONQv"
    "mbbe0g3zF21RXhb5SzpWtPEtBCmrMtLR+b0V1WfmUNNlhHuB5I8ZLGCjEZcNmQqKGCQqqZwJ7Z3e"
    "tThtgU7SESRWO8wZYmt3YiZ0JCx9COAYRWUsjwB2V9iztfcWrJ9elLaGUCFBaiv7yVFNU3rwBajP"
    "0JBfWpNQrdyJlKhlpNE5W1y0VNY0wD47wbkGkxRoUWMHJKJMNJrDFBaZOzxFcr6KOyyW4mcin4ov"
    "KYk0xEgv8AjeDdm9LROxFEnPouYFC4CJBjIIjy2xGmucTVqEXolHhYZudxjhSaCQaMtOk1R1we5t"
    "VXVc7XFKC4M87SL/7rvojDRzjoBJfmfOrNL/lILZkgy0IyoLeJG/2mRGsJkSAh8jsNvkygAAe6IL"
    "mFVA/nEp2hNjXpNfKBF5QU6VX7MT/dFZp+o3ChEG64OyCLH1Px898FLFKSgcVUTJWmxGlfZau3rw"
    "7LGnLKoGpmycdFYnLiAvdYJ2miJFQwbWS8mHVdon7hjeegmaGs6jV7+kZBFsSddlAntYuQxr9o7u"
    "LQUOrurO1ppOyHrdTkiLT+7uWAQ6g0qdtQzVQDhfT4Mv0IzBGmYLkJ3BRwn04bh7J/g8n4Cii+Hn"
    "4FlbbrY1pL1h5WXQIaBqB0q3jdWtskXA3NfhjmJCoY/Mmvkxv07CNM5m5aWkoQ1ZgVkOjYTcLpoI"
    "nn1JaexczEEfBzSjUGi/amS7IFOhfUhnuqaNVLhDayhsHoKGc44W8InYO7ZWVC0TNbKwg8Wp8R15"
    "nNSczZ5quQH76iyTXp83WCF7gHEEGhNTTcZUUzLVTGyqmXuoxsd3aaUVzk8J9rO2NW7T7Jnzqv/K"
    "w6baSbKTuo/nqKt23M3knekdMG0N1dFqonH1rV7SRo7lNKswJj8fJCeYxQdtSRyorF+Hw7Dj3LA0"
    "GAb/32TTqv3j1FrU8Pktu+IdvmNlyjoQWTl/Yr9GHszhsR/+jqNtcCx++I3AGwDvcriB5B4zZKun"
    "Qsd+ZmFlDxLYiFvrewEw6SH6CUFO26DMRukW0pZoS0C0pJ+BXAqjyQSUdZlvU2Om7gpYKovOZ3X7"
    "cL4Nd2LrzUZTGTSgzFOeQTVdh5R7cn7q1Qz0Jx3gQYgfu8BFkqDtV7x6YERSV+eV+t4BNKihAlsI"
    "+u4Yb26OEzp556sFfpgmYs1QwYBlIqsb1yzO4qIVjEGLfwGzQ9NFmWrOWsRUwatcK4rIL+UuITkl"
    "C5wgSemmnpQDrQWB1UcvEgw+fmFOitOG3tGKSGU//hpdSYmnqWfml1E2A84m2Ha41nzbhoSGtGdE"
    "xbIsO0N1+MUvQBNexPH48vx1BsId1NoA1a2XlL8IlOu+A1UoA/HQUjJA/qtXXR0WG4tOdTmfgD3w"
    "BZi/reCxRAbD6oCN1pxsLk2k0DFDeHWPfNszw1Jkw52mxpLYx5ZWHdiv6WM7l3kKhim2+3KxwKtK"
    "yB6ukpHJmsCI16Mzpyco+SsknprWbjeqUwSjqAnCq/RbAxzr3eKHoPY/LMGggWMNO2EctgGZzwRF"
    "3q3K0RmKPntMZFH5B+O4eoLQh1lhQsHHy3i2ShRLVvA8PdWIJxX6NnppZTohoD5vtS3Spkbt6ybj"
    "p7LY+GSGVgiwINlYQjhWol2dS0BvDSuy0W+v37EX8Ws4VLgw0u1oTRQmwA9DaMUi+WM8REHbGaF6"
    "8vQB0KoDji2xqisWcjDiyB1L9VN/awuNhwPC/eHvKqT7w2868HDpBsH5Ica0xMNiskqyXD5h36aJ"
    "tmOmAFhx8jUKiUoLBV557Ph3UvGQq/FIv+Uf0h0u+5f5Qj3mEX74TShkthqrxwUqaVYKBTCM8eWP"
    "/5VcKpNkDGaoKEHNuExU4PyYq8T9+Lcimc/jCYbefIaoXsJHcPKj8esRLts8GRf5lD5uhSnIyBgw"
    "m03lyFIIHOgJM36AfVAGHdq7lPHTEfMoIUSl+MS1SrJVHopPU+HKUcTu63z5QiQl8NMoQ0V5itei"
    "QCFYpeLraBG/OhZWMF4GIDHXCH8uoxS/4bWaJAD9Mz7n6OvWvjqAD3Y52RyJSnLnQKDkCpyrBy8/"
    "Xy1j3/poiqXfazRSHWR1XCxYd0HxmVXVp2O6VE1NQg2NBolFgBkRKqhcy5zr2K0+ZvtrUrG57Py4"
    "jrWddqqKC4hWhvKJZLJLrJNPOsrK0+DR9gfN8juyIyJ17wA6zopoPo9kxgRm9HTsyFGOGvCCdn6S"
    "eM7dscQvAZqDnQTbIGLKA8SZqzson9UAiF54GPZGYqkyPrE2GeiMWYwl1NPkCm/tyhROtTx0rwL3"
    "CCgNyTlfIVWXEXDfmEiP0hf51q5vAVycMFoGeLMmkkay7FsCuxyZn4toFknjZwFa98u8mMA4Xz08"
    "I1FMnzqAKYBugUjmdMLQhs5RXMBprGycXt+RCYvJOCCWjo0B5MRNUjLAuTF/ACPD0BEH99wR7MTz"
    "xGS60s6odx1xGS0vyVHGlm2Hbk+tFoAC7hH+sKH+iTBJXSx9LwEJ3OhiljO3SJOLuAA4GTdUrnf5"
    "3AWGyRRiuqKP70VNO9Xh0B3LedJ/oBf6ppe4UM6WCTq2mBxr0RzZIZ8bZuljkh3NI4k9HuO7ChfE"
    "lJ6LAlgTNKQDt1pGgAxMETPf0V6zmwQ0+rM28xbb3gOVtEOnol0XpdS44kZK0dvMLkPOkWB0KGTg"
    "mM6xx9StKq1oRSgLmtvbqF0OWExbw0jCahtLFLEIo/E4XyxQXGkXjAceiSw+8jLLXMIDKaPzsKMC"
    "ZRpsDHAOpDoUoZmdhzghgqhl7NV9o5rlE4rjHCRufBd6z8+omcCSPyug0gnKGdhWxlPQRSzR74Gw"
    "zVYlqC7vXFvAb5/X3AE+R1bTyvwuanARuxccJHAltGgF0syxIj4yTIlVggGyqAzVYQSFuEA2mq6y"
    "WS6uTIP6GilqmfHYVd1aoiTxUbvMV1c0BO67Rn1ldTsmPb0V7ESLZIf7dBmwhU1lbbiZWsR7a1aP"
    "t0Gyi28tdiEBfwBb62EmdM5xEc1WemDcPpdQRh7fvA9ao6de6rTVda7me/pg6oNKbbdbbg2vq4bQ"
    "eFXWk6FXjjeHBdtr157b1KZtcTPZ2/UrSWUj+ZBiQJuxKrtTnV89Um+N/mKs/qaudADpMpBuwdpX"
    "ItULOIOhV7vCPhRGoktNmG8qRVzCIi6xpGFyjJlDlNxRqEsCfBFKGQCNhGPQOuH1Ng+A9T99ZgIH"
    "+oUKGqyftOQZPq1PxwNQPQBeQgnvugKKNMI64uyyoCCL+BDUlTFexCh97NgoymYs0JY1cv7gxoYe"
    "l7rXHdPmoJceK7SDNjqxAa3J6mFUadNKIzZjYPPtDh7ffku6Gg1odq1/fJtMRhaGyeS2iiAodivU"
    "pKs4Pubn9vTpwXbYyU5vgJ292rgqHYVA+9hLbnZQx6LqSBFWdX6G4jx0qWatem/JC2Uva9bruINq"
    "Xudndms3xAlWR74NQ1Md6szsCb4RszS/QDtgYd0zrPCHcqbUQgL2repi6YW+UZAFlDOV9wFC8qc/"
    "+6v/8z//CIShfnr7XMg62OL5oyIGhsMvtRccoyVnZZG+/zAt3z8PbjmwHqXLJCJPxILYBvlY6XMY"
    "6t4SUgqAS8mMzIB46AKO9C6DNhhDa2CX7JEIKdeWbwgLKjWAeff4yWS0GZC54nPZ9nkDEyW/QLSV"
    "K9cKCubzCxkUHONsI5jtMuhYPzBZOldPlpfJtNLgKnhWYXJUVVMr6Zr8aaiwiMnf2yIAAAfXOGib"
    "xwASnsKi2w9pWHh8Tv/aLxR25/yHebXzzfutp1H3u2ftd3Y6rXln3D45Dd4P3h+HZf4VVtE8AxOo"
    "1W47jtAZlv65SLLIeFMI67aakxvdU5mpCoRqtNXJTfi6f5cIuSspHFmWjcqI8ajwKtp1RfhycA8/"
    "0q6qGr9VL+yhMLKlfKTy/Z0T0kEV1cHNXAr4hOVcjL46WEV4cYgNp0YMtObvFfIZVnDCPz6Kp9Eq"
    "LVtO7FkzLA3CeIcFZqkpygHl17wH0vgsf6lIw8AD0ngaSJcQ0BqTqKLJeVxGwbMwycbpahIvWzRs"
    "uy2TiwwQHTCBtciv4kYPt70AGChdxbWZAdehxVEKkusGx4P1z+PXbW4WInuVp63taw6zqbXGGXob"
    "06RrzXkpvB1wdWrtXyaZ3dp6xYtnXr3JSWFwv8qTrAUHvn1rEg/UH3or1kUaGvfBiSDYJ1BRf4P8"
    "0+3rQlc1db0isGXbyFvZ3ufrqPkiHX+HGc44YVQPS9Ki3QRtZNF3w/Prw5LP4R/+8i//WpwrZyd3"
    "Gkk/Z452KcKSP28xnV0+YifEt+wiKZNb6ZUQ6gE2tfy2yqunuptX3+pXeNx//HuZjBvcypZJ9i07"
    "7eC1LmyDPvI0ukK/7CSnkD72Cm5DjmEAy8nHWBrxIvFKZL2YfAmFl9RlujLbXLuB9VpbyUa6tytv"
    "1MUFT7utRA736yoUuhYKBgd3W81QPudPAw2AVCYmIGQxGQrP1N3fI2mC5iVeXEXFu4gZR1CWdjh+"
    "UsSWHxynhrdGhQwTo06VUU1L1MtiuYFox67kDf9Jo4s83MQtThfKpV9ckIlLTlY2cmtu8WPtOe+w"
    "kylhD3rNWb7GdYXMwiKfjYxFKxdXnquOPDxWFgDl5T592sfviQSfydPYR/pX64t/94fYM3jWeTpw"
    "Gg7w5fsciNjRcQinw67TYdfwnEqr/V5Tq/0et3pWy3xr0CyrKQ6SWyleg1J/d0MV7g2VOEqr8R0o"
    "kE61vfCwqBEJmFs7gU5RgF+/Uxpe7eypbo4eqFg3X8j5lsNcv/iFqD0MOa625hXmqgcc9gCqvUMG"
    "yLtC1H+kOHQd6K3vjXObggJhAVDeunbEqJuspCjDWxQRBWNqdjm/k0lzAu+lSAuAk5xV+TcNYUvi"
    "4I5dA7fLcP2C2xrHk+DIbV33K1DSNoqCbF9XFKxr9u1K+qShWRNsqIOhTX9YDfS9c10BEYLNPLuM"
    "gf/e/vin9beYNIPvQh1FjdKmG4nNIhhvKK5JU5rPDOOEH+GyGEPz57RhBhdzHW+DG0i/KOH1RzBK"
    "mOUvW+3b5zZ8mBTym3UXI48ZEZWk/vtY4JBy1Hu9+85LLm34mCobYgOqoqlZWGVfoJtHtmwjV9bl"
    "KTXcwLTWlrKA1vLcuxKFfEZzRvy2Tq+uE89O5jHBiqgoI0+wonLx00yBe2yHIPe5G0Nu1z6u7lpT"
    "vnjDoQvO+AawFfiVvveOFXinl0xsofjMiarXXPesq62Jz69RXqR/GG/FNvqhfQtt9Xszh7R3uStL"
    "Zg3iyEg7psM9HCa7WkyUdeSU3KvHqNGDCk2hA4czqPhTrRW83oZnc/M6y3bzH2RxClfyTdFheQI6"
    "X2CpJUHfpKigPhag1Zvm0QReDcRH6sez2i0h+N/TQKkt0HhXfK1+IBhbbcbrBHugXttPGgAWCQWQ"
    "oMNQPJZ/P3vmJjtiUPUTvPp8QlMKYakmn2KB3VbrKYZBnhFd0NUY1Phw7UNoaOWX60eo4JgflkoT"
    "BZ6AzSe8gP6NQlQqRRiNQk5o5sXHEV5dJCRtTRyMjLbr2bJSrng8Ge9pJeKBvQIfcMYB26ZtUIsa"
    "NGAzR/J8sesbpojvEOSgTYO57HkKrASYs1YwMTOPUw5cLNb09fREBNb3lbezXQ0Y115RPeWTaPVX"
    "/+UeDdWpwpLopnvjJvI9+IZdVISAAcI7bnbaN9Q0O4gLLHW7ikjx9O8IbGhPT3skWpgUL6OIodOf"
    "KHU1v4gL7FN9bx+tkXg67IhhryOOBvD/Bx0BasSzp59H5SUqFy2zFx3Raz+zhJOep9Q2Xko9xEbk"
    "fRHcN25vXD2z/ro/SDV3b6hhw75JSaanwLRrlHu6+A6kXmlgllIzMDzcmyygtVofiOei9c51tfnt"
    "/fZzPmIeUbfmeNXua5H49IQ7+XkD3QnV8S6LVTXbOmCIgwa2zVk9SgTXe3ELY/Io4RS/L41D0Luv"
    "qClacoBTaMHCwVzHEWaZCbyNfh6Xq0UYv4pNJi8V7AvFozwRVHwOv0b/oswXHZHhByZj8S8/faT/"
    "/vDhE/23zFFbl0LlyIO3nmoZ0FFbabn1jTi5a6JOLVzKUkIvoy7ZtkyE9G1RybYl5giTzwt+TnjS"
    "ofiClocep06FCwomDqQrYd3cpPoBKHwrhet2eOc6NVIwmFAKZlU4i5MJl1GR5seUw6wqJIH2OAZF"
    "EpHlVHHKjV6rMBYScv2EOCPmhZMaQe+2zQ2gThYCVZKn977FpJqkGUVm71jJ5x+Zpgr1d64Rhlqj"
    "W/UAs0qYtd2qPDdXu9RpoDkHNmKT4+qmv6fvUpLr+S8fdgfDfXEFhyC2Ul5DUNMmRZRIQYhlaq6i"
    "7Ds5iuXEBJGI5kGzXa3wq27Wc0U/IqrO9rnJNZFt1rM03erncjR3f1QDn13l30mchVU9wrtDFl2E"
    "Vto3upjxawFjlYwbp3iOkyksqrqYYDNEvdG+c3JbCfd/RcbIdve29GWUWkBCv3GKsNk37en1ljEG"
    "1a1bgermLigeU0XKqtTlYSw6QC27b8kEVM63fWsOltS+REyod/QANVVGdqk76LjZmtsZunKdWwBD"
    "VbCzt5WsTfVGRjS/yUgbMVBqGKhXOohPiXwP1ccrPsHPUchCKho2GM4w0yf5Au9Yug+5VkK1ZgaM"
    "R0UzZKgd67Ul5zo5G2e2GIPmpC+K2MUgSctDDyg0IH8sRvSqt0iQjOE93n7F906SEL5XN1agTVMZ"
    "QWqnZjPS6Q52cd57t6qWEhhnyYdFfLVuFrAlFtoyw10iuTlSG6Bk6o0ssZRXuaLLdndVHCEYjnUS"
    "jfGWgLROZLUR2Qo0Hv6LrmeeVC9oSuLc2RGfR8WYir3KWBs0oZtZCyw4ls3kTZzWcNnmG2DxVYzO"
    "JLCLiljBwBscixXwvSjF24fkq5D1c6aA6xIF0AqUJLr3gKuI8bVQEnb9UqJEnG9nSiJXyRa395yb"
    "ql/HY/oCPVV5cmeoSulYzdrNd0FlCzMowqsVBdT5R2eXSTop4qx1V8GYtluUB1U+SYE6tRi3olqm"
    "S/5GRPRuwzkvXp/HaTwu8+JhCmxEfiNNfqaqU/1+O6CrvBM6snZ6zw6CmZv3ZT6bpZifxVZ6RzfB"
    "opwwsZCzTk80am1veRuuLobS1HmsqplLsrPWFnA0SHDqDCCBy5BbhUX8wBCOVcwXZwvE1rqWmUPn"
    "xN9GHHnz0ZGFhqxI2a7WZLIZ31OJxTNSFlTtykASS70kZhVYlQWtgSfDMqqiW/tuPqGbVmjXWV8u"
    "r6AXVxZFkvaDYx+Q359OxzRKsdiUoWDZzBSUqtSe45Jalh/0o0g/b/KtGs+qbCy7+TysyuGD3yXh"
    "c+/7IIqiTgUoXib6no+/i2Qb7qZJ9dEFEy5XsuY/Oer+FTvqZBIq+evc5k5xOSFR95w9aZV2xFv+"
    "4dpO/2p5ugC/3hZoxeR6bdtMFfO4vaddHTSicXcony0Zz2toRC7qeirCQ6iubpRPQETkq7K1zoDr"
    "iP6g19NqiVPtLwisqnLlzKavhjxi5WM2RQw/zPM0jrIWd1efo/uWRQ/VYaxW55AHq/4FoXZtec1A"
    "H8htsQoFylRUGrZQ1RW/VQiAtEb/1prXVE3OW5tR7kRj4cY1UM1NDE+RFrNjdnkR9D62LVaqPwlV"
    "5Xu0MertsduYiitv0kEWzvGcGrJr8S4s9+Ofedvu5z3aTnPcqE8YECd7P/nyEW1a83eyAkNYeLfl"
    "pHa98eaGiY80E/m9mioOlYuIiIa+Z4jj29cA+SX9NYm0RY/uZbzhZX8HJ9BSwHyCa4ORKVA4tocP"
    "6t/tCqwpqQ80eFdW1RMAwH1EGDWrUqMrM0w0MPujC3eAs3+G/OkGA9LzcRR3DPtbDOsGuseOY2ew"
    "iel7T7rybSK6Z/zNwcMZecjkm1BwivRP3/+5r67tT9//BbnbZAEDWKQwsOMFHtEJTKL+1HZiOXG4"
    "D4z7hrtrt5UHiPbr2L6PEV87ssweugehL2GzFwRkx9UqT8LnzugjfVdwlb0r/SH6Yoz1sYtom49d"
    "SOsej7gqWFlTzsMw9FU9DMeygYLgFDL2EoU2mvl6mk0c6tVTX0PRFf1nFnXqssqcSoyVMo7vGQuP"
    "WAzdSAMGU2VRIJOU1LKpUk1Cf8ujbdeYckGapvqzHRu1tjOHNmlvVHKr8VvOOYbZ2LMzfdWHNZr7"
    "2m2lveJprAHfsxOp1KKaVAKLjVOZUZnWQI3h3LxzTUlLFAgESZneduWTi9clXTOiAqJspWAXzK0z"
    "cFBY16ssS0HtLb9sOh8rZbVWhL39/zCdqTqeX3r4ssA8qV/b53tpJJxK8HUVKwj86DbYO9pbWod8"
    "h9EoFeS3ODfOs2cnWDFpLRqOWYuYKKBNdpr8vPnSGGucibnGCmTPgXQ6kGknHV+PnQoQX/Nmncg6"
    "ZuE5lTF7HI/zWUbfQsZzKd+9jC9eJGWthfKoNRWqU9o+OobQtxpnE1UQR3CpLGl1OpUpnJrl1bp4"
    "2grljpXKbmxbmJLlT9yiiaqeuYbKN5ZwiUPBBROTlD7ERl85EblbP3Gkywu51YdQwVDFhDqqmhBx"
    "c20qZzlwoDQxHidVisv4WemBey8pVN2AYr745CP7ztvTb1a93V6vi//sT5/tzLC0JJOG1egPo+53"
    "ve6R4PfCuTS3fF8/VHXCHPeUlOa4EF992rKcj7Q+ZG3r77spExsftKmBz58kjaR64UXLhlMVM9Ew"
    "0HUwtX+ptDhmpV7khqNoW5GVRVl50XWoYRFL43Dilm3Zo8L89BiuQ7JSrFNO5kmt0iaCt+tj1otv"
    "usP9rFqflsdEJ9czD+TSlAojlX5+7fgHf16xSgWlYfXepAAnr7hNsvLW2LmC2pKOZ0kSJ8Q52Mdq"
    "MQBdbN3DayJj71fPg3ta6HawdabL4vX1PW81SVyr1rp6kvZ9wnWlJWXKX8F5clgI/9xt/RWqzNhB"
    "Fe3DWAw2B8mcYd5ikJTdT58E5nnBqmbfgAeyRb5axWMWl1/nYH0ubVQkC0QI2C2cJlgSscU5bqec"
    "BkYjg16kf1QYHt7/KZe/n5SXLcBOKvZypvF8nmSc1K+GosxANQKHIOJ0Gd0graJKewPNxvHNNJ7E"
    "QJ/RzSxZQb+bRQS8G54Cb41vJmC9RjtJiItEoEK0ftrWcl3hVFHyaAxgExUKT3vktGWRVd8x+B29"
    "aBEc1iH46wbfgv6w8x6Wj9Nl465YHuvICgaO1dUoZRe9t8MkX/m8hLdI45dFMqMIv8W6VZHIBnFk"
    "uiCqXhH6/Ie/e+fabSzFx+0PvyGVzY5rBKYIZv388PnY+eaihaUIbzgpocRwBf9dJjcXERaQ+uZi"
    "h3eH6VgyJv54hJuKjd9pUZy7ygwCutbH7ct8RCPFAm+SsTeHKu1fSPsldOr7Ql+ArPuCrrBRXzfE"
    "IOeqii3eYM4VKEQJ/oH3WDefpv68TfNUmVxUw9JxMdTmJh6Lj6226/GXlveNcjrdLBNUydL85ioS"
    "FzHIDf88VE14HR5ARmg/0EasLvdZmxZ5tt4FSyFzHTwmcb2IrUrucn5b9rJvc982bYHKY2ncAVVh"
    "XvkI8+qq1xpQag5djbNbN9AQ2cU38v7QDRAf6EHjhC61Fv9IOyCR2nIHfL022gF1Q/bOHZAN8dgi"
    "Hpe5wNTlnDh21LQrplPzRlTLst7US0lueKA3uFM4ErsdXbWtP1x7tbCRK9QuIpvLmHIy6Hrkq5t0"
    "f1Hdq9z1XoqurZ0fKpdF+fWKwiWJSmgUH+GHxHMursLu65RAelbaUwP3hq8pmwcbLvWaC9HbLBtA"
    "WcJ6qywQuTCYp1nhrU19G2bKF6TeM5t7w5+OtJ5sONH6vanG+ZkrXYmM0smbQnS7SH0F3HNDqDbb"
    "JkgNs5XXrezpqrvZbzBjz0WsDabMvdBMQM1Lok341iel2jZOR09jmkOr9zAno5gDrfKVLf1gwwn5"
    "7jptMCPqhr4EOGLv2iWgObDAuMBhE5g1OpFViio+vDU7a4NX1FCB3LA+f0hxA2fyFFHeUbf1b1SC"
    "S3KD2Ve+ZTJfxTmjyGWuLDjj2ZDDkEPEKYFer0TnpFaoQIolDq3KoetemmJ2bbuaXbVa3IkZmw2X"
    "BV9jquriC671RrF3a6YI23Olyin8tQlck+leAW4PZjdqgGNdHNZF+6I1usMjvRB40kD5XVJcDMs5"
    "vKtKO+saaaZoH9U0RMoEE1nFnOoqhgt8GzibqRtbF8JrOKjPH6o61e9cu7X9btXJivwHl5QEPFzP"
    "naO5KUD9paPn3rNpUmFv2MsWvtdajG9Qkq/Aim/fLMbAvvDNtszL/sxNJZnJc6juUkDPah+lX8Pv"
    "cv7AREnusYe1Lz3V9BYvSIfH8RQli7MoxrOgXIn0hr97f4M8Cde0gdW1b9QLr+buYfcURLUrnXBt"
    "cFnaw649X+flb9DXK28RjlWR9be2x5XPxnmPA68rOgNrX76rbXAdnrupCpTZVPvCgMcK8n/fTuTa"
    "siEmRHHC9YTiNbAuscY9ZRmIR4jktl+YWP/FB4pqWJ98YPwsS606fPXDLB1RGbejVrOj7KYOq/a5"
    "9iqEMsmw4riyk4g4xNDgPfJ+MsqsJbpbsc2bfafHcsp5N2UtOVtZQ2QiscmD0gBvz+fOly1++v5v"
    "dKn2iwRMnxWVwsZCPM6OoLf7UUN//pKVBQUvkeiaZdLv7P3OqvwIrTQ52b3e5e8ZyG+6dvCzrWvs"
    "aaqUVSTj+GplEbYqHCI1Oh6s6pK0WlhuUFmYuYHLydcyaZJDHeS05++PmMs4lGgZKCcpX0XjCOtI"
    "X8nM5XeGcNVUtX8qTI6RCTmXW7oSlb62Ikze2KN9c8n4M+1bE5Jm3/i7UfWQaPzSG7/1Nff49ysN"
    "1OdRqKiInlSlERUyTeaP4+UqLZdW5mal3Tx69VB//CheqgACBlrlQtdSiPktb+95PINFr7yuDIHE"
    "DMxGffqogUKfJCpgQwet9qk7fUpq0Auao6cIJaIJJ+67hEPlKtUAH/P1OeshFuXCF6aYZchwqXTB"
    "scA79c7zpcwMglfvv1+rRoAtIruspez0NHlmXUzW7cJk+Qli1FaIvX9igDztPQNLKMr42+TH96wr"
    "+3p2d7W/tTJKfUGBlhwXTqmC2a6EBvynhuYxtUMJZBW6tGMtT4WkTD7xVlxL1FjU1IQ+eLa3Xloh"
    "qvWQSp2aDWa8pyr5W144oq95ZJiqA7rny3gSmLtEufU1pAxzLXPKmCGbxv1WErvWyBBekuJBxfHk"
    "OqiPiOjPeHSUSryWF+pPjdCXQMZxt4Lkp+bLIZeRCnvknm+MXMkCNObeYWJcZnRNUs1jS8To60ug"
    "eS7wAyqIkvkeCsqGUnrU85qksFBJ8SbSdJrEW46d5V3m3IHMtb3EZEcuOM8+ZeGPxytJBEuaZPiR"
    "ODN9G3xcvsyLF3KdzbdYknUfcOE79jjNSaw/b36XyDOreZGDIkdbq0SdLGJdUrDLM5tfrwgaZniq"
    "eelM1dsGDUKR/1PJz+jAPDNOjcCVb3JSK/htfbN9MznuP7jZpPLtPI9W6WE99KhyutuNDEfBoQ/3"
    "5PKTCkoIedcSj7C1hup7kcCcK5ekHVVDq72VeZKgbMnEMq3X3msO5+D32vHbyRNZj9PhL1uuu0fF"
    "lyaj+m6S/OAv3j44wdNiZ0us01pNf6WqajhtV7S0JuaZ+uy7vIfk0zqd6ySuwqk/hgurrKF7dGnp"
    "4oA1XwusYmZo7FTqAK3emit+mFUcdXGTnlnX+fTHpEktUr/uvCZt21m6k33Bj9x7MkGYK8Ka9MRt"
    "gMt7gAYa1sGP6T7zz4BjMs82/wKumxj9ZlXH1E7fq6VOb1kzruI6MejZ6dW/jcpo9SzXn19+T6GK"
    "0ZA3AeovmWcT24ZQt8q11UOYlPTtqk6obhqQyU/fsjSJ7FaZ9HpiJraqPmRLXzbKpkkxb3GZaX2P"
    "Q39o6wPxKC+xDoipLoMfpftmNej1j5wCO3iB4npNsBS/4gZSDH3lmj1d5JPXYCECir988vlnaAU9"
    "WAjKzD75JoATlxejt6fT+Gi8dwxypOxOo3mSvh4twaboLjFefbyAuSbZbDSAffomOJXoy+ioeISa"
    "hU5/Ig0X3WyX8SQKH+wsTrFq2a11qDHxZ0sipD7WXur7A9vWmZH9MKXpjRxRdjadIyRs4vjQd7O1"
    "GVWQBc3lwOkuabUIGqDvk2ohIJmZgiqhLUIR/jqRByB3doAMrfIBI4HJ4zKaDErsqsADjBFIGxuU"
    "7ssf/16WsIkRil3bC6wH/FgPqvsTYPJxgd/sNPUGaIShHCMJ77VMmmaCdVmScYQ42TnNspLjWk+f"
    "g6F17cffwLqvPNIiXl0+PaNq9BwP3KoiFaUYVq/NSt1p481rtU9Or2/bofR2tZxVYUWOasjhnc7b"
    "NuqbD3bYE3AKf+HJx38vy3l6eu//Arh/8l0="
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
        ctypes = self.ctypes
        _MOUSEINPUT, KEYBDINPUT, INPUT = self._classi_input()
        for carattere in testo:
            self._controlla_stop()
            if carattere == "\n":
                self._input_tasto(0x0D); self._input_tasto(0x0D, True); continue
            for rilascia in (False, True):
                ingresso = INPUT(); ingresso.type = 1
                ingresso.u.ki = KEYBDINPUT(0, ord(carattere), 0x0004 | (0x0002 if rilascia else 0), 0, 0)
                if not self.user32.SendInput(1, ctypes.byref(ingresso), ctypes.sizeof(ingresso)):
                    raise RuntimeError("Scrittura non riuscita (finestra amministratore/UAC?).")
            time.sleep(0.012)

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
        # Controllo completo 0.8.0: spento finche Marco non attiva una
        # sessione temporanea localmente (o a voce). STOP la revoca subito.
        self.sessione_controllo: Optional[dict] = None
        self._stop_controllo = threading.Event()
        self._controllo_in_corso = False
        self._ultimo_piano_controllo: dict = {"stato": "nessuno"}
        self._esecutore_controllo = None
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
                "in_corso": self._controllo_in_corso,
                "ultimo_piano": dict(self._ultimo_piano_controllo)}

    def avvia_sessione_controllo(self, livello: int = 3, minuti: int = 15,
                                 screenshot_verifica: bool = True) -> dict:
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
                                       "screenshot_verifica": bool(screenshot_verifica)}
            self.controllo.aggiungi_registro(
                f"Sessione controllo attivata da Marco: livello {livello}, {minuti} minuti, "
                f"screenshot verifica {'sì' if screenshot_verifica else 'no'}. STOP revoca subito.")
            self._salva_registro()
        return self.istantanea()

    def chiudi_sessione_controllo(self) -> dict:
        with self.blocco:
            self.sessione_controllo = None
            self._stop_controllo.set()
            self.controllo.aggiungi_registro("Sessione controllo chiusa da Marco: permessi revocati.")
            self._salva_registro()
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
                esito = esecutore.esegui(azione)
                esiti.append({"azione": numero, "tipo": azione["tipo"], **esito})
                time.sleep(0.25)
            if screenshot_verifica and not any(a["tipo"] == "screenshot_verifica" for a in azioni):
                esiti.append({"azione": len(azioni) + 1, "tipo": "screenshot_verifica",
                              **esecutore.esegui({"tipo": "screenshot_verifica"})})
            with self.blocco:
                self._ultimo_piano_controllo = {"stato": "completato", "azioni": len(azioni)}
                self.controllo.aggiungi_registro(f"Piano controllo completato: {len(azioni)} azioni.")
                self._salva_registro()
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
        elif tipo == "controllo_pc":
            try:
                azioni, livello, motivi = valida_piano_controllo(
                    dati.get("azioni"), [p["id"] for p in self.programmi_consentiti()],
                    self.collegamento.get("cartella_autorizzata"))
            except ValueError as errore:
                compito = Compito("Sara chiede: controllo PC non valido", str(errore),
                                  lambda: "Piano rifiutato dalla validazione.",
                                  origine="Sara", id_remoto=task_id, scade_il=scade)
                with self.blocco:
                    self._invia_risultato_remoto(compito, "errore", None, str(errore))
                return
            sessione = self.stato_sessione_controllo()
            titolo_piano = str(dati.get("titolo", "controllo PC"))[:120]
            compito = Compito(f"Sara chiede: {titolo_piano}",
                              descrivi_piano_controllo(azioni)
                              + (f"\n\n⚠️ Conferma separata richiesta: {', '.join(motivi)}." if motivi else "")
                              + f"\n\nLivello richiesto: {livello}.",
                              lambda: "Piano controllo avviato.",
                              origine="Sara", id_remoto=task_id, scade_il=scade)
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
                    try:
                        self._avvia_piano_controllo(azioni, compito, sessione.get("screenshot_verifica", False))
                    except RuntimeError as errore:
                        self._invia_risultato_remoto(compito, "errore", None, str(errore))
                    return
                if self.controllo.compito_in_attesa is not None:
                    self._invia_risultato_remoto(compito, "fermato", None, "S.R.E. occupata.")
                    return
                # Fuori sessione, livello insufficiente o azioni sensibili:
                # approvazione separata di Marco per questo piano esatto.
                def azione_approvata(azioni=azioni, compito=compito):
                    self._avvia_piano_controllo(azioni, compito, True)
                    return "Piano controllo approvato e avviato. STOP resta attivo."
                compito.azione = azione_approvata
                self.controllo.proponi(compito)
                self._salva_registro()
            return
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
                "controllo": self.stato_sessione_controllo(),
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
        if stato_helper in ("in-attesa", "installazione") or eta < 180:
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
        return self.istantanea()

    def stop(self) -> dict:
        self._stop_controllo.set()
        self.sessione_controllo = None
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
                elif percorso.path == "/api/avvia-sessione-controllo":
                    risultato = app.avvia_sessione_controllo(
                        int(dati.get("livello", 3)), int(dati.get("minuti", 15)),
                        bool(dati.get("screenshot_verifica", True)))
                elif percorso.path == "/api/chiudi-sessione-controllo":
                    risultato = app.chiudi_sessione_controllo()
                elif percorso.path == "/api/annulla-operazione-file":
                    risultato = app.annulla_ultima_operazione_file()
                elif percorso.path == "/api/imposta-tasto-globale":
                    risultato = app.imposta_tasto_globale(str(dati.get("combinazione", "")))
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
  if (-not (Test-Path -LiteralPath $internal)) { return $true }
  foreach ($f in (Get-ChildItem -LiteralPath $internal -Recurse -File -Include *.dll,*.exe,*.pyd -ErrorAction SilentlyContinue)) {
    try { $fs = [IO.File]::Open($f.FullName, 'Open', 'Read', 'None'); $fs.Close() }
    catch { return $false }
  }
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
      try { if ($p.Path -ieq $ExeAttuale) { $vivo = $true } } catch { $vivo = $true }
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
  if ($processo.ExitCode -ne 0) { Scrivi-Stato 'fallita' $processo.ExitCode; Ripristina-Pendente; exit $processo.ExitCode }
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
        bandiere = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "DETACHED_PROCESS", 0))
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-File", str(helper),
             "-Setup", str(applicato),
             "-ExeAttuale", str(Path(sys.executable).resolve()),
             "-Log", str(log), "-HelperLog", str(helper_log),
             "-Stato", str(setup.with_name("stato-helper.json"))],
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
