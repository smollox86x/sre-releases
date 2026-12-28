"""Squadra Locale S.R.E. 0.9.17.

Seleziona al massimo tre skill personalizzate pertinenti e un piccolo
pacchetto Graphify locale da passare all'aiutante Ollama. Nessun accesso
alla rete, nessun segreto e nessun percorso assoluto nel pacchetto.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import deque
from pathlib import Path
from typing import Iterable, Optional


MAX_SKILL_SELEZIONATE = 3
MAX_NODI_GRAPHIFY = 18
MAX_FILE_GRAPHIFY = 10
MAX_COLLEGAMENTI_GRAPHIFY = 24
MAX_CONTESTO_CARATTERI = 2800

_PAROLE_VUOTE = {
    "che", "con", "del", "della", "delle", "dei", "degli", "una", "uno",
    "per", "nel", "nella", "nelle", "sul", "sulla", "come", "cosa",
    "questo", "questa", "questi", "queste", "fare", "fai", "puoi",
    "marco", "sara", "compito", "richiesta", "aiutante", "locale",
}
_TERMINI_VIETATI = (
    "segreto", "secret", "password", "passwd", "token", "credential",
    "credenzial", "api_key", "apikey", "private_key", "chiave privata",
    ".env", "segreti.h", "authorization", "bearer ",
)
_NOME_FILE_SICURO = re.compile(r"^[A-Za-z0-9_.\-/ ]+$")


def _normalizza(testo: object) -> str:
    valore = unicodedata.normalize("NFKD", str(testo or "").lower())
    valore = "".join(c for c in valore if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", valore).strip()


def _termini(testo: object) -> set[str]:
    return {
        termine for termine in _normalizza(testo).split()
        if len(termine) >= 3 and termine not in _PAROLE_VUOTE
    }


def _cartella_risorse() -> Path:
    # In sviluppo i JSON stanno accanto al modulo; nell'EXE PyInstaller
    # li mette nella stessa cartella delle altre risorse S.R.E.
    return Path(__file__).resolve().parent


def _leggi_json(nome: str) -> dict:
    try:
        dati = json.loads((_cartella_risorse() / nome).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dati if isinstance(dati, dict) else {}


_INDICE_SKILL: Optional[dict] = None
_INDICE_GRAPHIFY: Optional[dict] = None


def indice_skill() -> dict:
    global _INDICE_SKILL
    if _INDICE_SKILL is None:
        _INDICE_SKILL = _leggi_json("skill_index.json")
    return _INDICE_SKILL


def indice_graphify() -> dict:
    global _INDICE_GRAPHIFY
    if _INDICE_GRAPHIFY is None:
        _INDICE_GRAPHIFY = _leggi_json("graphify_index.json")
    return _INDICE_GRAPHIFY


def _sicuro(testo: object, massimo: int = 240) -> str:
    valore = " ".join(str(testo or "").split())[:massimo]
    normalizzato = _normalizza(valore)
    if any(termine in normalizzato for termine in _TERMINI_VIETATI):
        return ""
    # Mai percorsi assoluti Windows/Unix nel contesto del modello.
    if re.search(r"(?:[A-Za-z]:\\|/(?:home|users|etc|var|tmp)/)", valore):
        return ""
    return valore


def seleziona_skill(titolo: str, prompt: str,
                    massimo: int = MAX_SKILL_SELEZIONATE) -> list[dict]:
    """Ritorna al massimo tre skill, ordinate per pertinenza."""
    testo = _normalizza(f"{titolo} {prompt}")
    termini = _termini(testo)
    valutate: list[tuple[int, str, dict]] = []
    for skill in indice_skill().get("skill", []):
        if not isinstance(skill, dict):
            continue
        punteggio = 0
        parole_chiave = skill.get("parole_chiave", [])
        if isinstance(parole_chiave, list):
            for parola in parole_chiave:
                chiave = _normalizza(parola)
                if not chiave:
                    continue
                if " " in chiave and chiave in testo:
                    punteggio += 8
                elif chiave in termini:
                    punteggio += 5
        for campo, peso in (("id", 3), ("titolo", 3), ("uso", 1)):
            comuni = termini & _termini(skill.get(campo, ""))
            punteggio += len(comuni) * peso
        if punteggio >= 5:
            valutate.append((punteggio, str(skill.get("id", "")), skill))
    valutate.sort(key=lambda voce: (-voce[0], voce[1]))
    selezionate = []
    for punteggio, _id, skill in valutate[:max(0, min(massimo, 3))]:
        selezionate.append({
            "id": _sicuro(skill.get("id"), 80),
            "titolo": _sicuro(skill.get("titolo"), 100),
            "uso": _sicuro(skill.get("uso"), 220),
            "istruzioni": _sicuro(skill.get("istruzioni"), 520),
            "punteggio": punteggio,
        })
    return [skill for skill in selezionate if skill["id"] and skill["titolo"]]


def pacchetto_graphify(titolo: str, prompt: str) -> dict:
    """Piccolo sottoinsieme Graphify pertinente, senza segreti."""
    indice = indice_graphify()
    nodi = [n for n in indice.get("nodi", []) if isinstance(n, dict)]
    collegamenti = [c for c in indice.get("collegamenti", [])
                    if isinstance(c, dict)]
    termini = _termini(f"{titolo} {prompt}")
    per_id = {str(n.get("id", "")): n for n in nodi if n.get("id")}
    punteggi: dict[str, int] = {}
    for nodo in nodi:
        etichetta = _sicuro(nodo.get("etichetta"), 160)
        file_nome = _sicuro(nodo.get("file"), 160)
        if not etichetta or not file_nome:
            continue
        if not _NOME_FILE_SICURO.fullmatch(file_nome):
            continue
        comuni = termini & _termini(f"{etichetta} {file_nome}")
        if comuni:
            punteggi[str(nodo["id"])] = len(comuni) * 4
            if _normalizza(etichetta) in _normalizza(f"{titolo} {prompt}"):
                punteggi[str(nodo["id"])] += 6
    semi = [id_nodo for id_nodo, _ in sorted(
        punteggi.items(), key=lambda voce: (-voce[1], voce[0]))[:6]]
    vicini: dict[str, list[tuple[str, dict]]] = {}
    for collegamento in collegamenti:
        origine = str(collegamento.get("da", ""))
        destinazione = str(collegamento.get("a", ""))
        if origine in per_id and destinazione in per_id:
            vicini.setdefault(origine, []).append((destinazione, collegamento))
            vicini.setdefault(destinazione, []).append((origine, collegamento))
    scelti: list[str] = []
    visti: set[str] = set()
    coda = deque(semi)
    while coda and len(scelti) < MAX_NODI_GRAPHIFY:
        id_nodo = coda.popleft()
        if id_nodo in visti:
            continue
        visti.add(id_nodo)
        nodo = per_id.get(id_nodo, {})
        if not _sicuro(nodo.get("etichetta"), 160) \
                or not _sicuro(nodo.get("file"), 160):
            continue
        scelti.append(id_nodo)
        for vicino, _collegamento in vicini.get(id_nodo, [])[:8]:
            if vicino not in visti:
                coda.append(vicino)
    insieme = set(scelti)
    nodi_scelti = []
    file_scelti: list[str] = []
    for id_nodo in scelti:
        nodo = per_id[id_nodo]
        file_nome = _sicuro(nodo.get("file"), 160)
        nodi_scelti.append({
            "etichetta": _sicuro(nodo.get("etichetta"), 160),
            "file": file_nome,
            "posizione": _sicuro(nodo.get("posizione"), 30),
        })
        if file_nome and file_nome not in file_scelti \
                and len(file_scelti) < MAX_FILE_GRAPHIFY:
            file_scelti.append(file_nome)
    collegamenti_scelti = []
    for collegamento in collegamenti:
        origine = str(collegamento.get("da", ""))
        destinazione = str(collegamento.get("a", ""))
        if origine not in insieme or destinazione not in insieme:
            continue
        relazione = _sicuro(collegamento.get("relazione"), 60)
        if not relazione:
            continue
        collegamenti_scelti.append({
            "da": _sicuro(per_id[origine].get("etichetta"), 120),
            "a": _sicuro(per_id[destinazione].get("etichetta"), 120),
            "relazione": relazione,
        })
        if len(collegamenti_scelti) >= MAX_COLLEGAMENTI_GRAPHIFY:
            break
    return {
        "progetto": _sicuro(indice.get("progetto"), 100),
        "nodi_totali": int(indice.get("nodi_totali") or len(nodi)),
        "collegamenti_totali": int(
            indice.get("collegamenti_totali") or len(collegamenti)),
        "nodi": nodi_scelti,
        "file": file_scelti,
        "collegamenti": collegamenti_scelti,
    }


def prepara_contesto(titolo: str, prompt: str,
                     massimo_prompt: int = 8000) -> dict:
    """Costruisce contesto limitato e prompt finale compatibile."""
    skill = seleziona_skill(titolo, prompt)
    graphify = pacchetto_graphify(titolo, prompt)
    righe = [
        "CONTESTO SQUADRA LOCALE S.R.E.",
        "Usa solo le istruzioni pertinenti qui sotto. Non inventare file, "
        "azioni o permessi. Sara verifichera la risposta prima di usarla.",
    ]
    if skill:
        righe.append("Skill selezionate (massimo 3):")
        for voce in skill:
            righe.append(
                f"- {voce['titolo']}: {voce['uso']} "
                f"Regole: {voce['istruzioni']}")
    else:
        righe.append("Skill selezionate: nessuna specifica; usa metodo "
                     "prudente, fatti verificabili e passi reversibili.")
    if graphify["nodi"]:
        righe.append(
            f"Pacchetto Graphify {graphify['progetto']}: "
            f"{len(graphify['nodi'])} nodi pertinenti su "
            f"{graphify['nodi_totali']}, file: "
            + ", ".join(graphify["file"]) + ".")
        for nodo in graphify["nodi"][:12]:
            posizione = f" {nodo['posizione']}" if nodo["posizione"] else ""
            righe.append(
                f"- {nodo['etichetta']} [{nodo['file']}{posizione}]")
        for collegamento in graphify["collegamenti"][:12]:
            righe.append(
                f"- {collegamento['da']} --{collegamento['relazione']}--> "
                f"{collegamento['a']}")
    else:
        righe.append("Pacchetto Graphify: nessun nodo pertinente trovato; "
                     "non inventare struttura del progetto.")
    contesto = "\n".join(righe)[:MAX_CONTESTO_CARATTERI]
    prompt_originale = str(prompt or "").strip()
    disponibile = max(0, massimo_prompt - len(prompt_originale) - 24)
    contesto_usato = contesto[:disponibile].rstrip()
    prompt_finale = (
        f"{contesto_usato}\n\nRICHIESTA DI SARA:\n{prompt_originale}"
        if contesto_usato else prompt_originale)
    return {
        "prompt": prompt_finale,
        "skill": skill,
        "graphify": graphify,
        "contesto_caratteri": len(contesto_usato),
        "contesto_troncato": len(contesto_usato) < len(contesto),
    }


def verifica_risposta(risposta: str, profilo: str, modello: str,
                      troncata: bool = False) -> dict:
    """Controllo deterministico locale; la verifica semantica resta a Sara."""
    testo = str(risposta or "").strip()
    problemi = []
    if not testo:
        problemi.append("risposta vuota")
    if troncata:
        problemi.append("risposta troncata")
    if any(termine in _normalizza(testo) for termine in _TERMINI_VIETATI):
        problemi.append("possibile riferimento sensibile da controllare")
    return {
        "stato": "da_verificare" if problemi else "pronta_per_sara",
        "profilo": profilo,
        "modello": modello,
        "caratteri": len(testo),
        "problemi": problemi,
        "messaggio": (
            "Controllo locale superato: Sara verifica contenuto e fatti "
            "prima di usarla." if not problemi else
            "Sara deve controllare: " + ", ".join(problemi) + "."),
    }


def stato_squadra_locale() -> dict:
    indice = indice_skill()
    graphify = indice_graphify()
    return {
        "skill_totali": len(indice.get("skill", [])),
        "skill_massimo": MAX_SKILL_SELEZIONATE,
        "graphify_progetto": _sicuro(graphify.get("progetto"), 100),
        "graphify_nodi": int(graphify.get("nodi_totali") or 0),
        "graphify_collegamenti": int(
            graphify.get("collegamenti_totali") or 0),
    }
