# S.R.E. 0.9.17 Windows 98 — prova, Aggiorna e rollback

Stato al 2026-12-27: implementata e verificata localmente nell'ambiente
Sara. **Non pubblicata, non installata sul Vapex e non caricata su
GitHub.** Pubblicazione e prova reale richiedono verifica della Sara
coordinatrice e approvazione di Marco.

## Cosa deve vedere Marco

- Una sola finestra minimal Windows 98 su desktop verde acqua.
- Stato, Ponte Tailscale, Ollama, Livello 3 con timer, voce
  **Ctrl+Alt+S**, pulsante **Aggiorna** e **STOP** sempre visibile.
- CMD sinistro **Controllo**: azioni, errori, rischio e approvazioni.
  Pulsanti grandi **Y · Approva** / **N · Nega** e tasti Y/N collegati
  alle approvazioni vere. Nessuna risposta = nessuna azione.
- CMD destro **Sara ↔ IA locali**: richiesta di Sara, profilo
  veloce/profondo, massimo 3 skill selezionate, pacchetto Graphify,
  risposta e verifica.
- Nessuna Mini Sara e nessuna finestra dialogo separata.
- Foto schermo solo con Livello 3 e solo via Telefono ponte Tailscale.

## Squadra Locale

- Indice sicuro delle 37 skill personalizzate in `skill_index.json`.
- Selettore deterministico: massimo 3 skill pertinenti per compito.
- `graphify_index.json` contiene una copia compatta e sanificata della
  mappa S.R.E.; a ogni compito passano solo nodi/file pertinenti, con
  limiti di quantità e caratteri. Segreti, token, password, chiavi e
  percorsi assoluti vengono esclusi.
- L'envelope Ponte resta compatibile; il risultato aggiunge solo
  metadati `skill`, `graphify` e `verifica`.
- Ollama resta solo su `127.0.0.1:11434`; profili e allowlist invariati.

## Prova del 2026-12-28, dopo pubblicazione approvata

1. Sul Vapex aprire S.R.E. e premere **Aggiorna** solo quando Sara
   coordinatrice conferma che la Release 0.9.17 è pronta e verificata.
2. Verificare versione 0.9.17, pagina Windows 98, due CMD e STOP.
3. Proporre un'azione innocua e non rispondere: non deve partire.
4. Riproporla e premere **N**: deve essere negata.
5. Riproporla e premere **Y**: deve partire una sola volta.
6. Provare comando scritto/voce Ctrl+Alt+S senza azioni rischiose.
7. Accendere Aiutante locale solo per un compito di prova Sara via
   Ponte; controllare CMD destro, skill massimo 3, Graphify e verifica.
8. Provare Livello 3 breve senza foto schermo; poi chiudere la sessione.
9. Premere **STOP** e verificare blocco; riattivare solo se Marco vuole.
10. Solo dopo, valutare foto schermo Livello 3 via Ponte.

## Rollback

- Se la 0.9.17 pubblicata/installata crea problemi, usare
  **Rollback versione precedente** nella sezione Aggiornamenti e
  riavviare S.R.E.; verificare che torni la 0.9.16.
- Prima della pubblicazione, il backup locale verificato della 0.9.16 è
  `~/workspace/projects/sara-agente-locale-backup-0.9.16-2026-12-27`
  nell'ambiente Sara (esclusi solo `__pycache__` e `graphify-out`).
- Non cancellare configurazioni, token Ponte o dati utente durante il
  rollback: non sono parte del pacchetto programma.

## Limiti onesti

- In ambiente Linux: suite completa **55 test superati**, controlli
  statici HTML/JS, `--prova-avvio` riuscito e pacchetto sorgente di
  prova verificato con updater in cartella temporanea. Rendering
  Chromium locale bloccato dalla policy dell'ambiente; non è stato
  creato né provato un EXE Windows.
- La build Windows va fatta su GitHub Actions `windows-latest` o sul
  Vapex, con test e verifica hash prima della Release. I workflow
  locali `.github/workflows/main.yml` e `build-exe.yml` sono stati
  aggiornati per indici Squadra e rimozione sfondo: prima di pubblicare
  la coordinatrice deve verificare come caricarli, perché
  l'integrazione GitHub potrebbe richiedere incolla manuale di Marco.
- La verifica della risposta locale è deterministica (vuota/troncata/
  possibile riferimento sensibile); il giudizio semantico resta a Sara.
- Nomi interni storici `mini_sara`/`dialogo_aiutante` restano solo per
  compatibilità endpoint e rollback: non avviano finestre.
