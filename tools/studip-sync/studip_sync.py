#!/usr/bin/env python3
"""
Stud.IP Sync + KI-Zusammenfassungen
===================================

1. Lädt alle (neuen/geänderten) Dateien aus deinen Stud.IP-Kursen herunter
   – mit Kurs- und Ordnerstruktur.
2. Schreibt für jede neue Vorlesungs-PDF automatisch eine Zusammenfassung
   (Markdown) mit der Claude API direkt daneben.

Konfiguration: .env-Datei neben diesem Skript (siehe .env.example).

Aufruf:
    python studip_sync.py              # sync + Zusammenfassungen
    python studip_sync.py --dry-run    # nur anzeigen, was passieren würde
    python studip_sync.py --no-summary # nur herunterladen
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

SCRIPT_DIR = Path(__file__).resolve().parent

# Preise pro 1 Mio. Tokens (Input, Output) in USD – nur für die Kostenschätzung.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}

SUMMARY_PROMPT = """Du bekommst die Folien bzw. das Skript einer Uni-Vorlesung.
Schreib eine Zusammenfassung auf Deutsch, mit der ich für die Klausur lernen kann.

Aufbau (Markdown):
# <Thema der Vorlesung>
## TL;DR
3–5 Sätze: Worum geht es, was ist die wichtigste Erkenntnis?
## Kernaussagen
Die zentralen Inhalte als gegliederte Stichpunkte, in der Reihenfolge der Vorlesung.
## Begriffe & Definitionen
Wichtige Fachbegriffe, jeweils kurz und präzise erklärt.
## Formeln / Modelle / Verfahren
Nur falls vorhanden – mit kurzer Erklärung, wann man sie benutzt.
## Typische Prüfungsfragen
5 Fragen, die in einer Klausur dazu kommen könnten, jeweils mit Kurzantwort.

Halte dich an den Inhalt der Folien und erfinde nichts dazu. Wenn etwas auf den
Folien unklar ist, markiere es mit (unklar)."""


# --------------------------------------------------------------------------- #
# Konfiguration
# --------------------------------------------------------------------------- #

def load_env(path: Path) -> None:
    """Minimaler .env-Parser (KEY=VALUE), überschreibt keine echten Env-Variablen."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def cfg(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name, default)
    return value if value not in ("", None) else default


# --------------------------------------------------------------------------- #
# Stud.IP JSON:API
# --------------------------------------------------------------------------- #

class StudIP:
    def __init__(self, base_url: str, user: str | None, password: str | None,
                 cookie: str | None):
        self.api = base_url.rstrip("/") + "/jsonapi.php/v1"
        self.s = requests.Session()
        self.s.headers["Accept"] = "application/vnd.api+json"
        if cookie:  # Fallback für Unis mit Single-Sign-On (Shibboleth)
            self.s.headers["Cookie"] = cookie
        elif user and password:
            self.s.auth = (user, password)
        else:
            sys.exit("Fehler: STUDIP_USER/STUDIP_PASSWORD oder STUDIP_COOKIE fehlt in der .env")

    def get(self, path: str, params: dict | None = None) -> dict:
        r = self.s.get(f"{self.api}/{path.lstrip('/')}", params=params, timeout=60)
        if r.status_code == 401:
            sys.exit(
                "Stud.IP-Login fehlgeschlagen (401). Prüfe Nutzername/Passwort.\n"
                "Falls deine Uni Single-Sign-On nutzt, trag stattdessen STUDIP_COOKIE "
                "ein (siehe README)."
            )
        r.raise_for_status()
        return r.json()

    def get_all(self, path: str, params: dict | None = None) -> tuple[list, list]:
        """Holt alle Seiten einer Collection. Gibt (data, included) zurück."""
        data, included, offset, limit = [], [], 0, 100
        while True:
            p = dict(params or {}, **{"page[offset]": offset, "page[limit]": limit})
            res = self.get(path, p)
            data += res.get("data", [])
            included += res.get("included", [])
            total = res.get("meta", {}).get("page", {}).get("total", len(data))
            offset += limit
            if offset >= total or not res.get("data"):
                return data, included

    def me(self) -> dict:
        try:
            return self.get("users/me")["data"]
        except requests.HTTPError as e:
            # Viele Unis haben Stud.IP unter /studip – einmal dort probieren.
            if e.response.status_code == 404 and not self.api.endswith("/studip/jsonapi.php/v1"):
                self.api = self.api.replace("/jsonapi.php/v1", "/studip/jsonapi.php/v1")
                return self.get("users/me")["data"]
            raise

    def courses(self, user_id: str) -> list[dict]:
        memberships, included = self.get_all(
            f"users/{user_id}/course-memberships", {"include": "course"}
        )
        courses = {c["id"]: c for c in included if c["type"] == "courses"}
        result = []
        for m in memberships:
            cid = m["relationships"]["course"]["data"]["id"]
            if cid in courses:
                result.append(courses[cid])
        return result

    def folders(self, course_id: str) -> dict[str, dict]:
        data, _ = self.get_all(f"courses/{course_id}/folders")
        return {f["id"]: f for f in data}

    def file_refs(self, course_id: str) -> list[dict]:
        data, _ = self.get_all(f"courses/{course_id}/file-refs")
        return data

    def download(self, file_ref_id: str, target: Path) -> None:
        url = f"{self.api}/file-refs/{file_ref_id}/content"
        with self.s.get(url, stream=True, timeout=300) as r:
            r.raise_for_status()
            tmp = target.with_suffix(target.suffix + ".part")
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
            tmp.replace(target)


# --------------------------------------------------------------------------- #
# Hilfsfunktionen
# --------------------------------------------------------------------------- #

def safe(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name[:120] or "unbenannt"


def folder_path(folder_id: str | None, folders: dict[str, dict]) -> list[str]:
    """Baut den Ordnerpfad innerhalb eines Kurses (ohne den Hauptordner)."""
    parts, seen = [], set()
    while folder_id and folder_id in folders and folder_id not in seen:
        seen.add(folder_id)
        f = folders[folder_id]
        parent = (f.get("relationships", {}).get("parent", {}) or {}).get("data")
        if parent:  # Hauptordner (ohne Parent) nicht als Unterordner anlegen
            parts.append(safe(f["attributes"].get("name", "")))
        folder_id = parent["id"] if parent else None
    return list(reversed(parts))


def summary_path(pdf: Path) -> Path:
    return pdf.with_name(pdf.stem + " - Zusammenfassung.md")


def course_dir_name(course: dict) -> str:
    a = course["attributes"]
    number = a.get("course-number") or ""
    title = a.get("title") or course["id"]
    return safe(f"{number} {title}".strip())


# --------------------------------------------------------------------------- #
# Claude-Zusammenfassung
# --------------------------------------------------------------------------- #

def summarize_pdf(client, model: str, pdf: Path, course_title: str) -> tuple[str, int, int]:
    import anthropic

    data = base64.standard_b64encode(pdf.read_bytes()).decode()
    with client.beta.messages.stream(
        model=model,
        max_tokens=16000,
        thinking={"type": "adaptive"},
        output_config={"effort": cfg("CLAUDE_EFFORT", "medium")},
        # Falls ein Sicherheitsfilter fälschlich anschlägt, übernimmt automatisch
        # ein anderes Modell, statt dass die Zusammenfassung fehlt.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{
            "role": "user",
            "content": [
                {"type": "document",
                 "source": {"type": "base64", "media_type": "application/pdf", "data": data}},
                {"type": "text",
                 "text": f"Kurs: {course_title}\nDatei: {pdf.name}\n\n{SUMMARY_PROMPT}"},
            ],
        }],
    ) as stream:
        msg = stream.get_final_message()

    if msg.stop_reason == "refusal":
        raise RuntimeError("Claude hat die Anfrage abgelehnt.")
    text = "".join(b.text for b in msg.content if b.type == "text").strip()
    if msg.stop_reason == "max_tokens":
        text += "\n\n_(Zusammenfassung wurde wegen Längenlimit abgeschnitten.)_"
    return text, msg.usage.input_tokens, msg.usage.output_tokens


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main() -> None:
    ap = argparse.ArgumentParser(description="Stud.IP-Dateien syncen + zusammenfassen")
    ap.add_argument("--dry-run", action="store_true", help="nichts herunterladen, nur anzeigen")
    ap.add_argument("--no-summary", action="store_true", help="keine KI-Zusammenfassungen")
    ap.add_argument("--backlog", action="store_true",
                    help="auch bereits heruntergeladene PDFs ohne Zusammenfassung zusammenfassen")
    ap.add_argument("--login", action="store_true",
                    help="einmalig im Browser einloggen (für Unis mit SSO/MFA, z. B. Passau)")
    ap.add_argument("--env", default=str(SCRIPT_DIR / ".env"), help="Pfad zur .env-Datei")
    args = ap.parse_args()

    load_env(Path(args.env))

    base_url = cfg("STUDIP_URL") or sys.exit("Fehler: STUDIP_URL fehlt in der .env")
    out_dir = Path(cfg("OUTPUT_DIR", str(SCRIPT_DIR / "Uni"))).expanduser()
    course_filter = re.compile(cfg("COURSE_FILTER", ".*"), re.I)
    summary_filter = re.compile(cfg("SUMMARY_FILTER", ".*"), re.I)
    summarize = not args.no_summary and cfg("SUMMARIES", "on").lower() in ("on", "1", "true", "ja")
    max_summaries = int(cfg("MAX_SUMMARIES_PER_RUN", "10"))
    model = cfg("CLAUDE_MODEL", "claude-opus-5-5")

    client = None
    if summarize and not args.dry_run:
        import anthropic
        client = anthropic.Anthropic()  # liest ANTHROPIC_API_KEY

    state_file = out_dir / ".studip_state.json"
    state: dict = json.loads(state_file.read_text()) if state_file.exists() else {}

    cookie = cfg("STUDIP_COOKIE")
    if args.login or cfg("STUDIP_AUTH", "password").lower() == "browser":
        from browser_login import get_session
        cookie, base_url = get_session(base_url, interactive=args.login)
        if args.login:
            return
    studip = StudIP(base_url, cfg("STUDIP_USER"), cfg("STUDIP_PASSWORD"), cookie)
    me = studip.me()
    print(f"Eingeloggt als {me['attributes'].get('formatted-name', me['id'])}")

    new_files: list[tuple[Path, str]] = []
    for course in studip.courses(me["id"]):
        title = course["attributes"].get("title", "")
        if not course_filter.search(title):
            continue
        try:
            folders = studip.folders(course["id"])
            refs = studip.file_refs(course["id"])
        except requests.HTTPError as e:
            print(f"  ! {title}: Dateien nicht abrufbar ({e.response.status_code})")
            continue
        if not refs:
            continue
        print(f"\n📚 {title} ({len(refs)} Dateien)")

        for ref in refs:
            a = ref["attributes"]
            parent = (ref.get("relationships", {}).get("parent", {}) or {}).get("data")
            rel = Path(course_dir_name(course), *folder_path(parent and parent["id"], folders))
            target = out_dir / rel / safe(a.get("name", ref["id"]))
            stamp = str(a.get("chdate") or a.get("mkdate") or "")

            if state.get(ref["id"]) == stamp and target.exists():
                continue  # unverändert
            print(f"  ⬇  {rel / target.name}")
            if args.dry_run:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                studip.download(ref["id"], target)
            except requests.HTTPError as e:
                print(f"     ! Download fehlgeschlagen ({e.response.status_code})")
                continue
            state[ref["id"]] = stamp
            new_files.append((target, title))
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text(json.dumps(state, indent=1))

    print(f"\n✅ {len(new_files)} neue/geänderte Dateien.")

    if args.dry_run:
        return

    summarized: list[tuple[Path, str]] = []
    if summarize:
        summarized = run_summaries(client, model, new_files, out_dir, args.backlog,
                                   summary_filter, max_summaries)

    if cfg("GOODNOTES_EMAIL"):
        send_new_to_goodnotes(new_files, summarized, state, state_file)


def run_summaries(client, model, new_files, out_dir, backlog, summary_filter, max_summaries):
    candidates = list(new_files)
    if backlog:  # alle vorhandenen PDFs ohne Zusammenfassung
        known = {p for p, _ in candidates}
        for p in sorted(out_dir.rglob("*.pdf")):
            if p not in known and not p.name.endswith((GN_SUFFIX, " - Zusammenfassung.pdf")):
                candidates.append((p, p.relative_to(out_dir).parts[0]))
    pdfs = [(p, t) for p, t in candidates
            if p.suffix.lower() == ".pdf" and summary_filter.search(p.name)
            and (not backlog or not summary_path(p).exists())]
    if len(pdfs) > max_summaries:
        print(f"⚠  {len(pdfs)} PDFs gefunden, fasse nur {max_summaries} zusammen "
              f"(MAX_SUMMARIES_PER_RUN). Den Rest holst du mit `--backlog` nach.")
        pdfs = pdfs[:max_summaries]

    done, tin, tout = [], 0, 0
    for pdf, course_title in pdfs:
        if pdf.stat().st_size > 30 * 1024 * 1024:
            print(f"  ⏭  {pdf.name}: größer als 30 MB, übersprungen")
            continue
        print(f"  🧠 Fasse zusammen: {pdf.name}")
        try:
            text, i, o = summarize_pdf(client, model, pdf, course_title)
        except Exception as e:  # noqa: BLE001 – ein Fehler soll nicht den ganzen Lauf stoppen
            print(f"     ! Fehler: {e}")
            continue
        summary_path(pdf).write_text(text + "\n", encoding="utf-8")
        done.append((pdf, course_title))
        tin, tout = tin + i, tout + o
        time.sleep(1)

    if tin:
        pin, pout = PRICES.get(model, (0, 0))
        cost = tin / 1e6 * pin + tout / 1e6 * pout
        print(f"\n💸 Tokens: {tin:,} rein / {tout:,} raus ≈ ${cost:.2f} ({model})")
    return done


GN_SUFFIX = " (GoodNotes).pdf"


def send_new_to_goodnotes(new_files, summarized, state, state_file):
    """Neue PDFs (+ Zusammenfassung) per E-Mail in die GoodNotes-Inbox schicken."""
    import goodnotes

    mode = cfg("GOODNOTES_MODE", "merge")  # merge | separate | only-summary
    sent = state.setdefault("_goodnotes_sent", {})
    todo = {p: t for p, t in new_files if p.suffix.lower() == ".pdf"}
    todo.update(dict(summarized))
    if not todo:
        return
    print(f"\n📓 Sende {len(todo)} PDF(s) an GoodNotes …")

    for pdf, course in todo.items():
        md = summary_path(pdf)
        stamp = f"{pdf.stat().st_mtime_ns}:{md.exists()}"
        if sent.get(str(pdf)) == stamp:
            continue
        files = [pdf]
        if md.exists():
            sum_pdf = goodnotes.summary_to_pdf(
                md.read_text(encoding="utf-8"),
                pdf.with_name(pdf.stem + " - Zusammenfassung.pdf"), pdf.stem)
            if mode == "merge":
                files = [goodnotes.merge_pdfs(sum_pdf, pdf, pdf.with_name(pdf.stem + GN_SUFFIX))]
            elif mode == "only-summary":
                files = [sum_pdf]
            else:
                files = [sum_pdf, pdf]
        size = sum(f.stat().st_size for f in files)
        if size > 20 * 1024 * 1024:
            print(f"  ⏭  {pdf.name}: zu groß für E-Mail ({size // 2**20} MB)")
            continue
        try:
            goodnotes.send_to_goodnotes(files, f"[{course}] {pdf.stem}")
        except Exception as e:  # noqa: BLE001
            print(f"  ! {pdf.name}: Senden fehlgeschlagen: {e}")
            continue
        print(f"  ✉  {pdf.name}")
        sent[str(pdf)] = stamp
        state_file.write_text(json.dumps(state, indent=1))

if __name__ == "__main__":
    main()
