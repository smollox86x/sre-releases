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
            self.assertIn("Una luce che collega", pagina)
            self.assertIn("scenaFilm", pagina)
            self.assertIn("CPU VAPEX", pagina)
            self.assertIn("Push-to-talk", pagina)
            self.assertIn("SpeechRecognition", pagina)
            self.assertIn('riconoscimento.lang = "it-IT"', pagina)
            self.assertIn("riconoscimento.continuous = false", pagina)
            self.assertIn("speechSynthesis", pagina)
            self.assertNotIn("await if", pagina)
            self.assertIn("riconoscimento è Vosk italiano offline", pagina)
            self.assertEqual(pagina.count('id="btnChiudi"'),1)
            self.assertIn('id="btnChiudiCassetto"',pagina)
            self.assertIn("barra-sotto",pagina)
            self.assertIn("Programmi consentiti", pagina)
            self.assertIn("seconda approvazione", pagina)
            self.assertIn("Aggiornamenti S.R.E.", pagina)
            self.assertIn("Nessun aggiornamento silenzioso", pagina)
            self.assertIn("non la voce Sara di Muse", pagina)
            for comando in ("controlla il PC", "scegli cartella", "approva",
                            "rifiuta", "stop", "riattiva"):
                self.assertIn(comando, pagina)
            self.assertIn('class="modulo attiva"', pagina)
            self.assertIn('class="pannello compito-pannello"', pagina)
            self.assertNotIn('class="nodo', pagina)
            # I valori di esempio dell'immagine non sono nel codice reale:
            # sono coperti dai pannelli veri sovrapposti.
            for valore_finto in ("Organizza file nella cartella Documenti",
                                 "6,4 / 16 GB", "martedì 21 maggio"):
                self.assertNotIn(valore_finto, pagina)
            codice, _ = chiama("GET", "/sfondo-sre.jpg")
            self.assertEqual(codice, 403)
            codice, corpo = chiama("GET", "/sfondo-sre.jpg", "token-di-prova")
            self.assertEqual(codice, 200)
            self.assertTrue(corpo.startswith(b"\xff\xd8"))  # JPEG locale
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
            archivio.writestr("sfondo-sre.jpg", b"\xff\xd8")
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
        self.assertIn('parla.type = "button"', html)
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
        self.assertIn("bozzaComandoTesto", html)
        self.assertIn("function sostituisciCassetto", html)
        self.assertIn('attivo.id === "comandoTesto"', html)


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
        self.assertIn("STOP attivo: preparo il microfono", html)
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
        sfondo = Path(__file__).with_name("sfondo-sre.jpg")
        self.assertTrue(sfondo.exists())
        self.assertGreater(sfondo.stat().st_size, 100_000)

    def test_078_barra_avanzamento_e_conferma_successo(self):
        import sara_agente
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("barra-aggiornamento", "fasi-aggiornamento",
                       "bannerAggiornamento", "Riprova aggiornamento",
                       "barra di avanzamento e conferma finale"):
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
        for atteso in ("sidebar", "breadcrumbSezione", "btnIndietro",
                       "Home luminosa", "← Indietro", "Home ›",
                       "Permessi e aggiornamenti"):
            self.assertIn(atteso, html)
        self.assertNotIn("aggiornamenti v0.7.3", html)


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
        for atteso in ("Controllo completo Sara", "Livello 3 completo",
                       "Chiudi sessione controllo", "Annulla ultima operazione file",
                       "attiva controllo completo", "STOP revoca subito",
                       "password, codici e UAC mai al posto tuo"):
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
        for atteso in ("Tasto globale push-to-talk", "indicatoreAscolto",
                       "Registra combinazione", "Ctrl+Alt+S"):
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
        self.assertIn("Non riaprirla manualmente per 2 minuti", html)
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
        self.assertEqual(sara_agente.VERSIONE, "0.9.15")
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("Telefono ponte", 'id = "ponteUrl"', 'id = "ponteToken"',
                       "Salva ponte", "Prova ponte", "/api/imposta-ponte",
                       "/api/prova-ponte", "bozzaPonteToken",
                       "Arrivato dal Telefono ponte"):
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
        self.assertEqual(sara_agente.VERSIONE, "0.9.15")
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        # Layout anteprima approvata: barra alta, moduli, nucleo S, frase,
        # pannelli inclinati, barra inferiore sempre visibile con STOP.
        for atteso in ("barra-alta", "Nucleo Radiance", "Collegamento",
                       'id="orologio"', "Locale · 100% privato", "MODULI",
                       "Sara è qui con te", "badgePermessi", "etichetta voce-eti",
                       "PONTE ·", "frase-grande", "collega", "onda-barre",
                       "Parla con Sara", "Scrivi un comando", "btnScriviComando",
                       "Attività recente", "attivitaRecente", "barra-sotto",
                       "CPU VAPEX", "DISCO LIBERO", "anelloCpu", "anelloRam",
                       "anelloDisco", "ponteFondo", "btnStop",
                       "Lettera S luminosa", "Scia luminosa del cursore",
                       "energiaMouse", "--mx", "scenaFilm", "scansione",
                       "galleggia", "stopPulsa", "sre-ascolto",
                       "visibilitychange", "requestAnimationFrame"):
            self.assertIn(atteso, html)
        # Niente vecchia Home a nodi circolari / pannello PRESENZA.
        for assente in ("nodo pc", "nodo file", "PRESENZA", "Mappa viva",
                        "nota-anteprima", "copertura-titolo"):
            self.assertNotIn(assente, html)
        # Barra inferiore sopra pagina interna: mai coperta.
        self.assertIn("z-index:34", html)
        self.assertIn("z-index:35", html)
        self.assertIn("bottom:12.5%", html)
        self.assertNotIn("prefers-reduced-motion", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("http://", html)
        # Funzioni esistenti intatte: stessi ID e stesse API.
        for atteso in ("btnApprova", "btnRifiuta", "btnStop", "btnRiattiva",
                       "btnParla", "comandoTesto", "ponteUrl", "ponteToken",
                       "/api/approva", "/api/stop", "/api/ascolta-voce",
                       "/api/imposta-ponte", "/api/aggiorna",
                       "Telefono ponte", "Controllo completo Sara"):
            self.assertIn(atteso, html)
        # Metriche HUD vere dal backend.
        metriche = sara_agente.metriche_hud()
        for chiave in ("cpu_percento", "ram_percento", "ram_testo",
                       "disco_libero", "disco_percento_usato"):
            self.assertIn(chiave, metriche)
        iss = Path(__file__).with_name("SRE-Setup.iss").read_text(encoding="utf-8")
        self.assertIn('#define AppVersion "0.9.15"', iss)


    def test_095_mini_sara_vera_fumetto_e_ciclo_livello3(self):
        import base64
        import sara_agente
        from mini_sara import AVATAR_MINI_SARA_BASE64, PAGINA_MINI_SARA
        self.assertEqual(sara_agente.VERSIONE, "0.9.15")
        # Avatar vero incorporato testo base64: WebP trasparente, niente binari repo.
        avatar = base64.b64decode(AVATAR_MINI_SARA_BASE64, validate=True)
        self.assertTrue(avatar.startswith(b"RIFF") and b"WEBP" in avatar[:16])
        self.assertGreater(len(avatar), 20000)
        for atteso in ("Mini Sara", "fumetto", "messaggio", "btnStop", "timer",
                       "/api/mini-sara", "/mini-sara-avatar.webp",
                       "/api/mini-sara-sposta", "/api/mostra-finestra",
                       "galleggia", "Sara a corpo intero"):
            self.assertIn(atteso, PAGINA_MINI_SARA)
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        for atteso in ("PROCESSO_MINI_SARA", "--mini-sara-overlay",
                       "esegui_overlay_mini_sara", "ShowWindowAsync",
                       "minimizza_finestra_app()", "mostra_mini_sara()",
                       "nascondi_mini_sara()", "sposta_mini_per_approvazione()",
                       '"/mini-sara"', '"/api/mini-sara"'):
            self.assertIn(atteso, codice)
        # Didascalie reali ma mai contenuto scritto o etichette sensibili.
        self.assertIn("sto scrivendo", sara_agente.didascalia_mini_sara(
            {"tipo": "scrivi_testo", "testo": "segreto da non mostrare"}, 2, 5))
        self.assertNotIn("segreto", sara_agente.didascalia_mini_sara(
            {"tipo": "scrivi_testo", "testo": "segreto da non mostrare"}, 2, 5))
        self.assertNotIn("password", sara_agente.didascalia_mini_sara(
            {"tipo": "mouse_clic", "etichetta": "inserisci password"}).lower())
        self.assertIn("Chrome", sara_agente.didascalia_mini_sara(
            {"tipo": "finestra_primo_piano", "titolo": "Chrome"}))
        # Ciclo Livello 3: mostra Mini + minimizza; STOP nasconde + riapre.
        eventi = []
        originali = {nome: getattr(sara_agente, nome) for nome in
                     ("mostra_mini_sara", "nascondi_mini_sara",
                      "minimizza_finestra_app", "mostra_finestra_app",
                      "sposta_mini_per_approvazione",
                      "ripristina_posizione_mini_sara")}
        try:
            for nome in originali:
                setattr(sara_agente, nome, lambda nome=nome: eventi.append(nome))
            with tempfile.TemporaryDirectory() as temporanea:
                app = ApplicazioneSRE(Path(temporanea) / "collegamento.json",
                                      lambda *a, **k: {"ok": True},
                                      trasporto_ponte=lambda *a, **k: {"compiti": []})
                dati = app.avvia_sessione_controllo(3, 15, True)
                self.assertTrue(dati["mini_sara"]["visibile"])
                self.assertIn("Livello 3 attivo", dati["mini_sara"]["messaggio"])
                self.assertEqual(eventi[-2:], ["mostra_mini_sara", "minimizza_finestra_app"])
                stato = app.stato_mini_sara()
                self.assertTrue(stato["attiva"] and stato["livello"] == 3)
                self.assertGreater(stato["secondi_restanti"], 800)
                app._avvisa_approvazione(object())
                self.assertEqual(app.stato_mini_sara()["tipo"], "approvazione")
                self.assertIn("sposta_mini_per_approvazione", eventi)
                app.stop()
                self.assertFalse(app.stato_mini_sara()["visibile"])
                self.assertEqual(eventi[-2:], ["nascondi_mini_sara", "mostra_finestra_app"])
                # Scadenza: nasconde e riapre una sola volta.
                app.riattiva(); app.avvia_sessione_controllo(3, 15, True)
                app.sessione_controllo["scade_il"] = time.time() - 1
                eventi.clear()
                stato = app.stato_mini_sara()
                self.assertFalse(stato["attiva"] or stato["visibile"])
                self.assertIn("scaduto", stato["messaggio"])
                self.assertEqual(eventi, ["nascondi_mini_sara", "mostra_finestra_app"])
                app.stato_mini_sara()
                self.assertEqual(eventi, ["nascondi_mini_sara", "mostra_finestra_app"])
        finally:
            for nome, funzione in originali.items():
                setattr(sara_agente, nome, funzione)
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        self.assertIn("Mini Sara vera a corpo intero", html)
        iss = Path(__file__).with_name("SRE-Setup.iss").read_text(encoding="utf-8")
        self.assertIn('#define AppVersion "0.9.15"', iss)

    def test_096_mini_sara_non_blocca_mai_sre(self):
        import sara_agente
        self.assertEqual(sara_agente.VERSIONE, "0.9.15")
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        mini = Path(__file__).with_name("mini_sara.py").read_text(encoding="utf-8")
        # Regressione blocco 0.9.5: niente seconda finestra WebView2,
        # niente evaluate_js sincrono, niente UPDATENOW.
        for assente in ("FINESTRA_MINI_SARA", "transparent=True",
                        "evaluate_js", "RDW_UPDATENOW", "UpdateWindow"):
            self.assertNotIn(assente, codice)
        self.assertEqual(codice.count("webview.create_window"), 1)
        for atteso in ("PROCESSO_MINI_SARA", "--mini-sara-overlay",
                       "ShowWindowAsync", "MINI_SARA_RIPROVA_DOPO",
                       "posizione_richiesta"):
            self.assertIn(atteso, codice)
        for atteso in ("PROCESSO SEPARATO", "queue.Queue(maxsize=1)",
                       "timeout=2", "-topmost", "AVATAR_MINI_SARA_PNG_BASE64"):
            self.assertIn(atteso, mini)
        # Overlay bloccato: mostra/nascondi ritornano subito.
        class ProcessoBloccato:
            def __init__(self): self.terminato = False
            def poll(self): return None
            def terminate(self): self.terminato = True
            def wait(self, timeout=None): raise TimeoutError
            def kill(self): self.terminato = True
        originale = sara_agente.PROCESSO_MINI_SARA
        indirizzo = sara_agente.INDIRIZZO_MINI_SARA[0]
        riprova = sara_agente.MINI_SARA_RIPROVA_DOPO[0]
        try:
            bloccato = ProcessoBloccato()
            sara_agente.PROCESSO_MINI_SARA = bloccato
            inizio = time.time(); sara_agente.mostra_mini_sara()
            self.assertLess(time.time() - inizio, 0.5)
            inizio = time.time(); sara_agente.nascondi_mini_sara()
            self.assertLess(time.time() - inizio, 0.5)
            self.assertIsNone(sara_agente.PROCESSO_MINI_SARA)
            # Fallback: Popen che esplode non solleva e mette cooldown.
            sara_agente.INDIRIZZO_MINI_SARA[0] = "http://127.0.0.1:1/api/mini-sara?token=x"
            sara_agente.MINI_SARA_RIPROVA_DOPO[0] = 0
            vero_popen = sara_agente.subprocess.Popen
            sara_agente.subprocess.Popen = lambda *a, **k: (_ for _ in ()).throw(OSError("guasto"))
            try:
                sara_agente.mostra_mini_sara()
            finally:
                sara_agente.subprocess.Popen = vero_popen
            self.assertIsNone(sara_agente.PROCESSO_MINI_SARA)
            self.assertGreater(sara_agente.MINI_SARA_RIPROVA_DOPO[0], time.time())
        finally:
            sara_agente.PROCESSO_MINI_SARA = originale
            sara_agente.INDIRIZZO_MINI_SARA[0] = indirizzo
            sara_agente.MINI_SARA_RIPROVA_DOPO[0] = riprova
        iss = Path(__file__).with_name("SRE-Setup.iss").read_text(encoding="utf-8")
        self.assertIn('#define AppVersion "0.9.15"', iss)


    def test_097_finestra_app_mai_chrome_silenzioso(self):
        import sara_agente
        self.assertEqual(sara_agente.VERSIONE, "0.9.15")
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        # Regressione 0.9.6: apertura in Chrome con token in URL.
        for atteso in ("webview-pulito-", "_messaggio_errore_finestra",
                       "MAI Chrome silenzioso", "finestra_mostrata",
                       "--mini-sara-overlay*"):
            self.assertIn(atteso, codice)
        # Il ripiego browser resta solo fuori exe (sviluppo).
        self.assertIn("if in_exe():\n                # 0.9.7: MAI Chrome", codice)
        # mostra_finestra_app dichiara se la finestra esiste davvero.
        originale = sara_agente._hwnd_finestra_app
        try:
            sara_agente._hwnd_finestra_app = lambda: 0
            self.assertFalse(sara_agente.mostra_finestra_app())
        finally:
            sara_agente._hwnd_finestra_app = originale
        iss = Path(__file__).with_name("SRE-Setup.iss").read_text(encoding="utf-8")
        self.assertIn('#define AppVersion "0.9.15"', iss)


    def test_098_approvazione_in_mini_sara(self):
        import sara_agente
        self.assertEqual(sara_agente.VERSIONE, "0.9.15")
        mini = Path(__file__).with_name("mini_sara.py").read_text(encoding="utf-8")
        for atteso in ("✓ Approva", "✕ Rifiuta", '"/api/approva"',
                       '"/api/rifiuta"', "finestra_approva", "finestra_rifiuta"):
            self.assertIn(atteso, mini)
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        self.assertIn('"compito_titolo"', codice)

    def test_099_approvazione_solo_mini_sara_senza_aprire_app(self):
        import sara_agente
        self.assertEqual(sara_agente.VERSIONE, "0.9.15")
        codice = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        # La finestra principale si apre solo fuori dal ramo solo_mini.
        self.assertIn("def avvisa_approvazione_in_attesa(solo_mini: bool = False)", codice)
        self.assertIn("if not solo_mini:", codice)
        self.assertIn("solo_mini=self._mini_sara_in_primo_piano()", codice)
        self.assertIn("def mini_sara_attiva()", codice)
        # Clic su Sara resta l'unico modo per aprire S.R.E. da Mini.
        mini = Path(__file__).with_name("mini_sara.py").read_text(encoding="utf-8")
        self.assertIn('"/api/mostra-finestra"', mini)
        self.assertIn("approvi da qui?", mini)
        # Mini dinamica intera figura: respiro, saltellino, anello, hover.
        for atteso in ("saltellino", "respiro",
                       'anim["hover"]', 'anim["premuta"]', "after(40"):
            self.assertIn(atteso, mini)
        originali = {nome: getattr(sara_agente, nome) for nome in
                     ("mini_sara_attiva", "avvisa_approvazione_in_attesa",
                      "sposta_mini_per_approvazione", "mostra_mini_sara",
                      "minimizza_finestra_app")}
        chiamate = []
        try:
            sara_agente.avvisa_approvazione_in_attesa = (
                lambda solo_mini=False: chiamate.append(solo_mini) or True)
            sara_agente.sposta_mini_per_approvazione = (
                lambda: chiamate.append("sposta"))
            sara_agente.mostra_mini_sara = lambda: None
            sara_agente.minimizza_finestra_app = lambda: None
            with tempfile.TemporaryDirectory() as temporanea:
                app = ApplicazioneSRE(Path(temporanea) / "collegamento.json",
                                      lambda *a, **k: {"ok": True},
                                      trasporto_ponte=lambda *a, **k: {"compiti": []})
                app.avvia_sessione_controllo(3, 15, True)
                time.sleep(0.4); chiamate.clear()  # timer di test precedenti
                # Mini attiva: solo fumetto, niente apertura/spostamento.
                sara_agente.mini_sara_attiva = lambda: True
                app._avvisa_approvazione(object())
                time.sleep(0.35)
                self.assertEqual(chiamate, [True])
                self.assertIn("resto solo io", app.stato_mini_sara()["messaggio"])
                # Mini guasta/chiusa: fallback finestra principale.
                chiamate.clear()
                sara_agente.mini_sara_attiva = lambda: False
                app._avvisa_approvazione(object())
                time.sleep(0.35)
                self.assertEqual(chiamate, ["sposta", False])
        finally:
            for nome, funzione in originali.items():
                setattr(sara_agente, nome, funzione)
        iss = Path(__file__).with_name("SRE-Setup.iss").read_text(encoding="utf-8")
        self.assertIn('#define AppVersion "0.9.15"', iss)

    def test_0910_mini_sara_dinamica_intera_figura_senza_occhi(self):
        import sara_agente
        # Correzione prova dal vivo Marco: via gli occhi inquietanti
        # disegnati sopra l'immagine; si muove l'intera figura.
        self.assertEqual(sara_agente.VERSIONE, "0.9.15")
        mini = Path(__file__).with_name("mini_sara.py").read_text(encoding="utf-8")
        for vietato in ("palpebre", "battito occhi", "occhi avatar"):
            self.assertNotIn(vietato, mini)
        for atteso in ("galleggiamento", "ondeggio", "inclinazione",
                       "winfo_pointerx", "saltellino", "dondolio",
                       "FOTOGRAMMI_MINI_SARA",
                       "NESSUN elemento facciale"):
            self.assertIn(atteso, mini)
        # Approvazione solo Mini Sara 0.9.9 resta intatta.
        codice = Path(sara_agente.__file__).read_text(encoding="utf-8")
        self.assertIn("def avvisa_approvazione_in_attesa(solo_mini: bool = False)", codice)
        self.assertIn("if not solo_mini:", codice)
        self.assertIn('"/api/approva"', mini)
        self.assertIn('"/api/rifiuta"', mini)
        iss = (Path(__file__).with_name("SRE-Setup.iss")
               .read_text(encoding="utf-8"))
        self.assertIn('#define AppVersion "0.9.15"', iss)


    def test_0910_fotogrammi_animati_approvati(self):
        from mini_sara_fotogrammi import FOTOGRAMMI_MINI_SARA
        self.assertEqual({k: len(v) for k, v in FOTOGRAMMI_MINI_SARA.items()},
                         {"riposo": 60, "saluta": 16, "lavoro": 21, "finito": 14})
        mini = Path(__file__).with_name("mini_sara.py").read_text(encoding="utf-8")
        for atteso in ("FOTOGRAMMI_MINI_SARA", '"saluta"', '"lavoro"',
                       '"finito"', '"riposo"', "Niente sfondo"):
            self.assertIn(atteso, mini)
        self.assertNotIn("palpebr", mini.lower().split("esegui_overlay")[1])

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
        for atteso in ("Foto schermo per Sara", "solo Livello 3",
                       "mai Cloudflare", "cancellate subito dopo la lettura",
                       "checkFotoSchermo"):
            self.assertIn(atteso, html)

    def test_0912_interruttore_foto_grande_e_stabile(self):
        html = Path(__file__).with_name("interfaccia.html").read_text(encoding="utf-8")
        for atteso in ("interruttore-foto", "width:68px", "height:38px",
                       "let fotoSchermoScelta = false",
                       "checkFoto.checked = fotoSchermoScelta",
                       "fotoSchermoScelta = checkFoto.checked",
                       "const foto = livello === 3 && fotoSchermoScelta",
                       "if(checkFotoVecchio) fotoSchermoScelta = checkFotoVecchio.checked",
                       "if(dati.controllo && dati.controllo.attiva) fotoSchermoScelta = false"):
            self.assertIn(atteso, html)
        # La vecchia casella minuscola nella riga generica non deve tornare.
        self.assertNotIn('el("label", undefined, "voce-riga")', html)
        agente = Path(__file__).with_name("sara_agente.py").read_text(encoding="utf-8")
        self.assertIn('VERSIONE = "0.9.15"', agente)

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
                       "interruttore-aiutante", "Acceso · pronto sul Vapex",
                       "Sara → Telefono ponte → S.R.E. → Ollama locale",
                       "/api/imposta-aiutante-locale", "Ultimo compito",
                       "nessun Livello 3", "STOP blocca tutto subito"):
            self.assertIn(atteso, html)
        codice = Path(sara_agente.__file__).read_text(encoding="utf-8")
        self.assertIn('"/api/imposta-aiutante-locale"', codice)
        self.assertIn('#define AppVersion "0.9.15"',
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
            self.assertEqual(prompts, ["Riassumi: ciao"])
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
            self.assertEqual(prompts, ["Riassumi: ciao"])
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
                 "parametri deve essere un oggetto vuoto"),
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
            self.assertEqual(prompts, ["Riassumi: ciao"])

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
        self.assertEqual(sara_agente.VERSIONE, "0.9.15")
        with tempfile.TemporaryDirectory() as temporanea:
            percorso = Path(temporanea) / "collegamento.json"
            app = ApplicazioneSRE(percorso_stato=percorso)
            self.assertTrue(
                app.istantanea()["aiutante_locale"]["mostra_dialogo"])
            app.imposta_mostra_dialogo_aiutante(False)
            app2 = ApplicazioneSRE(percorso_stato=percorso)
            self.assertFalse(
                app2.istantanea()["aiutante_locale"]["mostra_dialogo"])
            with self.assertRaises(ValueError):
                app2.imposta_mostra_dialogo_aiutante("si")
        html = Path(__file__).with_name("interfaccia.html").read_text(
            encoding="utf-8")
        for atteso in ("Mostra finestra dialogo", "checkDialogoAiutante",
                       "interruttore-dialogo",
                       "aiutante.mostra_dialogo !== false",
                       "/api/imposta-dialogo-aiutante",
                       "Spegnila per i compiti privati"):
            self.assertIn(atteso, html)
        modulo = Path(__file__).with_name(
            "dialogo_aiutante.py").read_text(encoding="utf-8")
        for atteso in ("Aiutante locale — dialogo Sara",
                       "Sara assegna il compito:",
                       "Aiutante sta pensando…", "Aiutante risponde:",
                       "Compito completato. Risultato inviato a Sara.",
                       "Puoi chiudere questa finestra quando vuoi.",
                       "C:\\\\S.R.E.> ", 'wrap="word"',
                       'testo.config(state="disabled")',
                       "/api/dialogo-aiutante",
                       "/api/dialogo-aiutante-chiusa"):
            self.assertIn(atteso, modulo)
        self.assertIn('"dialogo_aiutante"',
                      Path(__file__).with_name("SRE.spec")
                      .read_text(encoding="utf-8"))
        self.assertIn('#define AppVersion "0.9.15"',
                      Path(__file__).with_name("SRE-Setup.iss")
                      .read_text(encoding="utf-8"))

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
            self.assertEqual(len(aperture), 1)
            # Chiusura durante compito: finish non riapre.
            app.segna_dialogo_aiutante_chiusa(stato["seq"])
            rilascia.set(); app._filo_aiutante.join(2)
            stato = app.stato_dialogo_aiutante()
            self.assertEqual(stato["stato"], "completato")
            self.assertEqual(stato["risposta"], risposta_segreta)
            self.assertEqual(len(aperture), 1)
            self.assertEqual(risultati[-1]["stato"], "completato")
            # Prompt/risposta solo memoria: non persistiti né in snapshot.
            salvato = percorso.read_text(encoding="utf-8")
            self.assertNotIn(prompt_segreto, salvato)
            self.assertNotIn(risposta_segreta, salvato)
            self.assertNotIn(prompt_segreto, json.dumps(app.istantanea()))
            self.assertNotIn(risposta_segreta, json.dumps(app.istantanea()))
            self.assertFalse(any(prompt_segreto in r or risposta_segreta in r
                                 for r in app.controllo.registro))
            # Nuovo compito riapre/aggiorna.
            iniziato.clear(); rilascia.clear()
            app._compito_remoto(self._compito_aiutante(
                "dialogo-secondo", "Secondo prompt"), sorgente="ponte")
            self.assertTrue(iniziato.wait(2))
            self.assertEqual(len(aperture), 2)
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
            self.assertEqual(len(aperture), 1)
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
        # Launcher: argv separato, riuso processo vivo, failure non solleva.
        vecchio_processo = sara_agente.PROCESSO_DIALOGO_AIUTANTE
        vecchio_indirizzo = sara_agente.INDIRIZZO_DIALOGO_AIUTANTE[0]
        try:
            sara_agente.PROCESSO_DIALOGO_AIUTANTE = None
            sara_agente.INDIRIZZO_DIALOGO_AIUTANTE[0] = (
                "http://127.0.0.1:1234/api/dialogo-aiutante?token=x")
            processo = unittest.mock.Mock()
            processo.poll.return_value = None
            with unittest.mock.patch.object(
                    sara_agente.subprocess, "Popen",
                    return_value=processo) as popen:
                self.assertTrue(sara_agente.mostra_dialogo_aiutante())
                comando = popen.call_args.args[0]
                self.assertIn("--dialogo-aiutante", comando)
                self.assertEqual(comando[-1],
                                 sara_agente.INDIRIZZO_DIALOGO_AIUTANTE[0])
                self.assertTrue(sara_agente.mostra_dialogo_aiutante())
                self.assertEqual(popen.call_count, 1)
            sara_agente.PROCESSO_DIALOGO_AIUTANTE = None
            with unittest.mock.patch.object(
                    sara_agente.subprocess, "Popen",
                    side_effect=OSError("niente finestra")):
                self.assertFalse(sara_agente.mostra_dialogo_aiutante())
        finally:
            sara_agente.PROCESSO_DIALOGO_AIUTANTE = vecchio_processo
            sara_agente.INDIRIZZO_DIALOGO_AIUTANTE[0] = vecchio_indirizzo



if __name__ == "__main__":
    unittest.main()
