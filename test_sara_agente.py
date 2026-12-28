"""Test locali sicurezza, server loopback e collegamento Sara e aggiornamenti v0.6."""

import http.client
import json
import queue
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
import unittest
import unittest.mock
import urllib.error
from pathlib import Path

import hashlib
import io
import zipfile

import sara_agente
from sara_agente import (
    ApplicazioneSRE,
    controlla_manifest,
    installa_pacchetto_aggiornamento,
    valida_programma,
    Compito,
    ControlloSicurezza,
    crea_server,
    elenca_cartella,
    formatta_byte,
    scrivi_registro,
    stato_sistema, _livello_rms)


class TestSaraAgente(unittest.TestCase):
    def test_formatta_byte(self):
        self.assertEqual(formatta_byte(None), "—")
        self.assertEqual(formatta_byte(512), "512 B")
        self.assertEqual(formatta_byte(1536), "1,5 KB")

    def test_elenco_cartella_sola_lettura(self):
        with tempfile.TemporaryDirectory() as temporanea:
            cartella = Path(temporanea)
            (cartella / "documento.txt").write_text("prova", encoding="utf-8")
            (cartella / "sottocartella").mkdir()
            elementi = elenca_cartella(cartella)
            self.assertEqual([e.nome for e in elementi], ["sottocartella", "documento.txt"])
            self.assertEqual(elementi[1].dimensione, 5)
            self.assertTrue((cartella / "documento.txt").exists())

    def test_approvazione_esegue_solo_dopo_consenso(self):
        eseguiti = []
        controllo = ControlloSicurezza()
        controllo.proponi(Compito("Prova", "Descrizione", lambda: eseguiti.append(True) or "fatto"))
        self.assertEqual(eseguiti, [])
        self.assertEqual(controllo.approva(), "fatto")
        self.assertEqual(eseguiti, [True])

    def test_stop_blocca_e_annulla(self):
        controllo = ControlloSicurezza()
        controllo.proponi(Compito("Prova", "Descrizione", lambda: "fatto"))
        controllo.stop()
        self.assertTrue(controllo.fermato)
        self.assertIsNone(controllo.compito_in_attesa)
        with self.assertRaises(RuntimeError):
            controllo.proponi(Compito("Altra", "Descrizione", lambda: "fatto"))
        controllo.riattiva()
        controllo.proponi(Compito("Altra", "Descrizione", lambda: "fatto"))
        self.assertEqual(controllo.rifiuta(), "Altra")

    def test_stato_sistema_e_registro(self):
        stato = stato_sistema()
        self.assertIn("Sistema", stato)
        self.assertIn("Disco libero", stato)
        with tempfile.TemporaryDirectory() as temporanea:
            percorso = Path(temporanea) / "registro.log"
            scrivi_registro(["riga di prova"], percorso)
            self.assertEqual(percorso.read_text(encoding="utf-8"), "riga di prova\n")

    def test_server_solo_loopback_con_token_e_stop(self):
        app = ApplicazioneSRE()
        server = crea_server(app, "token-di-prova", queue.Queue())
        self.assertEqual(server.server_address[0], "127.0.0.1")
        filo = threading.Thread(target=server.serve_forever, daemon=True)
        filo.start()
        porta = server.server_address[1]
        try:
            def chiama(metodo, percorso, token=None):
                connessione = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
                intestazioni = {"Content-Type": "application/json"}
                if token:
                    intestazioni["X-SRE-Token"] = token
                connessione.request(metodo, percorso, body="{}" if metodo == "POST" else None,
                                    headers=intestazioni)
                risposta = connessione.getresponse()
                corpo = risposta.read()
                connessione.close()
                return risposta.status, corpo

            codice, _ = chiama("GET", "/api/stato")
            self.assertEqual(codice, 403)
            codice, corpo = chiama("GET", "/", "token-di-prova")
            self.assertEqual(codice, 200)
            pagina = corpo.decode("utf-8")
            for atteso in ("Una luce che collega", "S.R.E. Windows 98",
                           "CMD Controllo", "CMD Sara ↔ IA locali",
                           "btnApprovaY", "btnRifiutaN", "Y · Approva",
                           "N · Nega", "Nessuna risposta = nessuna azione",
                           "CPU VAPEX", "Push-to-talk", "speechSynthesis",
                           "Voce offline Vosk italiano", "barra-start",
                           "Programmi consentiti", "seconda approvazione",
                           "Aggiornamenti S.R.E.",
                           "Nessun aggiornamento silenzioso",
                           "non è la voce Sara di Muse", "Ctrl+Alt+S",
                           "Ponte Tailscale", "Ollama locale", "Livello 3"):
                self.assertIn(atteso, pagina)
            self.assertEqual(pagina.count('id="btnStop"'), 1)
            self.assertNotIn("scenaFilm", pagina)
            self.assertNotIn("SpeechRecognition", pagina)
            for comando in ("controlla il PC", "scegli cartella", "approva",
                            "rifiuta", "stop", "riattiva"):
                self.assertIn(comando, pagina)
            codice, _ = chiama("GET", "/sfondo-sre.jpg")
            self.assertEqual(codice, 403)
            codice, corpo = chiama("GET", "/sfondo-sre.jpg", "token-di-prova")
            self.assertEqual(codice, 410)
            self.assertIn("rimossa", corpo.decode("utf-8"))
            codice, corpo = chiama("POST", "/api/proponi-stato", "token-di-prova")
            self.assertEqual(codice, 200)
            self.assertEqual(json.loads(corpo)["compito"]["titolo"], "Controllo stato PC")
            codice, corpo = chiama("POST", "/api/stop", "token-di-prova")
            self.assertEqual(codice, 200)
            dati = json.loads(corpo)
            self.assertTrue(dati["fermato"])
            self.assertIsNone(dati["compito"])
        finally:
            server.shutdown()
            server.server_close()


    def test_collegamento_sara_compito_solo_dopo_approvazione(self):
        chiamate = []
        scade = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        def trasporto(percorso, metodo="GET", dati=None, device_id="", segreto=""):
            chiamate.append((percorso, metodo, dati))
            if percorso == "/sre/pair/register":
                return {"ok": True}
            if percorso == "/sre/pair/status":
                return {"accoppiato": True}
            if percorso == "/sre/device/poll":
                return {"compito": {"id": "compito123", "tipo": "stato_pc", "scade_il": scade}}
            if percorso == "/sre/device/result":
                return {"ok": True}
            return {}
        with tempfile.TemporaryDirectory() as temporanea:
            app = ApplicazioneSRE(Path(temporanea) / "collegamento.json", trasporto)
            dati = app.genera_codice_accoppiamento()
            self.assertEqual(len(dati["collegamento"]["codice"]), 8)
            app.controlla_cloud_una_volta()
            self.assertTrue(app.collegamento["accoppiato"])
            app.controlla_cloud_una_volta()
            self.assertEqual(app.istantanea()["compito"]["origine"], "Sara")
            self.assertFalse(any(c[0] == "/sre/device/result" for c in chiamate))
            app.approva()
            risultati = [c for c in chiamate if c[0] == "/sre/device/result"]
            self.assertEqual(risultati[-1][2]["stato"], "completato")
            self.assertIn("Sistema", risultati[-1][2]["risultato"])


    def test_programma_consentito_solo_exe_o_lnk(self):
        with tempfile.TemporaryDirectory() as temporanea:
            exe = Path(temporanea) / "Arduino.exe"; exe.write_bytes(b"MZ")
            programma = valida_programma(str(exe))
            self.assertEqual(programma["nome"], "Arduino")
            txt = Path(temporanea) / "nota.txt"; txt.write_text("x")
            with self.assertRaises(ValueError): valida_programma(str(txt))

    def test_aggiornamento_hash_backup_e_rollback_dati(self):
        pacchetto_io = io.BytesIO()
        with zipfile.ZipFile(pacchetto_io, "w") as archivio:
            archivio.writestr("sara_agente.py", "# v0.7")
            archivio.writestr("interfaccia.html", "<html></html>")
            archivio.writestr("squadra_locale.py", "# squadra")
            archivio.writestr("skill_index.json", "{}")
            archivio.writestr("graphify_index.json", "{}")
        pacchetto = pacchetto_io.getvalue()
        manifest = {"versione": "9.9.9", "sha256": hashlib.sha256(pacchetto).hexdigest(), "note": "prova"}
        self.assertTrue(controlla_manifest(manifest)["disponibile"])
        with self.assertRaises(ValueError):
            controlla_manifest({**manifest, "pacchetto_url": "https://example.com/pacchetto.zip"})
        ok = controlla_manifest({**manifest, "pacchetto_url": "https://github.com/smollox86x/sre-releases/releases/download/v9.9.9/SRE.zip"})
        self.assertTrue(ok["pacchetto_url"].startswith("https://github.com/smollox86x/sre-releases/"))
        with tempfile.TemporaryDirectory() as temporanea:
            base = Path(temporanea); (base / "versions" / "0.6").mkdir(parents=True)
            (base / "current.txt").write_text("0.6")
            destinazione = installa_pacchetto_aggiornamento(pacchetto, manifest, base)
            self.assertTrue((destinazione / "sara_agente.py").exists())
            self.assertEqual((base / "current.txt").read_text(), "9.9.9")
            self.assertEqual((base / "previous.txt").read_text(), "0.6")
            self.assertEqual((base / "pending.txt").read_text(), "9.9.9")
            with self.assertRaises(ValueError):
                installa_pacchetto_aggiornamento(pacchetto + b"x", manifest, base)

    def test_finestra_propria_e_aggiornamento_exe(self):
        import sara_agente
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        self.assertIn("def apri_finestra_propria", codice)
        self.assertIn("SRE-nuova.exe", codice)
        self.assertIn("SRE-precedente.exe", codice)
        self.assertTrue(sara_agente.cartella_risorse().name)
        self.assertFalse(sara_agente.in_exe())
        # 0.7.4: cartella temporanea PyInstaller senza asset -> riserva.
        originale = sara_agente.cartella_risorse
        with tempfile.TemporaryDirectory() as vuota:
            sara_agente.cartella_risorse = lambda: Path(vuota)
            try:
                pagina = sara_agente._leggi_risorsa("interfaccia.html")
                self.assertIn(b"Sara Radiance Entity", pagina)
                self.assertEqual(sara_agente._leggi_risorsa("sfondo-sre.jpg"), b"")
            finally:
                sara_agente.cartella_risorse = originale

    def test_075_onedir_voce_isolata_e_updater_setup(self):
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        spec = Path(__file__).with_name("SRE.spec").read_text(encoding="utf-8")
        iss = Path(__file__).with_name("SRE-Setup.iss").read_text(encoding="utf-8")
        # Nel repo il workflow reale si chiama main.yml (incollato da Marco).
        workflow = (Path(__file__).parent / ".github" / "workflows" / "main.yml").read_text(encoding="utf-8")
        # Onedir: niente estrazione _MEI, niente errore rimozione temporanea.
        self.assertIn("exclude_binaries=True", spec)
        self.assertIn("COLLECT(", spec)
        self.assertNotIn("runtime_tmpdir", spec)
        self.assertIn("recursesubdirs", iss)
        self.assertIn("CloseApplications=yes", iss)
        self.assertIn('dist\\SRE\\*', iss)
        # Updater 0.7.5: pacchetto installer verificato, lancio silenzioso una volta.
        self.assertIn("/sre-setup.exe", codice)
        self.assertIn("SRE-Setup-nuovo.exe", codice)
        self.assertIn("SRE-Setup-applicato.exe", codice)
        self.assertIn("/VERYSILENT", codice)
        self.assertIn("pacchetto_url = \"https://github.com/", workflow)
        self.assertIn("/SRE-Setup.exe\"", workflow)
        self.assertIn("--prova-avvio", workflow)
        self.assertIn("fail_on_unmatched_files: true", workflow)
        # Voce: STA, gruppo processi nuovo, ambiente pulito, log italiano.
        self.assertIn('"-STA"', codice)
        self.assertIn("CREATE_NEW_PROCESS_GROUP", codice)
        self.assertIn("_ambiente_senza_pyinstaller", codice)
        self.assertIn("InstalledRecognizers", codice)
        self.assertIn("S.R.E. resta aperta", codice)
        self.assertIn("def ascolta_voce(self)", codice)
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        self.assertIn('id="btnParla"', html)
        self.assertIn("S.R.E. resta aperta: riprova", html)

    def test_076_setup_aspetta_uscita_vecchia_sre(self):
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        iss = Path(__file__).with_name("SRE-Setup.iss").read_text(encoding="utf-8")
        # Deadlock 0.7.5: setup lanciato dal processo da sovrascrivere.
        self.assertIn("aspetta-e-installa.ps1", codice)
        self.assertIn("Get-Process -Name SRE", codice)
        self.assertIn("installazione.log", codice)
        self.assertIn("pulisci_vecchia_installazione", codice)
        # Installer: niente filtro stretto, rinomina da parte, stop pulito.
        self.assertNotIn("CloseApplicationsFilter=SRE.exe", iss)
        self.assertIn("PrepareToInstall", iss)
        self.assertIn("SRE-vecchia-in-uso-", iss)
        self.assertIn("_internal-vecchio", iss)
        # Transizione 0.7.5->0.7.6: updater vecchio lancia setup mentre
        # S.R.E. e in chiusura; rinomina immediata _internal falliva e
        # /SUPPRESSMSGBOXES annullava in silenzio. Serve attesa+riprova.
        self.assertIn("RinominaConAttesa", iss)
        self.assertIn("Sleep(500)", iss)
        # Voce 0.7.6: niente chiusura veloce dell'ascolto.
        self.assertIn("BabbleTimeout = [TimeSpan]::Zero", codice)
        self.assertIn("InitialSilenceTimeout = [TimeSpan]::FromSeconds(10)", codice)
        self.assertIn("[Console]::Beep(880, 180)", codice)
        self.assertIn("$tentativi -lt 4", codice)
        self.assertIn("Recognition.Choices", codice)
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        self.assertIn("parla dopo il bip", html)
        # Campo scritto: polling non cancella testo/focus/cursore.
        # Pagina statica: polling aggiorna valori senza ricreare input.
        self.assertIn('$("comandoTesto").addEventListener', html)
        self.assertIn('document.activeElement!==$("ponteUrl")', html)
        self.assertIn('dataset.modificato', html)


    def test_077_voce_vosk_stop_registro(self):
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        spec = Path(__file__).with_name("SRE.spec").read_text(encoding="utf-8")
        workflow = (Path(__file__).parent / ".github" / "workflows" / "main.yml").read_text(encoding="utf-8")
        self.assertIn('VERSIONE = "', codice)
        self.assertIn("def ascolta_voce_vosk", codice)
        self.assertIn("winsound.Beep(880, 180)", codice)
        self.assertIn("modello-voce-it", codice)
        self.assertIn("collect_all(\"vosk\")", spec)
        self.assertIn("vosk-model-small-it-0.22.zip", workflow)
        # STOP non blocca ascolto (serve per dire riattiva) ma e' chiaro in UI.
        self.assertIn("STOP attivo", html)
        self.assertIn("puoi dire «riattiva»", codice)
        # Esiti voce nel Registro visibile, non solo registro.log.
        self.assertIn("Voce: ascolto avviato", codice)
        self.assertIn('self.controllo.aggiungi_registro(f"Voce: {errore}")', codice)
        self.assertGreater(_livello_rms(b"\x00\x10" * 100), 0)

    def test_078_updater_log_esito_e_niente_timeout_forzato(self):
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        iss = Path(__file__).with_name("SRE-Setup.iss").read_text(encoding="utf-8")
        # Inno vuole /LOG="file", non "/LOG=file" (token quotato intero:
        # setup silenzioso abortiva senza log e restava la vecchia versione).
        self.assertIn("""('/LOG="' + $Log + '"')""", codice)
        self.assertNotIn("""('"/LOG=' + $Log + '"')""", codice)
        self.assertIn("helper-aggiornamento.log", codice)
        self.assertIn("Start-Process -FilePath $Setup -ArgumentList $argomenti -Wait -PassThru", codice)
        self.assertIn("setup NON lanciato", codice)
        self.assertIn("Ripristina-Pendente", codice)
        self.assertIn("GetDateTimeString", iss)

    def test_ottimizzazione_kv_dedup_stop_backoff(self):
        # Dedup programmi + STOP ferma poll + backoff 429 (limite KV gratuito).
        chiamate = []
        def trasporto(percorso, metodo="GET", dati=None, device_id="", segreto=""):
            chiamate.append(percorso)
            if percorso == "/sre/device/poll":
                return {"compito": None}
            return {"ok": True}
        with tempfile.TemporaryDirectory() as temporanea:
            stato = Path(temporanea) / "collegamento.json"
            stato.write_text(json.dumps({"device_id": "vapex-prova", "segreto": "x" * 40, "accoppiato": True}))
            app = ApplicazioneSRE(stato, trasporto)
            for _ in range(5):
                self.assertEqual(app.controlla_cloud_una_volta(), 15)
            self.assertEqual(chiamate.count("/sre/device/programs"), 1)
            self.assertEqual(chiamate.count("/sre/device/poll"), 5)
            app.stop()
            prima = len(chiamate)
            programmi_prima = chiamate.count("/sre/device/programs")
            app.controlla_cloud_una_volta()
            # STOP 0.9.13: un solo poll per rifiutare Aiutante locale alla
            # sorgente; nessuna pubblicazione né altro compito eseguito.
            self.assertEqual(len(chiamate), prima + 1)
            self.assertEqual(chiamate[-1], "/sre/device/poll")
            self.assertEqual(chiamate.count("/sre/device/programs"), programmi_prima)
            app.riattiva()
        # Backoff: errore 429 raddoppia l'attesa fino a 5 minuti.
        def trasporto_429(percorso, metodo="GET", dati=None, device_id="", segreto=""):
            raise urllib.error.HTTPError("https://esempio", 429, "troppo", None, None)
        with tempfile.TemporaryDirectory() as temporanea:
            stato = Path(temporanea) / "collegamento.json"
            stato.write_text(json.dumps({"device_id": "vapex-prova", "segreto": "x" * 40, "accoppiato": True}))
            app = ApplicazioneSRE(stato, trasporto_429)
            attese = [app.controlla_cloud_una_volta() for _ in range(6)]
            self.assertEqual(attese, [30, 60, 120, 240, 300, 300])

    def test_screenshot_remoto_due_approvazioni(self):
        import sara_agente
        originale = sara_agente.cattura_screenshot_png
        sara_agente.cattura_screenshot_png = lambda: (b"\x89PNGprova", 10, 5)
        chiamate = []
        scade = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        def trasporto(percorso, metodo="GET", dati=None, device_id="", segreto=""):
            chiamate.append((percorso, dati))
            if percorso == "/sre/device/poll":
                return {"compito": {"id": "shot12345", "tipo": "screenshot", "scade_il": scade}}
            return {"ok": True}
        try:
            with tempfile.TemporaryDirectory() as temporanea:
                stato = Path(temporanea) / "collegamento.json"
                stato.write_text(json.dumps({"device_id":"vapex-prova","segreto":"x"*40,"accoppiato":True}))
                app = ApplicazioneSRE(stato, trasporto)
                app.controlla_cloud_una_volta()
                app.approva()  # prima: solo cattura/anteprima
                self.assertIsNotNone(app.screenshot_png)
                self.assertFalse(any(c[0] == "/sre/device/result" for c in chiamate))
                app.invia_screenshot_approvato()  # seconda approvazione separata
                risultati = [c for c in chiamate if c[0] == "/sre/device/result"]
                self.assertEqual(risultati[-1][1]["stato"], "completato")
                self.assertIn("immagine_base64", risultati[-1][1]["risultato"])
        finally:
            sara_agente.cattura_screenshot_png = originale

    def test_screenshot_locale_inviabile_seconda_approvazione(self):
        import sara_agente
        originale = sara_agente.cattura_screenshot_png
        sara_agente.cattura_screenshot_png = lambda: (b"\x89PNGlocale", 12, 6)
        chiamate = []
        def trasporto(percorso, metodo="GET", dati=None, device_id="", segreto=""):
            chiamate.append((percorso, dati)); return {"ok": True}
        try:
            with tempfile.TemporaryDirectory() as temporanea:
                stato = Path(temporanea) / "collegamento.json"
                stato.write_text(json.dumps({"device_id":"vapex-prova","segreto":"x"*40,"accoppiato":True}))
                app = ApplicazioneSRE(stato, trasporto)
                app.proponi_screenshot(); app.approva()
                self.assertTrue(app.screenshot_meta["in_attesa_invio"])
                self.assertFalse(any(c[0] == "/sre/device/result" for c in chiamate))
                app.invia_screenshot_approvato()
                risultato = [c for c in chiamate if c[0] == "/sre/device/result"][-1][1]
                self.assertTrue(risultato["task_id"].startswith("locale-"))
                self.assertIn("immagine_base64", risultato["risultato"])
                html = (Path(__file__).parent / "interfaccia.html").read_text(encoding="utf-8")
                self.assertIn("Invia screenshot a Sara", html)
                self.assertIn("Scarta screenshot", html)
                self.assertIn("Chiudi anteprima", html)
                self.assertNotIn('btnInviaShot").style.display = shot.in_attesa_invio', html)
        finally:
            sara_agente.cattura_screenshot_png = originale

    def test_nessuna_rete_esterna_o_shell_nel_codice(self):
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        vietati = (
            "os.system",
            "requests",
            "shutil.rmtree",
            "os.remove",
            "os.unlink",
            '("0.0.0.0"',
            "http://www",
        )
        for termine in vietati:
            self.assertNotIn(termine, codice)
        self.assertIn("System.Speech.Recognition.SpeechRecognitionEngine", codice)
        self.assertIn("'it-IT'", codice)
        self.assertIn('HOST_LOCALE = "127.0.0.1"', codice)
        self.assertIn('URL_CLOUD = "https://cimice-cloud.macanitho.workers.dev"', codice)
        html=(Path(__file__).parent/"interfaccia.html").read_text(encoding="utf-8")
        self.assertIn("anteprimaShot",html); self.assertIn("btnInviaShot",html)
        self.assertIn('"controllo_pc"', codice)
        interfaccia = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        self.assertNotIn("https://", interfaccia)
        self.assertNotIn("http://", interfaccia)
        self.assertNotIn("//cdn", interfaccia)
        spec = Path(__file__).with_name("SRE.spec").read_text(encoding="utf-8")
        self.assertNotIn('"sfondo-sre.jpg"', spec)
        self.assertIn('"skill_index.json"', spec)
        self.assertIn('"graphify_index.json"', spec)
        self.assertTrue(Path(__file__).with_name("skill_index.json").exists())
        self.assertTrue(Path(__file__).with_name("graphify_index.json").exists())

    def test_078_barra_avanzamento_e_conferma_successo(self):
        import sara_agente
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("barra-progresso", "barraAggiornamento",
                       "bannerAggiornamento", "progressoAggiornamento",
                       "Aggiornamenti S.R.E."):
            self.assertIn(atteso, html)
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        self.assertIn("Aggiornamento effettuato con successo", codice)
        self.assertIn("/api/chiudi-esito-aggiornamento", codice)
        with tempfile.TemporaryDirectory() as temporanea:
            stato = Path(temporanea) / "collegamento.json"
            marcatore = Path(temporanea) / "aggiornamenti" / "aggiornamento-atteso.json"
            marcatore.parent.mkdir(parents=True)
            # Successo: marcatore verso la versione attuale.
            marcatore.write_text(json.dumps({"da": "0.7.7", "a": sara_agente.VERSIONE}))
            app = ApplicazioneSRE(stato, lambda *a, **k: {"ok": True})
            esito = app.istantanea()["aggiornamento"]["esito"]
            self.assertTrue(esito["successo"])
            self.assertIn(sara_agente.VERSIONE, esito["messaggio"])
            self.assertFalse(marcatore.exists())
            app.chiudi_esito_aggiornamento()
            self.assertIsNone(app.istantanea()["aggiornamento"]["esito"])
            # Fallimento: marcatore verso versione mai arrivata.
            marcatore.write_text(json.dumps({"da": sara_agente.VERSIONE, "a": "9.9.9"}))
            app2 = ApplicazioneSRE(stato, lambda *a, **k: {"ok": True})
            esito2 = app2.istantanea()["aggiornamento"]["esito"]
            self.assertFalse(esito2["successo"])
            self.assertIn("non e riuscito", esito2["messaggio"])
            self.assertIn("log", esito2)
            # Download a blocchi: percentuale reale e fasi fino a riavvio.
            pacchetto = b"MZ" + b"x" * 600000
            manifest = {"versione": "9.9.9",
                        "sha256": hashlib.sha256(pacchetto).hexdigest(),
                        "pacchetto_url": "https://github.com/smollox86x/sre-releases/releases/download/v9.9.9/SRE-Setup.exe",
                        "note": "prova"}
            class RispostaFinta:
                headers = {"Content-Length": str(len(pacchetto))}
                def __init__(self): self.pos = 0
                def read(self, n=-1):
                    pezzo = pacchetto[self.pos:self.pos+n]; self.pos += len(pezzo); return pezzo
                def __enter__(self): return self
                def __exit__(self, *a): return False
            originali = (sara_agente.scarica_manifest_github, sara_agente.urllib.request.urlopen,
                         sara_agente.in_exe, sara_agente.installata,
                         sara_agente.percorso_setup_aggiornamento)
            percentuali = []
            try:
                sara_agente.scarica_manifest_github = lambda: manifest
                sara_agente.urllib.request.urlopen = lambda *a, **k: RispostaFinta()
                sara_agente.in_exe = lambda: True
                sara_agente.installata = lambda: True
                sara_agente.percorso_setup_aggiornamento = lambda: Path(temporanea) / "aggiornamenti" / "SRE-Setup-nuovo.exe"
                vero_imposta = app2._imposta_progresso
                def spia(fase, messaggio, percentuale=None, versione=None, **extra):
                    if fase == "download" and percentuale is not None:
                        percentuali.append(percentuale)
                    return vero_imposta(fase, messaggio, percentuale, versione, **extra)
                app2._imposta_progresso = spia
                app2.aggiorna_approvato()
                for _ in range(100):
                    if not app2._aggiornamento_in_corso:
                        break
                    time.sleep(0.05)
            finally:
                (sara_agente.scarica_manifest_github, sara_agente.urllib.request.urlopen,
                 sara_agente.in_exe, sara_agente.installata,
                 sara_agente.percorso_setup_aggiornamento) = originali
            progresso = app2.istantanea()["aggiornamento"]["progresso"]
            self.assertEqual(progresso["fase"], "riavvio")
            self.assertEqual(progresso["percentuale"], 100)
            self.assertTrue(percentuali and percentuali[-1] == 100)
            self.assertTrue(any(0 < p < 100 for p in percentuali))
            self.assertTrue(marcatore.exists())

    def test_079_pagina_interna_sidebar_breadcrumb(self):
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("menu", "Controllo completo e Livello 3",
                       "Aiutante locale e Squadra Locale",
                       "Telefono ponte Tailscale", "Aggiornamenti S.R.E.",
                       "Registro attività"):
            self.assertIn(atteso, html)
        self.assertNotIn("sidebar", html)
        self.assertNotIn("breadcrumbSezione", html)

    def test_080_validazione_piano_controllo(self):
        from sara_agente import valida_piano_controllo
        azioni, livello, motivi = valida_piano_controllo([
            {"tipo": "finestra_aggancia", "titolo": "Chrome", "lato": "sinistra"},
            {"tipo": "mouse_clic", "x_percento": 50, "y_percento": 40, "etichetta": "campo ricerca"},
            {"tipo": "scrivi_testo", "testo": "camper Rimor"},
            {"tipo": "tasto", "tasto": "invio", "scopo": "cerca"},
        ], [], None)
        self.assertEqual(livello, 2); self.assertEqual(motivi, [])
        # Sensibili: conferma separata, non esecuzione dentro sessione.
        _, _, motivi = valida_piano_controllo([
            {"tipo": "mouse_clic", "x_percento": 10, "y_percento": 10, "etichetta": "Invia messaggio"},
            {"tipo": "finestra_chiudi", "titolo": "Word"},
        ], [], None)
        self.assertTrue(any("Invia" in m for m in motivi))
        self.assertTrue(any("chiusura" in m for m in motivi))
        # Vietati: shell libera, password, percorsi fuori cartella, programmi liberi.
        for piano in ([{"tipo": "shell", "comando": "dir"}],
                      [{"tipo": "scrivi_testo", "testo": "x", "scopo": "password"}],
                      [{"tipo": "file_copia", "percorso": "../segreto.txt", "destinazione": "a.txt"}],
                      [{"tipo": "apri_programma", "programma_id": "non-consentito"}],
                      [{"tipo": "scorciatoia", "combinazione": "ctrl+alt+canc"}]):
            with self.assertRaises(ValueError):
                valida_piano_controllo(piano, [], "/tmp/cartella-autorizzata")

    def test_080_sessione_temporanea_e_stop_revoca(self):
        with tempfile.TemporaryDirectory() as temporanea:
            app = ApplicazioneSRE(Path(temporanea) / "collegamento.json",
                                  lambda *a, **k: {"ok": True})
            self.assertFalse(app.istantanea()["controllo"]["attiva"])
            dati = app.avvia_sessione_controllo(3, 15, True)
            self.assertTrue(dati["controllo"]["attiva"])
            self.assertEqual(dati["controllo"]["livello"], 3)
            app.stop()
            self.assertFalse(app.istantanea()["controllo"]["attiva"])
            self.assertTrue(app._stop_controllo.is_set())
            app.riattiva()
            with self.assertRaises(ValueError):
                app.avvia_sessione_controllo(9, 15, True)

    def test_080_piano_sensibile_richiede_approvazione_separata(self):
        chiamate = []
        scade = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        def trasporto(percorso, metodo="GET", dati=None, device_id="", segreto=""):
            chiamate.append((percorso, dati))
            if percorso == "/sre/device/poll":
                return {"compito": {"id": "ctrl12345", "tipo": "controllo_pc", "scade_il": scade,
                                    "titolo": "invia messaggio",
                                    "azioni": [{"tipo": "mouse_clic", "x_percento": 50,
                                                "y_percento": 50, "etichetta": "Invia"}]}}
            return {"ok": True}
        with tempfile.TemporaryDirectory() as temporanea:
            stato = Path(temporanea) / "collegamento.json"
            stato.write_text(json.dumps({"device_id": "vapex-prova", "segreto": "x" * 40, "accoppiato": True}))
            app = ApplicazioneSRE(stato, trasporto)
            app.avvia_sessione_controllo(3, 15, True)
            app.controlla_cloud_una_volta()
            # Anche con sessione attiva: sensibile = compito in attesa, non eseguito.
            self.assertIsNotNone(app.controllo.compito_in_attesa)
            self.assertIn("Conferma separata", app.controllo.compito_in_attesa.descrizione)
            self.assertFalse(app._controllo_in_corso)
            app.rifiuta()

    def test_080_ui_controllo_e_voce(self):
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("Controllo completo e Livello 3", "Livello 3 · Completo",
                       "Chiudi sessione controllo", "Annulla ultima operazione file",
                       "attiva controllo completo", "STOP revoca subito",
                       "Password, codici e UAC mai al posto tuo"):
            self.assertIn(atteso, html)
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        for atteso in ("EsecutoreControlloWindows", "SendInput", "WM_CLOSE",
                       "SHFileOperationW", "screenshot_verifica",
                       "/api/avvia-sessione-controllo"):
            self.assertIn(atteso, codice)


    def test_080_tasto_globale_ctrl_alt_s_configurabile(self):
        from sara_agente import valida_tasto_globale, etichetta_tasto_globale, TASTO_GLOBALE_PREDEFINITO
        self.assertEqual(TASTO_GLOBALE_PREDEFINITO, "ctrl+alt+s")
        combinazione, maschera, vk = valida_tasto_globale("Ctrl+Alt+S")
        self.assertEqual(combinazione, "ctrl+alt+s")
        self.assertEqual(etichetta_tasto_globale(combinazione), "Ctrl+Alt+S")
        self.assertTrue(maschera & 0x0002 and maschera & 0x0001)
        for invalida in ("s", "shift+s", "ctrl+alt", "ctrl+ctrl+s", "ctrl+alt+invio"):
            with self.assertRaises(ValueError):
                valida_tasto_globale(invalida)
        with tempfile.TemporaryDirectory() as temporanea:
            app = ApplicazioneSRE(Path(temporanea) / "collegamento.json", lambda *a, **k: {"ok": True})
            self.assertEqual(app.istantanea()["tasto_globale"]["etichetta"], "Ctrl+Alt+S")
            dati = app.imposta_tasto_globale("ctrl+alt+spazio")
            self.assertEqual(dati["tasto_globale"]["combinazione"], "ctrl+alt+spazio")
            # secondo tocco durante ascolto = interruzione
            app._ascolto_attivo = True
            app._tasto_globale_premuto()
            self.assertTrue(app._annulla_ascolto.is_set())
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("Voce e tasto globale", "indicatoreAscolto",
                       "Scegli combinazione", "Ctrl+Alt+S"):
            self.assertIn(atteso, html)
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        self.assertIn("RegisterHotKey", codice)
        self.assertIn("MOD_NOREPEAT", codice.replace("0x4000", "MOD_NOREPEAT"))

    def test_081_input_union_completa_e_updater_robusto(self):
        import ctypes, sara_agente
        # Dimensioni native: union = MOUSEINPUT, INPUT = type+padding+union.
        esecutore = object.__new__(sara_agente.EsecutoreControlloWindows)
        esecutore.ctypes = ctypes
        esecutore.wintypes = ctypes.wintypes if hasattr(ctypes, "wintypes") else None
        if esecutore.wintypes is None:
            import ctypes.wintypes as wt; esecutore.wintypes = wt
        MOUSEINPUT, KEYBDINPUT, INPUT = esecutore._classi_input()
        # Su Windows 64 bit: MOUSEINPUT 32, KEYBDINPUT 24, INPUT 40.
        # Qui (anche Linux) conta l'invariante: union = membro piu grande.
        self.assertGreater(ctypes.sizeof(MOUSEINPUT), ctypes.sizeof(KEYBDINPUT))
        self.assertEqual(ctypes.sizeof(INPUT().u), ctypes.sizeof(MOUSEINPUT))
        self.assertGreater(ctypes.sizeof(INPUT), ctypes.sizeof(KEYBDINPUT))
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        for atteso in ('("mi", MOUSEINPUT), ("ki", KEYBDINPUT)', "/DIR=",
                       "Internal-Libera", "msedgewebview2", "stato-helper.json",
                       "quando_epoch", "non riaprirla manualmente"):
            self.assertIn(atteso, codice)
        iss = Path(__file__).with_name("SRE-Setup.iss").read_text(encoding="utf-8")
        self.assertIn("1 to 600", iss)
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        self.assertIn("Nessun aggiornamento silenzioso", html)
        # Marcatore recente/stato attivo: in corso, marcatore conservato.
        with tempfile.TemporaryDirectory() as temporanea:
            stato = Path(temporanea) / "collegamento.json"
            cartella = Path(temporanea) / "aggiornamenti"; cartella.mkdir()
            marcatore = cartella / "aggiornamento-atteso.json"
            marcatore.write_text(json.dumps(
                {"da": sara_agente.VERSIONE, "a": "9.9.9",
                 "quando_epoch": time.time()}))
            (cartella / "stato-helper.json").write_text(
                json.dumps({"stato": "installazione", "codice": -1}))
            app = ApplicazioneSRE(stato, lambda *a, **k: {"ok": True})
            esito = app.istantanea()["aggiornamento"]["esito"]
            self.assertTrue(esito["in_corso"])
            self.assertIn("ancora in corso", esito["messaggio"])
            self.assertTrue(marcatore.exists())

    # --- 0.9.0 Telefono ponte: sorgente parallela a Cloudflare ---
    def _app_ponte(self, temporanea, trasporto_ponte, trasporto_cloud=None,
                   trasporto_ollama=None):
        stato = Path(temporanea) / "collegamento.json"
        app = ApplicazioneSRE(stato, trasporto_cloud or (lambda *a, **k: {"ok": True}),
                              trasporto_ponte=trasporto_ponte,
                              trasporto_ollama=trasporto_ollama)
        app.imposta_ponte("192.168.1.50:8765", "token-ponte-segreto")
        return app, stato

    def test_090_ponte_config_token_solo_in_collegamento(self):
        from sara_agente import valida_ponte_url
        self.assertEqual(valida_ponte_url("192.168.1.50:8765"), "http://192.168.1.50:8765")
        self.assertEqual(valida_ponte_url("100.101.2.3:8765/"), "http://100.101.2.3:8765")
        self.assertEqual(valida_ponte_url("telefono.example.com/ponte/"),
                         "https://telefono.example.com/ponte")
        for invalido in ("http://8.8.8.8:8765", "https://utente:pass@example.com",
                         "https://example.com/?token=x", "ftp://192.168.1.50", ""):
            with self.assertRaises(ValueError):
                valida_ponte_url(invalido)
        with tempfile.TemporaryDirectory() as temporanea:
            app, stato = self._app_ponte(temporanea, lambda *a, **k: {"compiti": []})
            salvato = json.loads(stato.read_text(encoding="utf-8"))
            self.assertEqual(salvato["ponte_url"], "http://192.168.1.50:8765")
            self.assertEqual(salvato["ponte_token"], "token-ponte-segreto")
            istantanea = app.istantanea()
            self.assertTrue(istantanea["ponte"]["configurato"])
            self.assertTrue(istantanea["ponte"]["token_salvato"])
            self.assertNotIn("token-ponte-segreto", json.dumps(istantanea))
            # Token vuoto = tieni quello salvato; entrambi vuoti = scollega.
            app.imposta_ponte("100.101.2.3:8765", "")
            self.assertEqual(app.collegamento["ponte_token"], "token-ponte-segreto")
            app.imposta_ponte("", "")
            self.assertFalse(app.istantanea()["ponte"]["configurato"])
            self.assertNotIn("ponte_token", json.loads(stato.read_text(encoding="utf-8")))
            with self.assertRaises(ValueError):
                app.imposta_ponte("192.168.1.50:8765", "")  # token mai salvato

    def test_090_ponte_poll_compito_risultato_dedupe_cloud_intatto(self):
        chiamate_ponte, chiamate_cloud = [], []
        scade = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        compito = {"id": "ponte12345", "tipo": "stato_pc", "scade_il": scade}
        def trasporto_ponte(url, token, percorso, metodo="GET", dati=None):
            chiamate_ponte.append((url, token, percorso, metodo, dati))
            if percorso == "/compiti?destinatario=vapex":
                return {"compiti": [compito]}
            return {"ok": True}
        def trasporto_cloud(percorso, metodo="GET", dati=None, device_id="", segreto=""):
            chiamate_cloud.append(percorso)
            return {"ok": True}
        with tempfile.TemporaryDirectory() as temporanea:
            app, _ = self._app_ponte(temporanea, trasporto_ponte, trasporto_cloud)
            self.assertEqual(app.controlla_ponte_una_volta(), 2)
            istantanea = app.istantanea()
            self.assertEqual(istantanea["compito"]["sorgente"], "ponte")
            self.assertIsNotNone(istantanea["ponte"]["ultimo_controllo"])
            # Riproposto a ogni poll: dedupe, nessun "occupata" per lo stesso id.
            app.controlla_ponte_una_volta()
            self.assertFalse(any(c[2] == "/risultati" for c in chiamate_ponte))
            app.approva()
            risultati = [c for c in chiamate_ponte if c[2] == "/risultati"]
            self.assertEqual(len(risultati), 1)
            self.assertEqual(risultati[0][1], "token-ponte-segreto")
            self.assertEqual(risultati[0][4]["task_id"], "ponte12345")
            self.assertEqual(risultati[0][4]["stato"], "completato")
            self.assertIn("Sistema", risultati[0][4]["risultato"])
            self.assertEqual(chiamate_cloud, [])  # Cloudflare non toccato
            # Anche dopo il risultato, lo stesso id non viene riproposto.
            app.controlla_ponte_una_volta()
            self.assertIsNone(app.istantanea()["compito"])

    def test_090_ponte_backoff_stop_e_prova(self):
        chiamate = []
        def trasporto_errore(url, token, percorso, metodo="GET", dati=None):
            chiamate.append(percorso)
            raise urllib.error.HTTPError(url, 429, "troppo", None, None)
        with tempfile.TemporaryDirectory() as temporanea:
            app, _ = self._app_ponte(temporanea, trasporto_errore)
            attese = [app.controlla_ponte_una_volta() for _ in range(6)]
            self.assertEqual(attese, [4, 8, 16, 32, 64, 120])
            self.assertIn("429", app.istantanea()["ponte"]["errore"])
            with self.assertRaises(RuntimeError):
                app.prova_ponte()
            # STOP: polling ristretto solo per rifiutare Aiutante locale;
            # nessun altro compito viene eseguito (vedi test 0.9.13).
            app.stop()
            prima = len(chiamate)
            app.controlla_ponte_una_volta()
            self.assertEqual(len(chiamate), prima + 1)
            with self.assertRaises(RuntimeError):
                app.prova_ponte()
            app.riattiva()
        # Prova riuscita e formati risposta accettati.
        from sara_agente import _estrai_compiti_ponte
        self.assertEqual(_estrai_compiti_ponte({"compito": {"id": "a"}}), [{"id": "a"}])
        self.assertEqual(_estrai_compiti_ponte([{"id": "b"}, "x"]), [{"id": "b"}])
        self.assertEqual(_estrai_compiti_ponte({"id": "c", "tipo": "stato_pc"}),
                         [{"id": "c", "tipo": "stato_pc"}])
        self.assertEqual(_estrai_compiti_ponte({"ok": True}), [])
        with tempfile.TemporaryDirectory() as temporanea:
            app, _ = self._app_ponte(temporanea, lambda *a, **k: {"compiti": []})
            dati = app.prova_ponte()
            self.assertIsNone(dati["ponte"]["errore"])
            self.assertIsNotNone(dati["ponte"]["ultimo_controllo"])

    def test_090_screenshot_verifica_false_onorato(self):
        scade = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        piano = {"tipo": "controllo_pc", "titolo": "prova", "screenshot_verifica": False,
                 "azioni": [{"tipo": "mouse_clic", "x_percento": 50,
                             "y_percento": 50, "etichetta": "campo"}]}
        # Dentro sessione (screenshot verifica sì in sessione, no nel compito).
        with tempfile.TemporaryDirectory() as temporanea:
            app, _ = self._app_ponte(temporanea, lambda *a, **k: {"ok": True})
            avviati = []
            app._avvia_piano_controllo = lambda azioni, compito, sv: avviati.append(
                (compito.sorgente, sv))
            app.avvia_sessione_controllo(3, 15, True)
            app._compito_remoto({**piano, "id": "piano12345", "scade_il": scade},
                                sorgente="ponte")
            self.assertEqual(avviati, [("ponte", False)])
        # Fuori sessione: approvazione separata, false resta onorato.
        with tempfile.TemporaryDirectory() as temporanea:
            app, _ = self._app_ponte(temporanea, lambda *a, **k: {"ok": True})
            avviati = []
            def finto_avvio(azioni, compito, sv):
                avviati.append((compito.sorgente, sv))
                app._controllo_in_corso = True
            app._avvia_piano_controllo = finto_avvio
            app._compito_remoto({**piano, "id": "piano67890", "scade_il": scade},
                                sorgente="cloudflare")
            self.assertIn("Foto schermo: no",
                          app.controllo.compito_in_attesa.descrizione)
            app.approva()
            self.assertEqual(avviati, [("cloudflare", False)])

    def test_090_screenshot_ponte_due_approvazioni_e_stop(self):
        import sara_agente
        originale = sara_agente.cattura_screenshot_png
        sara_agente.cattura_screenshot_png = lambda: (b"\x89PNGponte", 10, 5)
        chiamate_ponte, chiamate_cloud = [], []
        scade = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        def trasporto_ponte(url, token, percorso, metodo="GET", dati=None):
            chiamate_ponte.append((percorso, dati))
            if percorso == "/compiti?destinatario=vapex":
                return {"compiti": [{"id": "shotponte1", "tipo": "screenshot",
                                     "scade_il": scade}]}
            return {"ok": True}
        try:
            with tempfile.TemporaryDirectory() as temporanea:
                app, _ = self._app_ponte(
                    temporanea, trasporto_ponte,
                    lambda *a, **k: chiamate_cloud.append(a) or {"ok": True})
                app.controlla_ponte_una_volta()
                app.approva()  # prima: solo cattura/anteprima locale
                self.assertIsNotNone(app.screenshot_png)
                self.assertFalse(any(c[0] == "/risultati" for c in chiamate_ponte))
                app.invia_screenshot_approvato()  # seconda approvazione
                risultati = [c for c in chiamate_ponte if c[0] == "/risultati"]
                self.assertEqual(risultati[-1][1]["stato"], "completato")
                self.assertIn("immagine_base64", risultati[-1][1]["risultato"])
                self.assertEqual(chiamate_cloud, [])
                # STOP con screenshot ponte in anteprima: fermato solo al ponte.
                app._compito_remoto({"id": "shotponte2", "tipo": "screenshot",
                                     "scade_il": scade}, sorgente="ponte")
                app.approva()
                app.stop()
                risultati = [c for c in chiamate_ponte if c[0] == "/risultati"]
                self.assertEqual(risultati[-1][1]["task_id"], "shotponte2")
                self.assertEqual(risultati[-1][1]["stato"], "fermato")
                self.assertEqual(chiamate_cloud, [])
        finally:
            sara_agente.cattura_screenshot_png = originale


    def test_091_scrittura_a_blocchi_e_avviso_approvazione(self):
        import ctypes, sara_agente
        esecutore = object.__new__(sara_agente.EsecutoreControlloWindows)
        esecutore.ctypes = ctypes
        import ctypes.wintypes as wt; esecutore.wintypes = wt
        esecutore.fermato = lambda: False
        chiamate = []
        class FintoUser32:
            def SendInput(self, quanti, array, dimensione):
                chiamate.append(quanti)
                return quanti
        esecutore.user32 = FintoUser32()
        attese = []
        originale_sleep = sara_agente.time.sleep
        sara_agente.time.sleep = attese.append
        try:
            esecutore._scrivi("x" * 50 + "\nFine è")
        finally:
            sara_agente.time.sleep = originale_sleep
        # Blocchi da 24: 48+48+18 eventi, mai un SendInput per carattere.
        self.assertEqual(chiamate, [48, 48, 18])
        self.assertTrue(all(a >= 0.25 for a in attese))
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        for atteso in ("def avvisa_approvazione_in_attesa", "FlashWindowEx",
                       "winsound.Beep", "_avvisa_approvazione(compito)",
                       "avvio-helper", "riaperta dall helper",
                       "helper morto subito"):
            self.assertIn(atteso, codice)
        self.assertNotIn('"DETACHED_PROCESS", 0))\n        processo', codice)
        # Fuori Windows l'avviso non esplode.
        if sara_agente.sys.platform != "win32":
            self.assertFalse(sara_agente.avvisa_approvazione_in_attesa())

    def test_092_ridisegno_approvazione_e_poll_ponte_rapido(self):
        import sara_agente
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        for atteso in ("def _forza_ridisegno_finestra", "RedrawWindow",
                       "EnumChildWindows", "InvalidateRect", "IsZoomed",
                       "larghezza + 1", "BringWindowToTop",
                       "_forza_ridisegno_finestra(hwnd)",
                       "INTERVALLO_POLL_PONTE_SECONDI = 2"):
            self.assertIn(atteso, codice)
        # Niente reload pagina per ridisegnare: stato interfaccia intatto.
        self.assertNotIn("location.reload", codice)
        # Poll ponte rapido, Cloudflare invariato (niente consumi KV in piu).
        self.assertEqual(sara_agente.INTERVALLO_POLL_PONTE_SECONDI, 2)
        self.assertEqual(sara_agente.INTERVALLO_POLL_SECONDI, 15)
        # Backoff ponte parte da 4 s e resta limitato.
        self.assertEqual(sara_agente.INTERVALLO_POLL_PONTE_MAX_SECONDI, 120)
        if sara_agente.sys.platform != "win32":
            self.assertFalse(sara_agente.avvisa_approvazione_in_attesa())

    def test_090_ui_ponte_api_e_versione(self):
        import sara_agente
        self.assertEqual(sara_agente.VERSIONE, "0.9.18")
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("Telefono ponte", 'id="ponteUrl"', 'id="ponteToken"',
                       "Salva ponte", "Prova ponte", "/api/imposta-ponte",
                       "/api/prova-ponte", "dataset.modificato",
                       "Arrivato dal Telefono ponte Tailscale"):
            self.assertIn(atteso, html)
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        for atteso in ('PERCORSO_PONTE_COMPITI = "/compiti?destinatario=vapex"',
                       'PERCORSO_PONTE_RISULTATI = "/risultati"',
                       "def controlla_ponte_una_volta", "def avvia_poll_ponte",
                       "app.avvia_poll_ponte()", 'sorgente: str = "locale"'):
            self.assertIn(atteso, codice)
        # API locali: salva/prova ponte, token mai nella risposta.
        with tempfile.TemporaryDirectory() as temporanea:
            app = ApplicazioneSRE(Path(temporanea) / "collegamento.json",
                                  lambda *a, **k: {"ok": True},
                                  trasporto_ponte=lambda *a, **k: {"compiti": []})
            server = crea_server(app, "token-di-prova", queue.Queue())
            filo = threading.Thread(target=server.serve_forever, daemon=True)
            filo.start()
            porta = server.server_address[1]
            try:
                def chiama(percorso, corpo):
                    connessione = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
                    connessione.request("POST", percorso, body=json.dumps(corpo),
                                        headers={"Content-Type": "application/json",
                                                 "X-SRE-Token": "token-di-prova"})
                    risposta = connessione.getresponse()
                    dati = risposta.read()
                    connessione.close()
                    return risposta.status, dati
                codice_http, corpo = chiama("/api/imposta-ponte",
                    {"ponte_url": "192.168.1.50:8765", "ponte_token": "segreto-api"})
                self.assertEqual(codice_http, 200)
                self.assertNotIn(b"segreto-api", corpo)
                self.assertTrue(json.loads(corpo)["ponte"]["configurato"])
                codice_http, corpo = chiama("/api/prova-ponte", {})
                self.assertEqual(codice_http, 200)
                self.assertIsNone(json.loads(corpo)["ponte"]["errore"])
            finally:
                server.shutdown()
                server.server_close()


    def test_094_interfaccia_uguale_anteprima_approvata(self):
        import sara_agente
        self.assertEqual(sara_agente.VERSIONE, "0.9.18")
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("S.R.E. Windows 98", "CMD Controllo",
                       "CMD Sara ↔ IA locali", "btnApprovaY", "btnRifiutaN",
                       "Y · Approva", "N · Nega", "btnStop", "btnRiattiva",
                       "btnParla", "comandoTesto", "ponteUrl", "ponteToken",
                       "/api/approva", "/api/rifiuta", "/api/stop",
                       "/api/ascolta-voce", "/api/imposta-ponte",
                       "/api/aggiorna", "Telefono ponte", "Ollama locale",
                       "Livello 3", "Ctrl+Alt+S", "barra-start",
                       "Nessuna risposta = nessuna azione",
                       "massimo 3 per compito", "Pacchetto Graphify"):
            self.assertIn(atteso, html)
        for assente in ("scenaFilm", "Nucleo Radiance", "onda-barre",
                        "sfondo-sre.jpg", "https://", "http://"):
            self.assertNotIn(assente, html)
        self.assertIn("position:fixed", html)
        metriche = sara_agente.metriche_hud()
        for chiave in ("cpu_percento", "ram_percento", "ram_testo",
                       "disco_libero", "disco_percento_usato"):
            self.assertIn(chiave, metriche)
        iss = Path(__file__).with_name("SRE-Setup.iss").read_text(encoding="utf-8")
        self.assertIn('#define AppVersion "0.9.18"', iss)

    def test_095_mini_sara_vera_fumetto_e_ciclo_livello3(self):
        import sara_agente
        self.assertEqual(sara_agente.VERSIONE, "0.9.18")
        self.assertFalse(sara_agente.mini_sara_attiva())
        sara_agente.mostra_mini_sara()
        sara_agente.nascondi_mini_sara()
        with tempfile.TemporaryDirectory() as temporanea:
            app = ApplicazioneSRE(Path(temporanea) / "collegamento.json",
                                  lambda *a, **k: {"ok": True})
            dati = app.avvia_sessione_controllo(3, 15, False, False)
            self.assertTrue(dati["controllo"]["attiva"])
            self.assertFalse(dati["mini_sara"]["visibile"])
            self.assertFalse(app.stato_mini_sara()["visibile"])
            app.stop()
            self.assertFalse(app.istantanea()["mini_sara"]["visibile"])
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        self.assertNotIn("from mini_sara import", codice)
        self.assertNotIn("from dialogo_aiutante import", codice)
        self.assertEqual(codice.count("minimizza_finestra_app"), 1)  # solo definizione compatibilità
        spec = Path(__file__).with_name("SRE.spec").read_text(encoding="utf-8")
        self.assertIn('excludes=["mini_sara", "mini_sara_fotogrammi", "dialogo_aiutante"]', spec)

    def test_096_mini_sara_non_blocca_mai_sre(self):
        import sara_agente
        inizio = time.time(); sara_agente.mostra_mini_sara()
        self.assertLess(time.time() - inizio, 1)
        inizio = time.time(); sara_agente.nascondi_mini_sara()
        self.assertLess(time.time() - inizio, 1)
        self.assertFalse(sara_agente.mini_sara_attiva())

    def test_097_finestra_app_mai_chrome_silenzioso(self):
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        self.assertIn("def apri_finestra_propria", codice)
        self.assertIn('background_color="#008080"', codice)
        self.assertIn("Mini Sara e finestra dialogo separata rimosse", codice)

    def test_098_approvazione_in_mini_sara(self):
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        self.assertIn('id="btnApprovaY"', html)
        self.assertIn('id="btnRifiutaN"', html)
        self.assertIn('tasto==="y"', html)
        self.assertIn('tasto==="n"', html)
        self.assertIn('["INPUT","TEXTAREA","SELECT"]', html)

    def test_099_approvazione_solo_mini_sara_senza_aprire_app(self):
        import sara_agente
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        self.assertIn("def avvisa_approvazione_in_attesa", codice)
        if sara_agente.sys.platform != "win32":
            self.assertFalse(sara_agente.avvisa_approvazione_in_attesa(solo_mini=True))

    def test_0910_mini_sara_dinamica_intera_figura_senza_occhi(self):
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        self.assertIn("senza Mini Sara", html)
        self.assertNotIn("mini-sara-avatar", html)

    def test_0910_fotogrammi_animati_approvati(self):
        spec = Path(__file__).with_name("SRE.spec").read_text(encoding="utf-8")
        self.assertIn('"mini_sara_fotogrammi"', spec)
        self.assertNotIn('"sfondo-sre.jpg"', spec)

    def test_0911_foto_schermo_solo_livello3_ponte_autorizzate(self):
        scade = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        piano = {"tipo": "controllo_pc", "titolo": "prova",
                 "azioni": [{"tipo": "screenshot_verifica"},
                            {"tipo": "mouse_clic", "x_percento": 50,
                             "y_percento": 50, "etichetta": "campo"}]}
        # Autorizzate + Livello 3 + Ponte: foto sì.
        with tempfile.TemporaryDirectory() as temporanea:
            app, _ = self._app_ponte(temporanea, lambda *a, **k: {"ok": True})
            avviati = []
            app._avvia_piano_controllo = lambda azioni, compito, sv: avviati.append(
                ([a["tipo"] for a in azioni], sv))
            dati = app.avvia_sessione_controllo(3, 15, True, True)
            self.assertTrue(dati["controllo"]["foto_schermo_sara"])
            app._compito_remoto({**piano, "id": "foto123456", "scade_il": scade},
                                sorgente="ponte")
            self.assertEqual(avviati, [(["screenshot_verifica", "mouse_clic"], True)])
            # STOP revoca anche le foto.
            app.stop()
            self.assertFalse(app.istantanea()["controllo"]["attiva"])
        # Stessa autorizzazione ma via Cloudflare: foto no, azione tolta.
        with tempfile.TemporaryDirectory() as temporanea:
            app, _ = self._app_ponte(temporanea, lambda *a, **k: {"ok": True})
            avviati = []
            app._avvia_piano_controllo = lambda azioni, compito, sv: avviati.append(
                ([a["tipo"] for a in azioni], sv))
            app.avvia_sessione_controllo(3, 15, True, True)
            app._compito_remoto({**piano, "id": "foto654321", "scade_il": scade},
                                sorgente="cloudflare")
            self.assertEqual(avviati, [(["mouse_clic"], False)])
        # Livello 2: autorizzazione forzata a no.
        with tempfile.TemporaryDirectory() as temporanea:
            app, _ = self._app_ponte(temporanea, lambda *a, **k: {"ok": True})
            dati = app.avvia_sessione_controllo(2, 15, True, True)
            self.assertFalse(dati["controllo"]["foto_schermo_sara"])
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("Foto schermo per Sara", "Solo Livello 3",
                       "mai Cloudflare", "cancellate subito dopo la lettura",
                       "checkFotoSchermo"):
            self.assertIn(atteso, html)

    def test_0912_interruttore_foto_grande_e_stabile(self):
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ('id="checkFotoSchermo"',
                       "let datiCorrenti=null,fotoSchermoScelta=false",
                       '$("checkFotoSchermo").checked=fotoSchermoScelta',
                       "fotoSchermoScelta=e.target.checked",
                       "const livello=Number(b.dataset.livello),foto=livello===3&&fotoSchermoScelta",
                       "fotoSchermoScelta=false"):
            self.assertIn(atteso, html)
        agente = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        self.assertIn('VERSIONE = "0.9.18"', agente)

    def _compito_aiutante(self, task_id="aiutante12345", prompt="Riassumi: ciao"):
        return {"id": task_id, "tipo": "aiutante_locale",
                "scade_il": (datetime.now(timezone.utc)
                             + timedelta(minutes=5)).isoformat(),
                "titolo": "Riassunto breve", "prompt": prompt}

    def test_0913_aiutante_default_spento_persistenza_ui_api(self):
        with tempfile.TemporaryDirectory() as temporanea:
            percorso = Path(temporanea) / "collegamento.json"
            app = ApplicazioneSRE(percorso_stato=percorso)
            stato = app.istantanea()["aiutante_locale"]
            self.assertFalse(stato["acceso"])
            self.assertEqual(stato["modello"], "aiutante-sara")
            self.assertEqual(stato["modelli_su"], "Disco D")
            self.assertIsNone(stato["ultimo_compito"])
            app.imposta_aiutante_locale(True)
            app2 = ApplicazioneSRE(percorso_stato=percorso)
            self.assertTrue(app2.istantanea()["aiutante_locale"]["acceso"])
            # STOP/riattiva non cambia la scelta dell'interruttore.
            app2.stop(); app2.riattiva()
            self.assertTrue(app2.istantanea()["aiutante_locale"]["acceso"])
            app2.imposta_aiutante_locale(False)
            app2.stop(); app2.riattiva()
            self.assertFalse(app2.istantanea()["aiutante_locale"]["acceso"])
            with self.assertRaises(ValueError):
                app2.imposta_aiutante_locale("si")
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("Aiutante locale", "checkAiutanteLocale",
                       "checkAiutanteLocale", "Acceso · pronto sul Vapex",
                       "Sara → Telefono ponte → S.R.E. → Ollama locale",
                       "/api/imposta-aiutante-locale", "Ultimo compito",
                       "Nessun Livello 3", "STOP blocca tutto subito"):
            self.assertIn(atteso, html)
        codice = Path(sara_agente.__file__).read_text(encoding="utf-8")
        self.assertIn('"/api/imposta-aiutante-locale"', codice)
        self.assertIn('#define AppVersion "0.9.18"',
                      Path(__file__).with_name("SRE-Setup.iss")
                      .read_text(encoding="utf-8"))

    def test_0913_aiutante_rifiuti_senza_chiamare_ollama(self):
        risultati = []
        def ponte(url, token, percorso, metodo="GET", dati=None):
            if percorso == "/risultati":
                risultati.append(dati)
            return {"compiti": []}
        chiamate_ollama = []
        def ollama(prompt):
            chiamate_ollama.append(prompt)
            return {"risposta": "ok", "modello": "aiutante-sara", "troncata": False}
        with tempfile.TemporaryDirectory() as temporanea:
            def cloud(percorso, metodo="GET", dati=None, device_id="", segreto=""):
                if percorso == "/sre/device/result":
                    risultati.append(dati)
                return {"ok": True}
            app, _ = self._app_ponte(temporanea, ponte, cloud,
                                     trasporto_ollama=ollama)
            # Spento.
            app._compito_remoto(self._compito_aiutante("aiutante-spento"),
                                sorgente="ponte")
            self.assertEqual(risultati[-1]["stato"], "errore")
            self.assertIn("spento", risultati[-1]["messaggio"])
            # Cloudflare anche con interruttore acceso.
            app.imposta_aiutante_locale(True)
            app.collegamento.update({"device_id": "dev", "segreto": "seg",
                                     "accoppiato": True})
            app._compito_remoto(self._compito_aiutante("aiutante-cloud"),
                                sorgente="cloudflare")
            self.assertEqual(risultati[-1]["stato"], "errore")
            self.assertIn("solo dal Telefono ponte", risultati[-1]["messaggio"])
            # STOP via polling Ponte: rifiuto alla sorgente, altri compiti ignorati.
            app.stop()
            def ponte_stop(url, token, percorso, metodo="GET", dati=None):
                if percorso == "/risultati":
                    risultati.append(dati); return {"ok": True}
                return {"compiti": [self._compito_aiutante("aiutante-stop"),
                                    {"id": "stato-stop1", "tipo": "stato_pc",
                                     "scade_il": self._compito_aiutante()["scade_il"]}]}
            app.trasporto_ponte = ponte_stop
            app.controlla_ponte_una_volta()
            self.assertEqual(risultati[-1]["task_id"], "aiutante-stop")
            self.assertEqual(risultati[-1]["stato"], "fermato")
            self.assertIn("STOP attivo", risultati[-1]["messaggio"])
            self.assertIsNone(app.istantanea()["compito"])
        self.assertEqual(chiamate_ollama, [])

    def test_0913_aiutante_successo_errore_e_limiti(self):
        risultati = []
        def ponte(url, token, percorso, metodo="GET", dati=None):
            if percorso == "/risultati":
                risultati.append(dati)
            return {"compiti": []}
        prompts = []
        def ollama(prompt):
            prompts.append(prompt)
            return {"risposta": "Riassunto fatto", "modello": "altro",
                    "troncata": False}
        with tempfile.TemporaryDirectory() as temporanea:
            app, _ = self._app_ponte(temporanea, ponte, trasporto_ollama=ollama)
            app.imposta_aiutante_locale(True)
            app._compito_remoto(self._compito_aiutante(), sorgente="ponte")
            app._filo_aiutante.join(2)
            self.assertFalse(app._filo_aiutante.is_alive())
            self.assertEqual(len(prompts), 1)
            self.assertIn("Riassumi: ciao", prompts[0])
            self.assertLessEqual(len(prompts[0]), 8000)
            self.assertEqual(risultati[-1]["stato"], "completato")
            self.assertEqual(risultati[-1]["risultato"]["risposta"], "Riassunto fatto")
            self.assertEqual(risultati[-1]["risultato"]["modello"], "aiutante-sara")
            ultimo = app.istantanea()["aiutante_locale"]["ultimo_compito"]
            self.assertEqual(ultimo["stato"], "completato")
            self.assertEqual(ultimo["titolo"], "Riassunto breve")
            self.assertTrue(any("Aiutante locale avviato" in r
                                for r in app.controllo.registro))
            self.assertTrue(any("Aiutante locale completato" in r
                                for r in app.controllo.registro))
            # Prompt troppo lungo / campo extra: niente Ollama.
            app._compito_remoto(self._compito_aiutante(
                "aiutante-lungo", "x" * 8001), sorgente="ponte")
            self.assertIn("troppo lungo", risultati[-1]["messaggio"])
            extra = self._compito_aiutante("aiutante-extra")
            extra["modello"] = "altro"
            app._compito_remoto(extra, sorgente="ponte")
            self.assertIn("Formato Aiutante locale non valido",
                          risultati[-1]["messaggio"])
            self.assertEqual(len(prompts), 1)
            # Errore Ollama chiaro.
            app.trasporto_ollama = lambda prompt: (_ for _ in ()).throw(
                RuntimeError("Ollama locale non raggiungibile sul Vapex."))
            app._compito_remoto(self._compito_aiutante("aiutante-errore"),
                                sorgente="ponte")
            app._filo_aiutante.join(2)
            self.assertEqual(risultati[-1]["stato"], "errore")
            self.assertIn("non raggiungibile", risultati[-1]["messaggio"])

    def test_0914_envelope_ponte_reale_e_rifiuti(self):
        risultati = []
        def ponte(url, token, percorso, metodo="GET", dati=None):
            if percorso == "/risultati":
                risultati.append(dati)
            return {"compiti": []}
        prompts = []
        def ollama(prompt):
            prompts.append(prompt)
            return {"risposta": "Envelope ok", "modello": "aiutante-sara",
                    "troncata": False}
        def envelope(task_id):
            compito = self._compito_aiutante(task_id)
            compito.update({
                "azioni": [], "screenshot_verifica": False,
                "destinatario": "vapex", "testo": "Riassunto breve",
                "parametri": {}, "screenshot": False,
                "creatoIl": 1766736000000, "scadenzaIl": 1766736300000,
                "consegnatoIl": None, "completato": False,
            })
            return compito
        with tempfile.TemporaryDirectory() as temporanea:
            app, _ = self._app_ponte(temporanea, ponte, trasporto_ollama=ollama)
            app.imposta_aiutante_locale(True)
            # Envelope completo del Ponte: testo ignorato, prompt usato.
            app._compito_remoto(envelope("aiutante-envelope"),
                                sorgente="ponte")
            app._filo_aiutante.join(2)
            self.assertEqual(len(prompts), 1)
            self.assertIn("Riassumi: ciao", prompts[0])
            self.assertLessEqual(len(prompts[0]), 8000)
            self.assertEqual(risultati[-1]["stato"], "completato")
            self.assertEqual(risultati[-1]["risultato"]["risposta"],
                             "Envelope ok")
            rifiuti = [
                ("aiutante-azioni", {"azioni": [{"tipo": "clic"}]},
                 "azioni deve essere una lista vuota"),
                ("aiutante-shot", {"screenshot": True},
                 "screenshot deve essere false"),
                ("aiutante-shotver", {"screenshot_verifica": True},
                 "screenshot_verifica deve essere false"),
                ("aiutante-param", {"parametri": {"x": 1}},
                 "parametri puo contenere solo il profilo"),
                ("aiutante-dest", {"destinatario": "telefono"},
                 "destinatario deve essere vapex"),
                ("aiutante-testo", {"testo": "x" * 501},
                 "testo deve essere una stringa"),
                ("aiutante-tempo", {"creatoIl": "ieri"},
                 "creatoIl deve essere un numero o null"),
                ("aiutante-completato", {"completato": True},
                 "completato deve essere false"),
            ]
            for task_id, modifica, atteso in rifiuti:
                compito = envelope(task_id); compito.update(modifica)
                app._compito_remoto(compito, sorgente="ponte")
                self.assertEqual(risultati[-1]["stato"], "errore", task_id)
                self.assertIn(atteso, risultati[-1]["messaggio"], task_id)
            for indice, campo in enumerate(
                    ("model", "modello", "url", "tool", "tools", "file",
                     "percorso")):
                compito = envelope(f"aiutante-extra-{indice}")
                compito[campo] = "vietato"
                app._compito_remoto(compito, sorgente="ponte")
                self.assertEqual(risultati[-1]["stato"], "errore", campo)
                self.assertIn("campi non ammessi",
                              risultati[-1]["messaggio"], campo)
            # Nessun rifiuto ha chiamato Ollama.
            self.assertEqual(len(prompts), 1)
            self.assertIn("Riassumi: ciao", prompts[0])
            self.assertLessEqual(len(prompts[0]), 8000)

    def test_0916_due_profili_allowlist_config_dialogo(self):
        risultati = []
        def ponte(url, token, percorso, metodo="GET", dati=None):
            if percorso == "/risultati":
                risultati.append(dati)
            return {"compiti": []}
        chiamate = []
        def ollama(prompt, modello, consentiti):
            chiamate.append((prompt, modello, set(consentiti)))
            return {"risposta": "Risposta " + modello,
                    "modello": modello, "troncata": False}
        with tempfile.TemporaryDirectory() as temporanea:
            app, _ = self._app_ponte(temporanea, ponte,
                                     trasporto_ollama=ollama)
            app.imposta_aiutante_locale(True)
            stato = app.istantanea()["aiutante_locale"]
            self.assertEqual(stato["profili"]["veloce"]["modello"],
                             "aiutante-sara")
            self.assertEqual(stato["profili"]["profondo"]["modello"],
                             "aiutante-sara-profondo")
            # Nome profondo configurabile solo localmente e persistente.
            app.imposta_modello_profondo("qwen3:14b")
            app2 = ApplicazioneSRE(percorso_stato=app.percorso_stato)
            self.assertEqual(
                app2.istantanea()["aiutante_locale"]["profili"]
                ["profondo"]["modello"], "qwen3:14b")
            for nome in ("", "http://x", "modello libero", "../x",
                         "a/b", "x;rm"):
                with self.assertRaises(ValueError):
                    app.imposta_modello_profondo(nome)
            # Sara sceglie profondo: S.R.E. risolve nella sua allowlist.
            compito = self._compito_aiutante("aiutante-profondo")
            compito["parametri"] = {"profilo": "profondo"}
            app._compito_remoto(compito, sorgente="ponte")
            app._filo_aiutante.join(2)
            self.assertEqual(chiamate[-1][1], "qwen3:14b")
            self.assertEqual(chiamate[-1][2],
                             {"aiutante-sara", "qwen3:14b"})
            self.assertEqual(risultati[-1]["risultato"]["profilo"],
                             "profondo")
            self.assertEqual(risultati[-1]["risultato"]["modello"],
                             "qwen3:14b")
            dialogo = app.stato_dialogo_aiutante()
            self.assertEqual((dialogo["profilo"], dialogo["modello"]),
                             ("profondo", "qwen3:14b"))
            ultimo = app.istantanea()["aiutante_locale"]["ultimo_compito"]
            self.assertEqual((ultimo["profilo"], ultimo["modello"]),
                             ("profondo", "qwen3:14b"))
            # Profilo assente resta veloce per compatibilita.
            app._compito_remoto(self._compito_aiutante("aiutante-veloce"),
                                sorgente="ponte")
            app._filo_aiutante.join(2)
            self.assertEqual(chiamate[-1][1], "aiutante-sara")
            self.assertEqual(risultati[-1]["risultato"]["profilo"], "veloce")
            # Nome modello/profilo libero dal Ponte: rifiuto, niente Ollama.
            prima = len(chiamate)
            for task_id, parametri in (
                    ("aiutante-profilo-x", {"profilo": "qwen3:14b"}),
                    ("aiutante-modello-x", {"modello": "qwen3:14b"}),
                    ("aiutante-extra-x", {"profilo": "profondo", "x": 1})):
                compito = self._compito_aiutante(task_id)
                compito["parametri"] = parametri
                app._compito_remoto(compito, sorgente="ponte")
                self.assertEqual(risultati[-1]["stato"], "errore", task_id)
            self.assertEqual(len(chiamate), prima)
        html = Path(__file__).with_name("interfaccia.html").read_text(
            encoding="utf-8")
        for atteso in ("modelloProfondoAiutante", "Salva modello profondo",
                       "/api/imposta-modello-profondo", "profiliAiutante"):
            self.assertIn(atteso, html)
        self.assertIn("Profilo:", html)
        self.assertIn("Modello:", html)
        self.assertIn("Skill selezionate:", html)
        self.assertIn("Pacchetto Graphify:", html)
        with self.assertRaises(ValueError):
            sara_agente.chiama_aiutante_ollama(
                "Ciao", "qwen3:14b", {"aiutante-sara"})

    def test_0913_ollama_solo_loopback_modello_fisso(self):
        catturata = {}
        class RispostaFinta:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, n=-1):
                return json.dumps({"response": "Ciao Marco"}).encode()
        class ApritoreFinto:
            def open(self, richiesta, timeout=None):
                catturata["url"] = richiesta.full_url
                catturata["timeout"] = timeout
                catturata["corpo"] = json.loads(richiesta.data.decode())
                return RispostaFinta()
        with unittest.mock.patch.object(
                sara_agente.urllib.request, "build_opener",
                return_value=ApritoreFinto()):
            esito = sara_agente.chiama_aiutante_ollama("Ciao")
        self.assertEqual(catturata["url"],
                         "http://127.0.0.1:11434/api/generate")
        self.assertEqual(catturata["corpo"], {
            "model": "aiutante-sara", "prompt": "Ciao", "stream": False})
        self.assertEqual(esito["risposta"], "Ciao Marco")
        with self.assertRaises(ValueError):
            sara_agente.chiama_aiutante_ollama("x" * 8001)

    def _app_dialogo(self, temporanea, ollama, aperture, chiusure=None):
        risultati = []
        def ponte(url, token, percorso, metodo="GET", dati=None):
            if percorso == "/risultati":
                risultati.append(dati)
            return {"compiti": []}
        percorso = Path(temporanea) / "collegamento.json"
        app = ApplicazioneSRE(
            percorso_stato=percorso,
            trasporto=lambda *a, **k: {"ok": True},
            trasporto_ponte=ponte, trasporto_ollama=ollama,
            apri_dialogo=lambda: aperture.append(True) or True,
            chiudi_dialogo=lambda: (chiusure.append(True)
                                    if chiusure is not None else None))
        app.imposta_ponte("192.168.1.50:8765", "token-ponte-segreto")
        app.imposta_aiutante_locale(True)
        return app, percorso, risultati

    def test_0915_dialogo_default_persistenza_ui_modulo(self):
        self.assertEqual(sara_agente.VERSIONE, "0.9.18")
        with tempfile.TemporaryDirectory() as temporanea:
            percorso = Path(temporanea) / "collegamento.json"
            app = ApplicazioneSRE(percorso_stato=percorso)
            self.assertTrue(app.istantanea()["aiutante_locale"]["mostra_dialogo"])
            app.imposta_mostra_dialogo_aiutante(False)
            app2 = ApplicazioneSRE(percorso_stato=percorso)
            self.assertFalse(app2.istantanea()["aiutante_locale"]["mostra_dialogo"])
            with self.assertRaises(ValueError):
                app2.imposta_mostra_dialogo_aiutante("si")
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("Mostra dialogo nel CMD destro", "checkDialogoAiutante",
                       "CMD Sara ↔ IA locali", "a.mostra_dialogo!==false",
                       "/api/imposta-dialogo-aiutante",
                       "Spegnilo per i compiti privati",
                       "Skill selezionate:", "Pacchetto Graphify:",
                       "Aiutante sta pensando", "Aiutante risponde:",
                       "Compito completato. Risultato inviato a Sara."):
            self.assertIn(atteso, html)
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        self.assertNotIn("from dialogo_aiutante import", codice)
        spec = Path(__file__).with_name("SRE.spec").read_text(encoding="utf-8")
        self.assertIn('"dialogo_aiutante"', spec)  # escluso dal pacchetto
        self.assertIn('"squadra_locale"', spec)
        self.assertIn('#define AppVersion "0.9.18"',
                      Path(__file__).with_name("SRE-Setup.iss").read_text(encoding="utf-8"))

    def test_0915_dialogo_ciclo_chiusura_riapertura_e_privacy(self):
        aperture = []
        iniziato = threading.Event(); rilascia = threading.Event()
        prompt_segreto = "PROMPT-PRIVATO-0915 <script>non eseguire</script>"
        risposta_segreta = "RISPOSTA-PRIVATA-0915"
        def ollama(prompt):
            iniziato.set(); rilascia.wait(3)
            return {"risposta": risposta_segreta,
                    "modello": "aiutante-sara", "troncata": False}
        with tempfile.TemporaryDirectory() as temporanea:
            app, percorso, risultati = self._app_dialogo(
                temporanea, ollama, aperture)
            app._compito_remoto(self._compito_aiutante(
                "dialogo-primo", prompt_segreto), sorgente="ponte")
            self.assertTrue(iniziato.wait(2))
            stato = app.stato_dialogo_aiutante()
            self.assertEqual(stato["stato"], "pensando")
            self.assertEqual(stato["prompt"], prompt_segreto)
            self.assertEqual(aperture, [])
            # Compatibilità chiusura: nessuna finestra da riaprire.
            app.segna_dialogo_aiutante_chiusa(stato["seq"])
            rilascia.set(); app._filo_aiutante.join(2)
            stato = app.stato_dialogo_aiutante()
            self.assertEqual(stato["stato"], "completato")
            self.assertEqual(stato["risposta"], risposta_segreta)
            self.assertEqual(aperture, [])
            self.assertEqual(risultati[-1]["stato"], "completato")
            # Prompt/risposta solo memoria: non persistiti né in snapshot.
            salvato = percorso.read_text(encoding="utf-8")
            self.assertNotIn(prompt_segreto, salvato)
            self.assertNotIn(risposta_segreta, salvato)
            self.assertIn(prompt_segreto, json.dumps(app.istantanea()))
            self.assertIn(risposta_segreta, json.dumps(app.istantanea()))
            self.assertFalse(any(prompt_segreto in r or risposta_segreta in r
                                 for r in app.controllo.registro))
            # Nuovo compito aggiorna CMD destro integrato.
            iniziato.clear(); rilascia.clear()
            app._compito_remoto(self._compito_aiutante(
                "dialogo-secondo", "Secondo prompt"), sorgente="ponte")
            self.assertTrue(iniziato.wait(2))
            self.assertEqual(aperture, [])
            self.assertEqual(app.stato_dialogo_aiutante()["prompt"],
                             "Secondo prompt")
            rilascia.set(); app._filo_aiutante.join(2)

    def test_0915_dialogo_spento_errore_stop(self):
        aperture = []; chiusure = []
        with tempfile.TemporaryDirectory() as temporanea:
            app, _, risultati = self._app_dialogo(
                temporanea,
                lambda prompt: {"risposta": "nascosta",
                                "modello": "aiutante-sara",
                                "troncata": False},
                aperture, chiusure)
            app.imposta_mostra_dialogo_aiutante(False)
            app._compito_remoto(self._compito_aiutante(
                "dialogo-nascosto", "prompt nascosto"), sorgente="ponte")
            app._filo_aiutante.join(2)
            self.assertEqual(aperture, [])
            self.assertEqual(risultati[-1]["stato"], "completato")
            stato = app.stato_dialogo_aiutante()
            self.assertEqual(stato["prompt"], "")
            self.assertEqual(stato["risposta"], "")
            # Errore visibile se riacceso.
            app.imposta_mostra_dialogo_aiutante(True)
            app.trasporto_ollama = lambda prompt: (_ for _ in ()).throw(
                RuntimeError("Ollama locale non raggiungibile sul Vapex."))
            app._compito_remoto(self._compito_aiutante(
                "dialogo-errore", "prompt errore"), sorgente="ponte")
            app._filo_aiutante.join(2)
            stato = app.stato_dialogo_aiutante()
            self.assertEqual(stato["stato"], "errore")
            self.assertIn("non raggiungibile", stato["messaggio"])
            self.assertEqual(aperture, [])
            # STOP durante esecuzione: dialogo fermato, risposta non mostrata.
            iniziato = threading.Event(); rilascia = threading.Event()
            def ollama_lento(prompt):
                iniziato.set(); rilascia.wait(3)
                return {"risposta": "non mostrare",
                        "modello": "aiutante-sara", "troncata": False}
            app.trasporto_ollama = ollama_lento
            app._compito_remoto(self._compito_aiutante(
                "dialogo-stop", "prompt stop"), sorgente="ponte")
            self.assertTrue(iniziato.wait(2))
            app.stop()
            self.assertEqual(app.stato_dialogo_aiutante()["stato"], "fermato")
            rilascia.set(); app._filo_aiutante.join(2)
            stato = app.stato_dialogo_aiutante()
            self.assertEqual(stato["stato"], "fermato")
            self.assertEqual(stato["risposta"], "")
            self.assertIn("STOP", stato["messaggio"])

    def test_0915_dialogo_endpoint_auth_e_launcher(self):
        with tempfile.TemporaryDirectory() as temporanea:
            app = ApplicazioneSRE(
                percorso_stato=Path(temporanea) / "collegamento.json")
            app._dialogo_aiutante.update(
                seq=7, stato="pensando", prompt="prompt endpoint")
            app._dialogo_seq = 7
            server = crea_server(app, "token-dialogo", queue.Queue())
            filo = threading.Thread(target=server.serve_forever, daemon=True)
            filo.start()
            try:
                porta = server.server_address[1]
                def richiesta(percorso, metodo="GET", corpo=None):
                    conn = http.client.HTTPConnection(
                        "127.0.0.1", porta, timeout=3)
                    conn.request(metodo, percorso,
                                 body=json.dumps(corpo) if corpo else None,
                                 headers={"Content-Type": "application/json"})
                    risposta = conn.getresponse()
                    dati = json.loads(risposta.read() or b"{}")
                    conn.close()
                    return risposta.status, dati
                codice, _ = richiesta("/api/dialogo-aiutante")
                self.assertEqual(codice, 403)
                codice, dati = richiesta(
                    "/api/dialogo-aiutante?token=token-dialogo")
                self.assertEqual(codice, 200)
                self.assertEqual(dati["prompt"], "prompt endpoint")
                codice, _ = richiesta(
                    "/api/dialogo-aiutante-chiusa?token=token-dialogo",
                    "POST", {"seq": 7})
                self.assertEqual(codice, 200)
                self.assertEqual(app._dialogo_chiuso_seq, 7)
                codice, _ = richiesta(
                    "/api/imposta-dialogo-aiutante?token=token-dialogo",
                    "POST", {"mostra": False})
                self.assertEqual(codice, 200)
                self.assertFalse(app._mostra_dialogo_aiutante())
            finally:
                server.shutdown(); server.server_close()
        # Launcher separato rimosso: compatibilità inerte, nessun processo.
        self.assertTrue(sara_agente.mostra_dialogo_aiutante())
        self.assertFalse(sara_agente.dialogo_aiutante_attiva())
        sara_agente.chiudi_dialogo_aiutante()
        with unittest.mock.patch.object(sara_agente.subprocess, "Popen") as popen:
            self.assertTrue(sara_agente.mostra_dialogo_aiutante())
            popen.assert_not_called()

    def test_0917_squadra_locale_skill_graphify_sicuri(self):
        import squadra_locale
        stato = squadra_locale.stato_squadra_locale()
        self.assertEqual(stato["skill_totali"], 37)
        self.assertEqual(stato["skill_massimo"], 3)
        self.assertEqual(stato["graphify_nodi"], 536)
        self.assertEqual(stato["graphify_collegamenti"], 1117)
        contesto = squadra_locale.prepara_contesto(
            "Bug interfaccia", "Correggi bug interfaccia Windows e verifica build", 8000)
        self.assertLessEqual(len(contesto["skill"]), 3)
        self.assertLessEqual(len(contesto["graphify"]["nodi"]), 18)
        self.assertLessEqual(len(contesto["graphify"]["file"]), 10)
        self.assertLessEqual(len(contesto["prompt"]), 8000)
        self.assertIn("Correggi bug interfaccia Windows", contesto["prompt"])
        testo = json.dumps(contesto, ensure_ascii=False).lower()
        for vietato in ("password", "token", "api key", "private key",
                        "segreti.h", "/home/", "c:\\users"):
            self.assertNotIn(vietato, testo)
        semplice = squadra_locale.prepara_contesto("Riassunto", "Riassumi: ciao", 8000)
        self.assertEqual(semplice["skill"], [])
        self.assertEqual(semplice["graphify"]["nodi"], [])
        verifica = squadra_locale.verifica_risposta("Risposta utile", "veloce", "aiutante-sara")
        self.assertEqual(verifica["stato"], "pronta_per_sara")



if __name__ == "__main__":
    unittest.main()
