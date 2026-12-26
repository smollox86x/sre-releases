# S.R.E. 0.9.15 — vera app Windows .exe onedir

0.9.15: finestra dialogo Aiutante locale tipo CMD in processo separato sola lettura: si apre a ogni compito accettato, mostra prompt completo, pensando, risposta completa o errore/STOP, resta aperta finché Marco la chiude; interruttore Permessi Mostra finestra dialogo default acceso/persistente per compiti privati; stato solo memoria, endpoint loopback token, nessun log/persistenza prompt-risposta. 0.9.14: compatibilità envelope reale Telefono ponte per Aiutante locale: Sara invia anche testo obbligatorio (può essere il titolo, S.R.E. lo ignora e usa solo prompt); S.R.E. accetta i campi tecnici del Ponte solo inerti (azioni vuote, screenshot false, destinatario vapex, parametri vuoti, completato false) e rifiuta model/modello/url/tool/file/percorso e ogni altro extra. Protezioni 0.9.13 invariate. 0.9.13: Aiutante locale in Permessi (interruttore grande persistente, default spento): Sara assegna compiti solo via Telefono ponte/Tailscale, mai Cloudflare, senza approvazione per compito e senza Livello 3; S.R.E. chiama solo Ollama su 127.0.0.1:11434 con modello fisso aiutante-sara, STOP/spento rifiutano alla sorgente e bloccano la consegna. 0.9.12: correzione interruttore foto schermo segnalata da Marco (minuscolo e si toglieva subito): interruttore grande 68x38 nella stessa interfaccia, scelta conservata durante il polling che ridisegna il cassetto, azzerata a sessione avviata per richiedere un si esplicito a ogni nuova sessione. 0.9.11: autorizzazione foto schermo (interruttore in Controllo completo, interfaccia precedente invariata): solo Livello 3, solo via Telefono ponte Tailscale mai Cloudflare, foto prima/dopo ogni piano solo in memoria, Ponte 0.1.1 le cancella subito dopo la prima lettura di Sara, STOP/chiusura revocano. Senza interruttore nessuna foto, anche se il piano la chiede. 0.9.10: Mini Sara si muove con tutta la figura (galleggiamento/respiro visibile, ondeggio, inclinazione dolce verso il mouse, saltellino di saluto/fine compito, anello pulsante e scintille), senza occhi o elementi facciali disegnati sopra l'immagine vera. 0.9.9: con Mini Sara attiva l'approvazione resta solo nel suo fumetto Approva/Rifiuta: la finestra principale non si apre né viene portata davanti (solo suono e lampeggio discreto in taskbar; clic su Sara la apre se Marco vuole); Mini Sara dinamica: respiro/galleggiamento, saluto/saltellino a comparsa e fine compito, anello pulsante al lavoro, reazione hover/clic, senza rubare fuoco; senza Mini attiva fallback finestra principale davanti. 0.9.8: approvazioni direttamente in Mini Sara (pulsanti Approva/Rifiuta nel fumetto, stessa decisione sicura della finestra principale, che resta disponibile). 0.9.7 correzione avvio: finestra app pywebview prioritaria con retry profilo WebView2 pulito, niente ripiego silenzioso in Chrome con token in URL (messaggio chiaro e log se WebView2 fallisce), processo residuo senza finestra sostituito al clic icona, helper aggiornamento ignora overlay Mini Sara e verifica riapertura. 0.9.6: Mini Sara vera a corpo intero (avatar Sara in chat, incorporato in base64 in mini_sara.py, niente binari GitHub). Attivando Livello 3, S.R.E. si riduce a icona e Mini Sara resta sempre in primo piano in basso a destra, trascinabile, con fumetto in tempo reale su azioni reali, approvazioni, STOP, errori e timer; clic su di lei riapre S.R.E., STOP rosso sull'overlay, scadenza/STOP nascondono Mini e riaprono S.R.E. Durante un'approvazione si sposta a sinistra per non coprire Approva/Rifiuta. 0.9.6 correzione blocco: Mini Sara vive in processo separato nativo (niente seconda finestra WebView2 nel processo GUI, causa del "not responding" 0.9.5); se overlay fallisce S.R.E. continua senza Mini, aggiornamenti fumetto asincroni con coalescing, minimizza/mostra con ShowWindowAsync.

0.9.4: interfaccia HUD uguale all anteprima approvata da Marco (barra superiore con orologio, sidebar MODULI, nucleo con S luminosa e anelli ambra/ciano, frase grande, onda a barre, pannelli inclinati compito/attivita vera, barra inferiore sempre visibile CPU/RAM/disco veri + Telefono ponte + STOP grande, parallasse e scia luminosa al mouse). Funzioni, permessi, approvazioni, Ponte, Cloudflare e updater invariati.

0.9.2: schermata approvazione gia disegnata in primo piano (ridisegno WebView2 forzato, niente minimizza/riapri), poll Telefono ponte da 5 a 2 secondi per comandi piu rapidi (Cloudflare invariato a 15 s, nessun consumo KV in piu). 0.9.1: updater con riapertura esplicita dopo installazione e ripiego diretto se l helper muore subito; suono e finestra in primo piano quando S.R.E. aspetta approvazione; scrittura testi lunghi a blocchi affidabile. Per questa versione Marco installa manualmente da SRE-Setup.exe scaricato dalla Release.

Marco ha chiesto un `.exe` perché ZIP/VBS/HTML nel browser è confusionario.

## Cosa cambia per Marco

- Scarica **SRE-Setup.exe** una volta, doppio clic, avanti: icona **S.R.E.** sul desktop.
- Doppio clic sull'icona: si apre la **finestra S.R.E.** (WebView2, motore di Edge già in Windows 11). Niente browser, niente schede, niente finestra nera, niente Python da installare.
- Stesse funzioni sicure 0.6.3: stato PC, cartella autorizzata, programmi consentiti, screenshot con doppia approvazione, compito Sara con Approva/Rifiuta, STOP, **Chiudi S.R.E.**, accoppiamento invariato (segreto resta sul Vapex).
- Aggiornamenti: da GitHub Releases, pacchetto `SRE-Setup.exe`: S.R.E. lo scarica solo col clic **Aggiorna**, verifica SHA-256 e al riavvio l'installer silenzioso aggiorna e riapre S.R.E. da sola. Dalla 0.7.4: **Permessi → Aggiorna**, poi si apre l'installer 0.7.5 una volta sola (Avanti → Installa → Fine); se compare il vecchio avviso cartella temporanea, premi **OK**: dalla 0.7.5 onedir non torna più.
- **Voce:** riconoscimento Windows nativo italiano (System.Speech) isolato in PowerShell STA: se microfono o riconoscitore mancano, errore in italiano nel Registro e **S.R.E. resta aperta**; resta sempre il campo scritto.
- **Firma:** niente firma commerciale (costa centinaia di euro/anno): SmartScreen può avvisare al primo download con "Ulteriori informazioni → Esegui comunque". Non disattivare SmartScreen in generale.

## Perché PyInstaller + pywebview (e non Tauri/Electron)

- Stesso motore Python già provato e testato: nessuna riscrittura delle protezioni.
- Tauri = riscrivere tutto in Rust; Electron = riscrivere in JavaScript e ~150 MB. Entrambi perderebbero le prove già fatte sul Vapex.
- PyInstaller **onedir**: `SRE.exe` + cartella `_internal` stabile installata da Inno Setup; pywebview usa WebView2 di sistema. Niente onefile: l'estrazione temporanea `_MEI...` causava "Failed to remove temporary directory" alla chiusura/riavvio.

## Dove si costruisce l'.exe (qui non si può)

L'ambiente di Sara è Linux: PyInstaller **non** può creare un .exe Windows da Linux. Due strade:

1. **GitHub Actions (consigliata):** repo pubblico `sre-releases` = minuti gratuiti; il workflow `main.yml` costruisce su `windows-latest`, fa i test, crea `SRE.exe`, `SRE-Setup.exe` e `manifest.json` con hash, e li mette nella Release. Nessun `upload-artifact`, quindi **non consuma lo spazio artefatti al 90%**. Serve una volta sola: codice sorgente nel repo (nessun segreto: il segreto di accoppiamento nasce e resta sul Vapex; lo ZIP pubblico già lo contiene in forma .py) e file workflow incollato da Marco dal browser, perché l'integrazione GitHub di Sara non può caricare workflow.
2. **Locale sul Vapex:** doppio clic `build-exe.bat` (scarica PyInstaller+pywebview una volta, Python già presente). Utile per la prima prova immediata, scomodo a ogni versione.

## File nuovi

- `SRE.spec` — ricetta PyInstaller onedir (icona, niente console, niente _MEI).
- `requirements-build.txt`, `build-exe.bat` — build locale Vapex.
- `SRE-Setup.iss` — installer Inno Setup (icona desktop, disinstallazione, senza diritti amministratore).
- `.github/workflows/main.yml` — build automatica a ogni nuova versione su `main`.

## Prova sul Vapex (checklist)

1. Installa `SRE-Setup.exe`, apri dall'icona: finestra propria v0.7.5, grafica approvata.
2. Stato PC, aggiungi programma consentito e aprilo, screenshot locale → Invia a Sara.
3. Nodo Voce: verifica riconoscimento e risposte vocali in WebView2.
4. Chiudi S.R.E. e riapri dall'icona; seconda apertura non duplica.
5. Aggiornamento di prova alla versione successiva da Permessi → Aggiorna → Riavvia.
