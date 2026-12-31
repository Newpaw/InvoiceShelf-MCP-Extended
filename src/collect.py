"""One-shot private collector. Schedule separately from the interactive MCP process."""
import imaplib
import os
import re
import ssl
from datetime import datetime
from email import policy
from email.parser import BytesParser
from pathlib import Path

from .intake import LIMIT, add, period_key, root


def attachments(raw, period, uid):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    results = []
    for part in message.walk():
        if part.is_multipart():
            continue
        name = part.get_filename() or ("invoice.pdf" if part.get_content_type() == "application/pdf" else "")
        if name.lower().endswith((".pdf", ".csv")):
            hint = str(message.get("From", "")) + " " + name
            results.append(add(period, hint, part.get_payload(decode=True), uid))
    return results


def mail(box, folder):
    if not re.fullmatch(r"[a-zA-Z0-9_./-]+", folder) or folder.upper() == "INBOX":
        raise ValueError("Choose a dedicated ASCII invoice folder")
    if box.select(folder, readonly=True)[0] != "OK":
        raise ValueError("Folder unavailable")
    status, data = box.uid("search", None, "ALL")
    if status != "OK":
        raise ValueError("Search failed")
    errors = 0
    for uid in data[0].split():
        source = "imap:" + folder + ":" + uid.decode()
        try:
            status, response = box.uid("fetch", uid, "(INTERNALDATE BODY.PEEK[]<0.15000001>)")
            if status != "OK":
                raise ValueError()
            meta, raw = response[0]
            if len(raw) > 15_000_000:
                raise ValueError()
            date = re.search(rb'INTERNALDATE "\s*\d+-(\w+)-(\d{4})', meta)
            period = datetime.strptime(date[1].decode() + date[2].decode(), "%b%Y").strftime("%Y-%m")
            results = attachments(raw, period, source)
            if not results:
                print(source, "missing attachment")
                errors += 1
            elif any(not item["duplicate"] for item in results):
                print(source, "pending")
        except Exception as exc:
            print(source, type(exc).__name__)
            errors += 1
    return errors


def scan():
    errors = 0
    for file in sorted((root() / "drop").glob("*/*")):
        try:
            if file.is_symlink() or file.parent.is_symlink() or not file.is_file() or file.stat().st_size > LIMIT:
                raise ValueError()
            item = add(period_key(file.parent.name), file.name, file.read_bytes(), "drop")
            if not item["duplicate"]:
                print(item["id"], "pending")
        except Exception as exc:
            print("Drop error", type(exc).__name__)
            errors += 1
    if host := os.getenv("INTAKE_IMAP_HOST"):
        secret = Path(os.environ["INTAKE_PASSWORD_FILE"]).read_text().rstrip("\r\n")
        with imaplib.IMAP4_SSL(host, ssl_context=ssl.create_default_context(), timeout=30) as box:
            box.login(os.environ["INTAKE_IMAP_USER"], secret)
            errors += mail(box, os.environ["INTAKE_IMAP_FOLDER"])
    return errors


if __name__ == "__main__":
    raise SystemExit(int(bool(scan())))
