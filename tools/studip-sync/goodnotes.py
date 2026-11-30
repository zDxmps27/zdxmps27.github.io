"""
GoodNotes-Export: Zusammenfassung -> PDF und Versand per "E-Mail an Goodnotes".

In GoodNotes: Einstellungen -> "E-Mail an Goodnotes" -> persönliche Adresse kopieren.
Alles, was an diese Adresse geschickt wird, landet in GoodNotes im Ordner "Inbox".
"""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

# Unicode-Schriften (Umlaute, Pfeile, Formelzeichen). Die erste gefundene wird genutzt.
FONT_CANDIDATES = [
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf",
     "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("/Library/Fonts/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]


def summary_to_pdf(md_text: str, out: Path, title: str = "") -> Path:
    """Wandelt die Markdown-Zusammenfassung in ein gut lesbares A4-PDF um."""
    import markdown
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.set_margins(18, 18, 18)
    pdf.set_auto_page_break(True, margin=18)
    pdf.set_title(title or out.stem)

    family = "helvetica"
    for regular, bold in FONT_CANDIDATES:
        if Path(regular).exists() and Path(bold).exists():
            pdf.add_font("uni", "", regular)
            pdf.add_font("uni", "B", bold)
            pdf.add_font("uni", "I", regular)
            pdf.add_font("uni", "BI", bold)
            family = "uni"
            break

    pdf.add_page()
    pdf.set_font(family, size=11)
    html = markdown.markdown(md_text, extensions=["tables", "sane_lists"])
    if family == "helvetica":  # Kernschrift kann nur Latin-1
        html = html.encode("latin-1", "replace").decode("latin-1")
    pdf.write_html(html)
    pdf.output(str(out))
    return out


def merge_pdfs(first: Path, second: Path, out: Path) -> Path:
    """Zusammenfassung vorne, Vorlesungsfolien dahinter – ein Notizbuch in GoodNotes."""
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.append(str(first))
    writer.append(str(second))
    with open(out, "wb") as f:
        writer.write(f)
    return out


def send_to_goodnotes(files: list[Path], subject: str) -> None:
    """Schickt die Dateien als Anhang an die persönliche GoodNotes-Adresse."""
    to = os.environ["GOODNOTES_EMAIL"]
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ["SMTP_USER"]
    password = os.environ["SMTP_PASSWORD"]

    msg = EmailMessage()
    msg["From"] = os.environ.get("SMTP_FROM", user)
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content("Automatisch aus Stud.IP importiert.")
    for f in files:
        msg.add_attachment(f.read_bytes(), maintype="application",
                           subtype="pdf", filename=f.name)

    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=120) as s:
            s.login(user, password)
            s.send_message(msg)
    else:  # 587 / STARTTLS (z. B. Uni-Mail, Outlook)
        with smtplib.SMTP(host, port, timeout=120) as s:
            s.starttls(context=ctx)
            s.login(user, password)
            s.send_message(msg)
