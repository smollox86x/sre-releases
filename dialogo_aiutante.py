"""Finestra dialogo Aiutante locale di S.R.E. (0.9.15).

Processo separato, sola lettura, aspetto tipo CMD approvato da Marco.
Legge lo stato solo via HTTP loopback con token esistente; prompt e
risposta restano in memoria e vengono inseriti come testo, mai HTML
o comandi eseguibili. Nessun file/log persistente.
"""

from __future__ import annotations


TITOLO_FINESTRA_DIALOGO = "Aiutante locale — dialogo Sara"


def esegui_dialogo_aiutante(indirizzo_stato: str) -> int:
    """Mostra il dialogo Sara/aiutante finché Marco chiude la finestra."""
    import json
    import queue
    import threading
    import time
    import urllib.request
    from urllib.parse import urlparse

    parti = urlparse(indirizzo_stato)
    base = f"{parti.scheme}://{parti.netloc}"
    query = ("?" + parti.query) if parti.query else ""

    def chiama(percorso: str, dati=None):
        corpo = None if dati is None else json.dumps(dati).encode("utf-8")
        richiesta = urllib.request.Request(
            base + percorso + query, data=corpo,
            headers={"Content-Type": "application/json"} if corpo else {})
        with urllib.request.urlopen(richiesta, timeout=2) as risposta:
            return json.loads(risposta.read() or b"{}")

    import tkinter as tk

    radice = tk.Tk()
    radice.title(TITOLO_FINESTRA_DIALOGO)
    radice.geometry("980x640")
    radice.minsize(640, 420)
    radice.resizable(True, True)
    radice.configure(bg="#0c0c0c")

    contenitore = tk.Frame(radice, bg="#0c0c0c")
    contenitore.pack(fill="both", expand=True)
    barra = tk.Scrollbar(contenitore)
    barra.pack(side="right", fill="y")
    testo = tk.Text(
        contenitore, wrap="word", bg="#0c0c0c", fg="#f2f2f2",
        insertbackground="#f2f2f2", selectbackground="#264f78",
        font=("Consolas", 11), padx=18, pady=16, bd=0,
        highlightthickness=0, yscrollcommand=barra.set)
    testo.pack(side="left", fill="both", expand=True)
    barra.config(command=testo.yview)
    testo.tag_configure("titolo", foreground="#ffd98a",
                        font=("Consolas", 12, "bold"))
    testo.tag_configure("info", foreground="#9cdcfe")
    testo.tag_configure("sara", foreground="#57e6ff",
                        font=("Consolas", 11, "bold"))
    testo.tag_configure("pensiero", foreground="#ffb84d")
    testo.tag_configure("aiutante", foreground="#8fe3a0",
                        font=("Consolas", 11, "bold"))
    testo.tag_configure("risposta", foreground="#eaffef")
    testo.tag_configure("errore", foreground="#ff8a80",
                        font=("Consolas", 11, "bold"))
    testo.tag_configure("fine", foreground="#8fe3a0")
    testo.tag_configure("tenue", foreground="#bbbbbb")
    testo.tag_configure("prompt", foreground="#8fe3a0")
    testo.config(state="disabled")

    coda: "queue.Queue[dict]" = queue.Queue(maxsize=1)
    vivo = {"ok": True}
    locale = {"seq": 0, "firma": None}

    def chiudi():
        if not vivo["ok"]:
            return
        vivo["ok"] = False
        seq = locale["seq"]
        if seq:
            try:
                chiama("/api/dialogo-aiutante-chiusa", {"seq": seq})
            except Exception:
                pass
        try:
            radice.destroy()
        except Exception:
            pass

    radice.protocol("WM_DELETE_WINDOW", chiudi)

    def poll():
        fallimenti = 0
        while vivo["ok"]:
            try:
                stato = chiama("/api/dialogo-aiutante")
                fallimenti = 0
                try:
                    coda.put_nowait(stato)
                except queue.Full:
                    try:
                        coda.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        coda.put_nowait(stato)
                    except queue.Full:
                        pass
            except Exception:
                fallimenti += 1
                if fallimenti >= 25:
                    vivo["ok"] = False
                    try:
                        radice.after(0, radice.destroy)
                    except Exception:
                        pass
                    return
            time.sleep(0.45)

    threading.Thread(target=poll, daemon=True,
                     name="dialogo-aiutante-poll").start()

    def scrivi(contenuto: str, tag: str = "") -> None:
        testo.insert("end", contenuto, tag)

    def renderizza(stato: dict) -> None:
        seq = int(stato.get("seq") or 0)
        nuovo_compito = seq != locale["seq"]
        locale["seq"] = seq
        fase = str(stato.get("stato") or "nessuno")
        prompt = str(stato.get("prompt") or "")
        risposta = str(stato.get("risposta") or "")
        messaggio = str(stato.get("messaggio") or "")
        firma = (seq, fase, prompt, risposta, messaggio)
        if firma == locale["firma"]:
            return
        locale["firma"] = firma
        testo.config(state="normal")
        testo.delete("1.0", "end")
        scrivi("S.R.E. — Aiutante locale sul Vapex\n", "titolo")
        scrivi("Modello: aiutante-sara · Ollama locale · "
               "nessun accesso a Internet\n", "info")
        scrivi("------------------------------------------------------------\n\n",
               "tenue")
        if fase == "nessuno" or not prompt:
            scrivi("In attesa di un compito da Sara.\n", "tenue")
        else:
            scrivi("Sara assegna il compito:\n", "sara")
            scrivi(prompt + "\n\n")
            if fase == "pensando":
                scrivi("Aiutante sta pensando…\n", "pensiero")
            elif fase == "completato":
                scrivi("Aiutante risponde:\n", "aiutante")
                scrivi(risposta + "\n\n", "risposta")
                scrivi("Compito completato. Risultato inviato a Sara.\n",
                       "fine")
                scrivi("Puoi chiudere questa finestra quando vuoi.\n",
                       "tenue")
            elif fase == "fermato":
                scrivi("Compito fermato.\n", "errore")
                if messaggio:
                    scrivi(messaggio + "\n", "risposta")
                scrivi("Puoi chiudere questa finestra quando vuoi.\n",
                       "tenue")
            else:
                scrivi("Aiutante non ha completato il compito.\n", "errore")
                if messaggio:
                    scrivi(messaggio + "\n", "risposta")
                scrivi("Puoi chiudere questa finestra quando vuoi.\n",
                       "tenue")
        scrivi("\nC:\\S.R.E.> ", "prompt")
        testo.config(state="disabled")
        testo.see("end")
        if nuovo_compito and seq:
            try:
                radice.deiconify()
                radice.lift()
                radice.attributes("-topmost", True)
                radice.after(900, lambda: radice.attributes(
                    "-topmost", False))
                radice.focus_force()
            except Exception:
                pass

    def applica():
        if not vivo["ok"]:
            return
        try:
            while True:
                renderizza(coda.get_nowait())
        except queue.Empty:
            pass
        radice.after(120, applica)

    renderizza({"seq": 0, "stato": "nessuno"})
    radice.after(120, applica)
    radice.mainloop()
    vivo["ok"] = False
    return 0
