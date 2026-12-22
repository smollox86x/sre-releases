# S.R.E. 0.7.0 — vera app Windows .exe

Marco ha chiesto un `.exe` perché ZIP/VBS/HTML nel browser è confusionario.

## Cosa cambia per Marco

- Scarica **SRE-Setup.exe** una volta, doppio clic, avanti: icona **S.R.E.** sul desktop.
- Doppio clic sull'icona: si apre la **finestra S.R.E.** (WebView2, motore di Edge già in Windows 11). Niente browser, niente schede, niente finestra nera, niente Python da installare.
- Stesse funzioni sicure 0.6.3: stato PC, cartella autorizzata, programmi consentiti, screenshot con doppia approvazione, compito Sara con Approva/Rifiuta, STOP, **Chiudi S.R.E.**, accoppiamento invariato (segreto resta sul Vapex).
- Aggiornamenti: come ora da GitHub Releases, ma il pacchetto è il nuovo `SRE.exe`: S.R.E. lo scarica solo col clic **Aggiorna**, verifica SHA-256, al riavvio si sostituisce da sola e tiene `SRE-precedente.exe` per tornare indietro.
- **Voce:** nella finestra WebView2 il riconoscimento vocale del browser potrebbe non esserci (in Chrome c'era). Se manca, S.R.E. lo dice e resta il campo scritto; risposte vocali da verificare sul Vapex. È il punto da provare per primo; in caso, fase 2 = riconoscimento vocale Windows nativo.
- **Firma:** niente firma commerciale (costa centinaia di euro/anno): SmartScreen può avvisare al primo download con "Ulteriori informazioni → Esegui comunque". Non disattivare SmartScreen in generale.

## Perché PyInstaller + pywebview (e non Tauri/Electron)

- Stesso motore Python già provato e testato: nessuna riscrittura delle protezioni.
- Tauri = riscrivere tutto in Rust; Electron = riscrivere in JavaScript e ~150 MB. Entrambi perderebbero le prove già fatte sul Vapex.
- PyInstaller impacchetta Python+interfaccia+sfondo in un solo `SRE.exe` (~30-50 MB stimati); pywebview usa WebView2 di sistema, niente Chromium extra.

## Dove si costruisce l'.exe (qui non si può)

L'ambiente di Sara è Linux: PyInstaller **non** può creare un .exe Windows da Linux. Due strade:

1. **GitHub Actions (consigliata):** repo pubblico `sre-releases` = minuti gratuiti; il workflow `build-exe.yml` costruisce su `windows-latest`, fa i test, crea `SRE.exe`, `SRE-Setup.exe` e `manifest.json` con hash, e li mette nella Release. Nessun `upload-artifact`, quindi **non consuma lo spazio artefatti al 90%**. Serve una volta sola: codice sorgente nel repo (nessun segreto: il segreto di accoppiamento nasce e resta sul Vapex; lo ZIP pubblico già lo contiene in forma .py) e file workflow incollato da Marco dal browser, perché l'integrazione GitHub di Sara non può caricare workflow.
2. **Locale sul Vapex:** doppio clic `build-exe.bat` (scarica PyInstaller+pywebview una volta, Python già presente). Utile per la prima prova immediata, scomodo a ogni versione.

## File nuovi

- `SRE.spec` — ricetta PyInstaller (un file, icona, niente console).
- `requirements-build.txt`, `build-exe.bat` — build locale Vapex.
- `SRE-Setup.iss` — installer Inno Setup (icona desktop, disinstallazione, senza diritti amministratore).
- `.github/workflows/build-exe.yml` — build automatica a ogni tag `v*`.

## Prova sul Vapex (checklist)

1. Installa `SRE-Setup.exe`, apri dall'icona: finestra propria v0.7.0, grafica approvata.
2. Stato PC, aggiungi programma consentito e aprilo, screenshot locale → Invia a Sara.
3. Nodo Voce: verifica riconoscimento e risposte vocali in WebView2.
4. Chiudi S.R.E. e riapri dall'icona; seconda apertura non duplica.
5. Aggiornamento di prova alla versione successiva da Permessi → Aggiorna → Riavvia.
