# Quiz Patente B — Daily Gate (Anki Add-on)

> Anki add-on that gates your first daily review session behind a 30-question Italian *Patente B* driving license mock exam, with adaptive question selection and error statistics.

Add-on per **Anki (23.10+)** che richiede di completare una scheda di **Quiz Patente B** prima di iniziare la prima sessione di ripasso della giornata.

## Funzionalità

- **Daily Gate**: blocca l'accesso alla prima revisione giornaliera finché non completi una scheda (segue l'orario di cambio giornata di Anki). Disattivabile dalle impostazioni.
- **Selezione adattiva**: fino al 50% della scheda (configurabile) è pesato sugli argomenti in cui sbagli più spesso, rispettando i vincoli per capitolo, sotto-argomento e il cooldown sulle domande recenti.
- **Simulazione d'esame**: 30 domande Vero/Falso con immagini dei segnali, timer informativo da 20 minuti, correzione immediata a fine scheda e suggerimenti teorici.
- **Statistiche locali**: dashboard integrata (`Strumenti → Quiz Patente B → Statistiche e argomenti deboli`) salvata in SQLite locale (`user_files/stats.db`).

## Installazione

Copia (o clona) il repository dentro la cartella degli add-on di Anki come `patente_b_gate`:

- **Linux**: `~/.local/share/Anki2/addons21/patente_b_gate`
- **macOS**: `~/Library/Application Support/Anki2/addons21/patente_b_gate`
- **Windows**: `%APPDATA%\Anki2\addons21\patente_b_gate`

```bash
git clone https://github.com/Gyzmoooo/anki-patente-b-gate.git \
  ~/.local/share/Anki2/addons21/patente_b_gate
```

Riavvia Anki.

## Uso e configurazione

- **Scheda manuale o statistiche**: `Strumenti → Quiz Patente B`.
- **Configurazione**: `Strumenti → Componenti aggiuntivi → Quiz Patente B - Daily Gate → Configura` (vedi [config.md](config.md) per tutti i parametri: `enabled`, `questions_per_test`, `max_errors_to_pass`, `adaptive_ratio`, cooldown, ecc.).

## Crediti e Licenza

- Codice dell'add-on rilasciato sotto licenza **MIT** — vedi [LICENSE](LICENSE).
- Dataset dei quiz e immagini in `data/` provenienti da [avalla/quiz-patente-ab](https://github.com/avalla/quiz-patente-ab) (licenza MIT) — vedi [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
