"""
Browser-Login für Stud.IP-Instanzen mit Single-Sign-On + MFA (z. B. Uni Passau / Microsoft Entra ID).

Einmalig:   python studip_sync.py --login
            -> Ein Browserfenster öffnet sich, du loggst dich normal ein (inkl. MFA)
               und setzt bei Microsoft den Haken "Angemeldet bleiben".
Danach:     Jeder normale Lauf startet den Browser unsichtbar mit demselben Profil,
            Microsoft meldet dich automatisch wieder an, und das Skript übernimmt
            die frische Stud.IP-Sitzung (Cookies).

Das Browser-Profil liegt lokal in .browser-profile/ (nicht ins Git hochladen!).
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

PROFILE_DIR = Path(__file__).resolve().parent / ".browser-profile"


def _base_from_url(url: str) -> str:
    """https://x.de/studip/dispatch.php/start -> https://x.de/studip"""
    m = re.match(r"(https?://[^/]+(?:/[^?#]*?)?)/(?:dispatch\.php|index\.php|seminar_main\.php)", url)
    if m:
        return m.group(1)
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


def get_session(studip_url: str, interactive: bool = False, timeout_s: int = 300) -> tuple[str, str]:
    """Gibt (Cookie-Header, erkannte Basis-URL) zurück."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Für den Browser-Login: pip install playwright && playwright install chromium")

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            str(PROFILE_DIR), headless=not interactive, locale="de-DE",
            # optional: eigenen Chrome/Edge statt Playwright-Chromium nutzen
            executable_path=os.environ.get("STUDIP_BROWSER_PATH") or None)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(studip_url, wait_until="domcontentloaded")

        # Stud.IP zeigt oft erst eine Startseite mit Login-Button -> SSO-Login anstoßen.
        logged_in = page.locator("a[href*='logout']").count() > 0
        for label in ("Single Sign-On", "Login für Angehörige", "Anmelden", "Login"):
            if logged_in:
                break
            link = page.get_by_role("link", name=re.compile(label, re.I))
            if link.count():
                link.first.click()
                page.wait_for_load_state("domcontentloaded")
                break

        if interactive:
            print("👉 Bitte im Browserfenster einloggen (inkl. MFA) und bei Microsoft "
                  "'Angemeldet bleiben' bestätigen. Ich warte …")
        deadline = timeout_s * 1000 if interactive else 45_000
        try:
            page.wait_for_selector("a[href*='logout']", timeout=deadline)
        except Exception:  # noqa: BLE001
            ctx.close()
            sys.exit("Automatischer Login fehlgeschlagen – Microsoft-Anmeldung abgelaufen.\n"
                     "Einmal neu einloggen mit:  python studip_sync.py --login")

        base = _base_from_url(page.url)
        host = urlparse(base).hostname
        cookies = [c for c in ctx.cookies() if host and host.endswith(c["domain"].lstrip("."))]
        ctx.close()

    if interactive:
        print("✅ Login gespeichert. Ab jetzt läuft alles automatisch.")
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies), base
