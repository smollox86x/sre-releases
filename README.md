# S.R.E. — Sara Radiance Entity

Agente locale Sara per il PC Windows di Marco.

> **Una luce che collega, non comanda.**

**Versione:** 0.9.17 (app Windows .exe, vedi README-EXE.md)  
**Stato:** v0.5 collegamento Sara provato sul Vapex. La v0.6 è un'app installabile una tantum con icona desktop, avvio senza finestra nera, aggiornamenti approvati da Marco con backup/rollback, programmi consentiti e screenshot con doppia approvazione.

## Aiutante locale e Squadra Locale v0.9.17

Nella pagina Windows 98, sezione **Aiutante locale e Squadra Locale**, c'è un interruttore persistente. È **spento di default**: finché Marco non lo accende, nessun
compito per l'aiutante viene accettato. L'interruttore acceso è il consenso,
quindi non serve una approvazione separata per ogni compito e non serve il
Livello 3. **STOP** blocca tutto subito; riattivando S.R.E. l'interruttore
resta come lo ha lasciato Marco.

Percorso consentito: **Sara → Telefono ponte → S.R.E. → Ollama locale**.
I compiti `aiutante_locale` sono accettati **solo dal Telefono ponte**
(Tailscale), mai da Cloudflare. S.R.E. chiama solo
`http://127.0.0.1:11434/api/generate`, con `stream: false`, timeout
180 secondi, prompt massimo 8000 caratteri e risposta massima 12000
caratteri. Sara sceglie solo il profilo in `parametri`: `veloce`
(modello locale `aiutante-sara`, anche se `parametri` manca) oppure
`profondo` (nome Ollama configurato da Marco nella stessa sezione, default
`aiutante-sara-profondo`). Sara non puo inviare un nome modello libero:
S.R.E. risolve il profilo nella propria allowlist locale. Il modello
non riceve accesso a file, rete, shell o strumenti da S.R.E.

Formato compito esatto che Sara invia al Ponte attuale:

```json
{
  "id": "aiutante-123456",
  "tipo": "aiutante_locale",
  "scade_il": "2026-12-26T10:00:00+01:00",
  "titolo": "Riassumi questo testo",
  "testo": "Riassumi questo testo",
  "prompt": "Riassumi in tre punti: ...",
  "parametri": {"profilo": "veloce"}
}
```

`id`, `tipo`, `scade_il`, `testo` e `prompt` sono obbligatori per il Ponte
attuale, che rifiuta compiti senza `azioni` non vuote oppure `testo` non
vuoto; `testo` può essere uguale al titolo. `titolo` è facoltativo per
S.R.E. (massimo 120 caratteri) e la scadenza deve essere entro 15 minuti.
S.R.E. usa solo `prompt`: `testo` è compatibilità col Ponte e viene ignorato.

Quando il Ponte ripassa il compito al Vapex aggiunge il suo envelope
(`azioni`, `screenshot_verifica`, `destinatario`, `parametri`, `screenshot`,
`creatoIl`, `scadenzaIl`, `consegnatoIl`, `completato`). Dalla 0.9.14 S.R.E.
lo accetta solo inerte: `azioni` lista vuota, `screenshot_verifica` e
`screenshot` false, `destinatario` `vapex`, `parametri` vuoto oppure solo
`{"profilo": "veloce"|"profondo"}`,
`testo` stringa massimo 500 caratteri, tempi numero o null e `completato`
false. Qualsiasi altro extra — per esempio `model`, `modello`, `url`,
`tool`, `tools`, `file` o `percorso` — viene rifiutato. In caso di
successo il risultato torna al Ponte con stato `completato` e risultato
`{"risposta": "...", "profilo": "veloce", "modello": "aiutante-sara",
"troncata": false, "skill": [...], "graphify": {"file": [...],
"nodi": [...]}, "verifica": {...}}`. I metadati aggiuntivi sono
compatibili e non contengono segreti.
Interruttore spento, STOP, sorgente Cloudflare, formato non valido, Ollama
spento o modello assente producono un errore chiaro alla stessa sorgente,
senza chiamare Ollama quando il rifiuto è preventivo.

Dalla 0.9.17 non vengono avviate Mini Sara né una finestra dialogo
separata. La pagina unica Windows 98 mostra due CMD fissi:
**Controllo** per azioni, errori, rischio e approvazioni Y/N, e
**Sara ↔ IA locali** per richiesta, profilo, massimo 3 skill pertinenti
delle 37 personalizzate, pacchetto Graphify sanificato, risposta e
verifica deterministica. L'interruttore **Mostra dialogo nel CMD destro**
è acceso di default e persistente: spegnendolo richiesta e risposta
restano nascoste ma il compito funziona. Prompt e risposta restano solo
in memoria; nessun log o persistenza.
## Correzione v0.6.3
- L'installer chiude la S.R.E. precedente ancora accesa in background: senza, la nuova apertura riusava la vecchia sessione (es. restava la 0.6.1). Aggiunto pulsante **Chiudi S.R.E.** e chiusura automatica della versione diversa all'avvio.

## Correzione v0.6.2
- L'anteprima screenshot mostra sempre **Invia screenshot a Sara**, **Scarta screenshot** e **Chiudi anteprima**, sia per cattura locale sia per compito richiesto da Sara. L'invio parte solo con la seconda approvazione separata.

## Correzione v0.6.1
- L'anteprima screenshot si apre automaticamente a tutto schermo appena catturata. Nella v0.6 era sepolta in fondo al cassetto Permessi e poteva non vedersi.

## Cosa cambia nella v0.6

- **Installazione una tantum:** esegui `Installa-SRE.vbs` una sola volta. S.R.E. viene copiata in `%LOCALAPPDATA%\Programs\SRE`, crea l'icona **S.R.E. - Sara Radiance Entity** sul desktop e da allora si avvia da lì, senza BAT e senza finestra nera (Python `pythonw`, interfaccia nel browser solo su `127.0.0.1`).
- **Aggiornamenti senza scaricare ogni volta:** all'avvio S.R.E. controlla solo il manifest su GitHub Releases (`smollox86x/sre-releases`, repo pubblico senza segreti, niente Actions); Cloudflare resta solo postino compiti. Se c'è una versione nuova compare l'avviso in Permessi: **nessun aggiornamento silenzioso**. Premi **Aggiorna** solo se vuoi; S.R.E. scarica il pacchetto, verifica **SHA-256**, installa la nuova versione accanto alla precedente, conserva backup e chiede il riavvio. Se la nuova versione non parte, il launcher torna automaticamente alla precedente; in Permessi c'è anche **Torna alla versione precedente**.
- **Programmi consentiti:** in Permessi aggiungi tu i programmi (.exe/.lnk, per esempio Arduino, Chrome, Blocco note). Localmente, a voce («apri Arduino») o su proposta di Sara, l'avvio richiede sempre **Approva**. Sara riceve solo nomi/identificativi dell'elenco consentito, mai percorsi liberi; nessun argomento e nessun comando shell.
- **Screenshot:** prima approvazione = cattura e anteprima solo locale. Se lo ha chiesto Sara, l'invio richiede una **seconda approvazione separata** dopo aver visto l'anteprima; puoi scartarlo. Immagine PNG ridimensionata, in memoria, risultato Cloudflare con scadenza breve (1 ora).
- **Limite firma/SmartScreen onesto:** S.R.E. non ha una firma digitale commerciale Windows, quindi SmartScreen può avvisare al primo avvio di file scaricati (VBS/ZIP). L'icona e l'aggiornamento con hash riducono i passaggi, ma non equivalgono a un installer firmato Microsoft Store. Scarica solo pacchetti ricevuti da Sara e non disattivare SmartScreen in generale.

## Cosa cambiava nella v0.5

- **Collegamento a Sara:** S.R.E. fa solo richieste in uscita HTTPS verso `cimice-cloud.macanitho.workers.dev`; nessuna porta aperta sul Vapex.
- **Accoppiamento:** in **Permessi** premi **Genera codice accoppiamento**. Il codice monouso di 8 cifre nasce sul Vapex, vale 10 minuti e lo dici a Sara in chat. Il segreto lungo del dispositivo nasce e resta sul Vapex in `%LOCALAPPDATA%\SaraAgenteLocale\collegamento.json`; nel pacchetto ZIP non c'è nessun segreto e in chat non va mai incollato.
- **Compiti consentiti da Sara:** `stato_pc`, `elenco_cartella`, `apri_programma` (solo elenco consentito) e `screenshot` (doppia approvazione). Per la cartella, prima scegli in Permessi la **cartella autorizzata per Sara**: Sara non può indicare percorsi liberi.
- Ogni compito Sara scade entro pochi minuti, compare in **Compito in attesa** e parte solo dopo **Approva** locale o comando vocale «approva». **Rifiuta** e **STOP** locali vincono sempre; esito e risultato tornano a Sara.
- Registro locale completo di accoppiamento, compiti, approvazioni, rifiuti e STOP.

## Cosa cambiava nella v0.4

- **Voce push-to-talk:** tocca il nodo **Voce** o **Parla ora**, consenti il microfono se il browser lo chiede e di' una sola frase in italiano. Il testo riconosciuto viene mostrato a schermo.
- Comandi vocali: «controlla il PC», «scegli cartella», «approva», «rifiuta», «stop» / «ferma tutto», «riattiva». Ogni compito resta in attesa finché non dici o tocchi **Approva**; **STOP** vocale è immediato.
- Risposte vocali italiane con la sintesi del browser, voce femminile se disponibile. Non è la voce Sara di Muse. Puoi disattivarle con l'interruttore **Risposte vocali**.
- Se il browser non supporta il riconoscimento o neghi il microfono, S.R.E. spiega il problema in italiano e offre il campo per scrivere lo stesso comando.
- L'interfaccia è costruita **sull'immagine calda approvata** (`sfondo-sre.jpg`, inclusa nel pacchetto, nessuna risorsa esterna): luce ambrata centrale, nodi collegati, Cimice e tramonto come nell'anteprima scelta da Marco.
- Sopra l'immagine ci sono **zone interattive reali**: nodi **PC / File / Voce / Permessi / Registro**, nodo **Compito in attesa**, schede superiori, pannello compito con **Approva/Rifiuta**, stato del sistema, ultimo evento e pulsante **STOP** normale.
- I valori disegnati nell'anteprima (compito di esempio, percentuali, data e ora) **non sono dati veri**: sono coperti dai pannelli reali sovrapposti, che mostrano compito vero, stato PC vero, registro vero e stato reale dell'agente. Una nota in basso lo dichiara: «Immagine approvata come base · valori e controlli sovrapposti sono reali».
- I nodi aprono un cassetto con i dettagli veri: stato PC completo, elenco cartella in sola lettura, permessi, registro; il nodo Voce avvia l'ascolto push-to-talk di una sola frase.
- Layout 16:9 responsive: il palcoscenico mantiene le proporzioni dell'immagine a qualsiasi finestra, i testi vanno a capo o scorrono nei pannelli invece di tagliarsi.
- Correzione v0.3.1, mantenuta:  il nodo **Compito in attesa** non eredita più le dimensioni del pannello destro, tutti i nodi hanno misure coerenti con l'anteprima e non si sovrappongono; schede superiori, barra di stato e pannelli reali sono allineati sopra le corrispondenti zone dell'immagine, con coperture opache per titolo, orario e valori di esempio residui.
- Si apre nel browser predefinito, ma **solo su questo PC**: server esclusivamente su `127.0.0.1` con token casuale di sessione, anche per l'immagine di sfondo. Nessun altro dispositivo della rete può raggiungerla.
- Nessuna installazione extra oltre Python già installato: solo libreria standard, nessun pacchetto da scaricare.

## Cosa fa

- Legge informazioni di base del PC: sistema, computer, processore, nuclei logici, memoria disponibile su Windows, spazio disco e versione Python.
- Permette di scegliere **una cartella** con il selettore di Windows e, solo dopo approvazione, ne elenca il primo livello: nome, tipo, dimensione dei file e data di modifica.
- Mostra il compito in attesa con pulsanti **Approva** e **Rifiuta**.
- Tiene un registro locale delle azioni e mostra l'ultimo evento reale.
- Pulsante **STOP**: annulla il compito in attesa e blocca nuove azioni finché Marco non riattiva manualmente.

## Limiti onesti e protezioni

- **Azioni limitate:** non modifica, sposta, rinomina o cancella file dell'utente; apre solo programmi consentiti approvati e cattura screenshot solo approvati.
- **Rete limitata:** interfaccia solo `127.0.0.1` con token di sessione; in uscita solo HTTPS verso il Worker fisso `cimice-cloud` per accoppiamento/compiti/risultati e verso GitHub Releases per aggiornamenti approvati. Nessuna porta in ascolto sulla rete di casa.
- **Nessun comando shell libero:** niente PowerShell/Prompt/argomenti; apertura programmi solo .exe/.lnk scelti da Marco e approvati.
- **Nessuna installazione automatica.**
- **Microfono solo push-to-talk:** si apre solo dopo il clic sul nodo Voce o su «Parla ora», per una sola frase; mai ascolto continuo. S.R.E. non registra e non salva audio.
- **Privacy del riconoscimento:** il riconoscimento vocale integrato nel browser può inviare l'audio a un servizio del browser per trascriverlo. Il backend S.R.E. resta solo su `127.0.0.1` e non fa rete esterna, ma la trascrizione del browser non è garantita locale.
- Elenco cartella limitato ai primi **500 elementi** e al primo livello; non apre i file e non segue i collegamenti.
- Scritture previste: registro/collegamento in `%LOCALAPPDATA%\SaraAgenteLocale`, installazione/aggiornamenti in `%LOCALAPPDATA%\Programs\SRE` solo dopo installazione o clic Aggiorna.
- L'immagine di base è quella approvata, ma i pannelli reali sopra sono volutamente leggibili e leggermente diversi dal disegno: è il prezzo per mostrare dati veri invece di valori di esempio. Su finestre molto piccole o verticali i pannelli laterali si riducono e alcuni testi secondari si nascondono, senza tagliarsi.

## Installazione una tantum sul Vapex

1. Scaricare `SRE-Sara-Radiance-Entity-0.6.3.zip` e scompattarlo.
2. Fare doppio clic su `Installa-SRE.vbs` e confermare. Se SmartScreen avvisa perché il file è scaricato e non firmato commercialmente, verifica che il pacchetto venga da Sara prima di continuare.
3. L'installer copia S.R.E. in `%LOCALAPPDATA%\Programs\SRE`, crea l'icona desktop e avvia S.R.E. senza finestra nera.
4. Da ora in poi usa solo l'icona desktop. `Avvia-SRE.bat` resta solo come ripiego tecnico, non serve nell'uso normale.
5. Aggiornamenti futuri: quando compare l'avviso, apri **Permessi → Aggiorna**, poi **Riavvia S.R.E. ora**. La versione precedente resta salvata per rollback.

## Prima prova consigliata

1. Aprire S.R.E. in **Chrome o Edge** per la voce. Toccare il nodo **Voce**, consentire il microfono e dire «controlla il PC»: deve comparire la trascrizione e il compito in attesa.
2. Dire «approva»: compito completato e risposta vocale italiana. Ripetere proponendo e dicendo «rifiuta».
3. Dire «scegli cartella», scegliere una cartella non delicata e approvare a voce.
4. Proporre un compito e dire «stop»: blocco immediato. Dire «riattiva» per continuare.
5. Verificare che la grafica sia quella approvata e che compito, stato sistema e ultimo evento siano quelli veri del Vapex.
6. Toccare i nodi **PC**, **File**, **Voce**, **Permessi**, **Registro**: deve aprirsi il cassetto con i dettagli veri.
7. Premere **Proponi controllo stato PC**, poi **Rifiuta**: non deve succedere nulla.
8. Ripetere e premere **Approva**: comparire nel registro.
9. Premere **Scegli cartella da elencare**, scegliere una cartella non delicata, approvare e controllare elenco dal nodo **File**.
10. Proporre un altro compito e premere **STOP** prima di approvare: compito annullato e azioni bloccate.
11. Premere **Riattiva manualmente** solo quando si vuole continuare.
12. Ridurre la finestra del browser: il palcoscenico 16:9 deve restare intero, testi mai tagliati.

## Test per chi sviluppa

Nella cartella del progetto:

```bat
py -m unittest -v
py -m py_compile sara_agente.py test_sara_agente.py
```

I test verificano formato dimensioni, elenco cartella, approvazione prima dell'esecuzione, STOP, registro, server solo su `127.0.0.1` con token, assenza dei valori di esempio nel codice reale e assenza di rete esterna/comandi shell/cancellazioni.

## Prossimi passi, uno alla volta

1. **Prova v0.6:** installazione una tantum, icona desktop, aggiungi un programma consentito, prova screenshot locale e compito Sara.
2. **Trascrizione locale** in futuro, se si vuole evitare il servizio di riconoscimento del browser.
4. **Azioni utili graduali:** compilare progetti noti, copiare file in cartelle autorizzate. Cancellazioni, installazioni e comandi liberi restano fuori finché non ci sarà una protezione adeguata e una decisione esplicita di Marco.
5. **Installer firmato** in futuro, se si vorrà evitare l'avviso SmartScreen del primo download.

## File

- `sara_agente.py` — applicazione, server locale e logica di sicurezza.
- `interfaccia.html` — interfaccia Windows 98 a una pagina con due CMD fissi (nessuna risorsa esterna).
- `squadra_locale.py`, `skill_index.json`, `graphify_index.json` — selettore massimo 3 skill e pacchetto Graphify sanificato.
- `Installa-SRE.vbs` — installazione una tantum e icona desktop.
- `Avvia-SRE.vbs` — avvio nascosto senza finestra nera, con rollback automatico se la nuova versione non parte.
- `Crea-icona-SRE.vbs` — ricrea l'icona desktop.
- `SRE.ico` — icona S.R.E.
- `Avvia-SRE.bat` — solo ripiego tecnico.
- `test_sara_agente.py` — test locali.
- `README.md` — questo documento.
