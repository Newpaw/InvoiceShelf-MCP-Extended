"""One company's private local socket. No OAuth secrets or network listener."""
import base64
import collections
import json
import os
import socketserver
import sqlite3
from pathlib import Path

from .intake import add, company, database, document, period_key, review
from .purchases import parse_statement


def dispatch(req):
    if req["company"] != company():
        raise ValueError("company_mismatch")
    actor = "oauth:" + str(int(req["actor"]))
    action = req["action"]
    if action == "upload":
        raw = base64.b64decode(req["payload"], validate=True)
        suffix = req["format"]
        if suffix not in ("pdf", "csv"):
            raise ValueError("invalid_format")
        if suffix == "pdf" and len(raw) > 5_000_000:
            raise ValueError("PDF exceeds native attachment limit")
        result = add(req["period"], "upload." + suffix, raw, actor)
        return {**result, **detail(result["id"])}
    if action == "queue":
        with database() as db:
            rows = db.execute("""SELECT d.id,d.kind,d.period,d.vendor,d.reference,d.state,d.reason,d.expense_id,
                d.created,h.detail FROM docs d LEFT JOIN hints h ON d.id=h.id
                WHERE d.period=? ORDER BY d.rowid LIMIT 25 OFFSET ?""",
                (period_key(req["period"]), int(req.get("offset", 0))))
            result = []
            for row in rows:
                item = dict(row)
                item["suggestions"] = json.loads(item.pop("detail") or "{}")
                result.append(item)
            return {"documents": result}
    key = req["id"]
    if action == "review":
        if req["decision"] not in ("pending", "reviewed", "rejected"):
            raise ValueError("invalid_decision")
        return review(key, req["decision"], req["note"], req.get("vendor") or "",
                      req.get("reference") or "", req["period"], actor)
    if action in ("reserve", "complete"):
        expense_id = int(req["expense_id"])
        if expense_id <= 0:
            raise ValueError("invalid_expense")
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            row = document(db, key)
            if row["state"] not in ("reviewed","uploading","linked"):
                return {"error": "review_required"}
            if row["kind"] != "pdf" or row["reference"] != req["reference"]:
                return {"error": "check_reference"}
            if row["expense_id"] not in (None, expense_id):
                return {"error": "already_assigned"}
            if row["state"] == "linked":
                return {"linked": True, "expense_id": expense_id}
            if action == "reserve" and row["state"] in ("reviewed", "uploading"):
                hints = db.execute("SELECT detail FROM hints WHERE id=?", (key,)).fetchone()
                fields = json.loads(hints[0]).get("fields", {}) if hints else {}
                if (fields.get("currency") and fields["currency"] != req["currency"]) or (
                    fields.get("gross_minor") is not None and fields["gross_minor"] != req["amount_minor"]
                ):
                    return {"error": "invoice_amount_or_currency_mismatch"}
                try:
                    db.execute("UPDATE docs SET expense_id=?,state='uploading' WHERE id=?", (expense_id,key))
                except sqlite3.IntegrityError:
                    return {"error": "expense_taken"}
                result = {"payload": base64.b64encode(row["payload"]).decode()}
                state = "uploading"
            elif action == "complete" and row["state"] == "uploading" and row["expense_id"] == expense_id:
                db.execute("UPDATE docs SET state='linked' WHERE id=?", (key,))
                state = "linked"
                result = {"linked": True, "expense_id": expense_id}
            else:
                return {"error": "review_required"}
            db.execute("INSERT INTO events(id,state,note,actor) VALUES(?,?,?,?)", (key,state,str(expense_id),actor))
            return result
    with database() as db:
        row = document(db, key)
        if action == "statement" and row["kind"] == "statement" and row["state"] != "rejected":
            rows = list(parse_statement(base64.b64encode(row["payload"])))
            counts = collections.Counter((d, a) for d, a, _ in rows)
            offset = int(req.get("offset", 0))
            return {"total": len(rows), "debits": [
                {"date": d, "amount_minor": a, "counterparty": name[:150], "count": counts[d, a]}
                for d, a, name in rows[offset:offset+25]]}
    raise ValueError("invalid_request")


def detail(key):
    with database() as db:
        row = db.execute("SELECT detail FROM hints WHERE id=?", (key,)).fetchone()
        return {"suggestions": json.loads(row[0]) if row else {}}


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(45)
        try:
            request = json.loads(self.rfile.readline(8000000))
            response = dispatch(request)
            if request["action"] in ("review", "upload", "complete", "reserve"):
                from .summary import publish
                publish("/summary")
        except ValueError as exc:
            message = str(exc)
            known = {"Wrong buyer for this company", "Vendor and reference already reviewed",
                     "Unknown document", "company_mismatch", "Confirm vendor and invoice reference"}
            response = {"error": message if message in known else "invalid_input"}
        except Exception:
            response = {"error": "operation_failed"}
        self.wfile.write(json.dumps(response).encode() + b"\n")


if __name__ == "__main__":
    path = Path("/bridge/intake.sock")
    path.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(path), Handler) as server:
        os.chmod(path, 0o660)
        server.serve_forever()
