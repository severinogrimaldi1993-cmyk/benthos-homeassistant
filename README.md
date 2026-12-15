# Benthos per Home Assistant

Porta in [Benthos](https://benthos.me) lo stato delle prese, dei consumi e delle temperature dell'acquario, e lascia
che Benthos accenda, spenga o metta in pausa solo le prese che scegli tu.

1. Installa l'integrazione (HACS → Archivi personalizzati, oppure copia `custom_components/benthos` in `config/custom_components`) e riavvia Home Assistant.
2. In Benthos → Manutenzione → Tecnica premi «Collega Home Assistant»: compare un codice di 6 cifre che vale 10 minuti.
3. In Home Assistant: Impostazioni → Dispositivi e servizi → Aggiungi integrazione → Benthos, e scrivi il codice.
4. Gli apparecchi che sembrano dell'acquario sono già spuntati: controlla e conferma.

Benthos non entra mai in casa: è Home Assistant a chiamare Benthos. Le pause le riaccende Home Assistant da solo, anche se internet cade.
