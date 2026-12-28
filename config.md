# Configurazione Quiz Patente B - Daily Gate

- **enabled**: abilita/disabilita il blocco giornaliero prima della prima revisione su Anki.
- **questions_per_test**: numero di domande per scheda (default `30`, come all'esame ministeriale).
- **max_errors_to_pass**: soglia di errori per considerare la scheda "Idonea" nel riepilogo (default `3`). Per sbloccare Anki basta comunque completare la scheda.
- **exam_minutes**: durata del timer informativo in minuti (default `20`).
- **adaptive_ratio**: frazione massima della scheda (`0.0` - `0.8`, default `0.5`) dedicata agli argomenti con più errori.
- **question_cooldown_sessions**: numero minimo di schede prima di poter riproporre la stessa identica domanda (default `12`).
- **question_cooldown_days**: numero minimo di giorni prima di poter riproporre la stessa identica domanda (default `10`).
- **max_per_chapter**: massimo numero di domande dallo stesso capitolo in una singola scheda (default `4`).
- **max_per_argument**: massimo numero di domande dallo stesso sotto-argomento in una singola scheda (default `2`).
- **daily_rollover_hour**: ora di cambio giornata (`0`-`23`). Se `null`, usa l'ora di inizio giornata configurata in Anki (di default `4`).
