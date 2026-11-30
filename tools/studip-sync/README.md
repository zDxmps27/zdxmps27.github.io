# Stud.IP Sync + KI-Zusammenfassungen

Lädt automatisch alle neuen Dateien aus deinen Stud.IP-Kursen herunter (mit Kurs-/Ordnerstruktur)
und schreibt zu jeder neuen Vorlesungs-PDF eine Lern-Zusammenfassung mit Claude – direkt daneben:

```
Uni/
└── MA101 Mathe I/
    └── Vorlesungen/
        ├── VL01 Mengen.pdf
        ├── VL01 Mengen - Zusammenfassung.md   ← TL;DR, Kernaussagen, Begriffe, Formeln, Prüfungsfragen
        └── VL01 Mengen (GoodNotes).pdf        ← Zusammenfassung + Folien, geht per Mail an GoodNotes
```

## Setup (einmalig, ~5 Minuten)

1. **Python 3.10+** installieren, dann im Ordner `tools/studip-sync`:
   ```bash
   pip install -r requirements.txt
   ```
2. **API-Key holen:** auf <https://platform.claude.com> → *API Keys* → Key erstellen, ein paar Dollar Guthaben aufladen.
   (Wichtig: Ein Claude-Pro-Abo enthält **keine** API-Nutzung – die API wird separat nach Verbrauch abgerechnet.)
3. `.env.example` zu `.env` kopieren und ausfüllen (Stud.IP-URL, Login, API-Key).
4. Testlauf ohne Downloads:
   ```bash
   python studip_sync.py --dry-run
   ```
5. Echter Lauf:
   ```bash
   python studip_sync.py              # Download + Zusammenfassungen für neue Dateien
   python studip_sync.py --no-summary # nur Download
   python studip_sync.py --backlog    # auch schon vorhandene PDFs ohne Zusammenfassung nachholen
   ```

> **Tipp für den ersten Lauf:** Beim allerersten Mal sind *alle* Dateien „neu“. Wenn du nicht direkt das ganze
> Semester zusammenfassen willst, starte mit `--no-summary` und lass danach nur neue Uploads zusammenfassen.

## Direkt in GoodNotes 📓

Neue PDFs werden automatisch an deine **„E-Mail an Goodnotes“-Adresse** geschickt und landen in GoodNotes in der **Inbox**.
Standardmäßig (`GOODNOTES_MODE=merge`) bekommst du **ein Dokument: Zusammenfassung vorne, Folien dahinter**. So kannst du
direkt auf die Folien schreiben und hast das Wichtigste immer auf Seite 1.

1. GoodNotes → Einstellungen → **E-Mail an Goodnotes** → Adresse kopieren → in der `.env` bei `GOODNOTES_EMAIL` eintragen.
2. Ein Absender-Mailkonto in der `.env` eintragen (`SMTP_*`). Mit **Gmail** brauchst du ein
   [App-Passwort](https://myaccount.google.com/apppasswords) (2-Faktor muss an sein). Dein normales Passwort geht nicht.
   Uni-Mail geht auch, meistens mit `SMTP_PORT=587`.
3. Fertig. Jede Datei wird nur einmal geschickt. Dateien über 20 MB werden übersprungen (E-Mail-Limit).

## Automatisch laufen lassen

**Mac/Linux** (täglich 7 Uhr) – `crontab -e`:
```
0 7 * * * cd /pfad/zu/tools/studip-sync && /usr/bin/python3 studip_sync.py >> sync.log 2>&1
```

**Windows** – Aufgabenplanung → *Einfache Aufgabe erstellen* → Täglich → Programm `python`,
Argumente `studip_sync.py`, Starten in: `C:\pfad\zu\tools\studip-sync`.

## Was kostet das?

Eine typische Vorlesung mit ~50 Folien sind grob 100.000 Input-Tokens + ~3.000 Output-Tokens:

| Modell (`CLAUDE_MODEL`) | pro Vorlesung | Semester (5 Kurse × 14 VL) |
|---|---|---|
| `claude-opus-5-5` (Standard, beste Qualität) | ~0,45 $ | ~30 $ |
| `claude-sonnet-5-5` | ~0,23 $ | ~15 $ |
| `claude-haiku-5-5` | ~0,01 $ | ~1 $ |

Das Skript zeigt nach jedem Lauf die echten Kosten an. Folienlastige PDFs (viele Bilder) kosten mehr,
reine Text-Skripte weniger. `MAX_SUMMARIES_PER_RUN` schützt vor Überraschungen.

## Login klappt nicht (401)?

Das Skript nutzt die offizielle Stud.IP-JSON:API mit deinem normalen Login. Bei Unis mit
**Single-Sign-On (Shibboleth)** funktioniert das oft nicht. Dann:

1. Im Browser bei Stud.IP einloggen.
2. Entwicklertools (F12) → *Speicher/Application* → *Cookies* → Wert von `Seminar_Session` kopieren.
3. In der `.env`: `STUDIP_COOKIE=Seminar_Session=<wert>` (Cookie läuft irgendwann ab → dann erneuern).

Falls deine Uni die JSON:API komplett deaktiviert hat, bekommst du einen 404 – dann kurz Bescheid geben.
