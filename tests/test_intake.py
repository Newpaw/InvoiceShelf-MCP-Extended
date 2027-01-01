import base64
import hashlib
import json
import os
import tempfile
import unittest
import zipfile
from email.message import EmailMessage
from unittest.mock import Mock, patch

from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from src import purchases, intake, collect

PDF = b"%PDF-1.4\n%%EOF"
MONTH = "2026-12"
CSV = "Datum zaúčtování,Částka,Měna,Název protiúčtu\n01.12.2026,-99,CZK,Stripe".encode()


class IntakeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, INTAKE_ROOT=folder, INVOICESHELF_COMPANY_ID="7",
                                     INTAKE_TOKEN_SHA256=hashlib.sha256(b"test").hexdigest()))

    def test_scanner(self):
        drop = intake.root() / "drop" / MONTH
        drop.mkdir(parents=True)
        (drop / "Twilio.pdf").write_bytes(PDF)
        (drop / "bank.csv").write_bytes(CSV)
        self.assertEqual(collect.scan(), 0)
        self.assertEqual(collect.scan(), 0)
        with intake.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM docs").fetchone()[0], 2)
        with patch.dict(os.environ, INVOICESHELF_COMPANY_ID="8"):
            with intake.database() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM docs").fetchone()[0], 0)

    def test_imap(self):
        msg = EmailMessage()
        msg["From"] = "invoice@digitalocean.com"
        msg.add_attachment(PDF, maintype="application", subtype="pdf", filename="receipt.pdf")
        box = Mock()
        box.select.return_value = ("OK", [])
        box.uid.side_effect = [("OK", [b"45"]), ("OK", [(b'INTERNALDATE "01-Dec-2026 10:00:00 +0000"', msg.as_bytes())])]
        self.assertEqual(collect.mail(box, "Invoices"), 0)
        box.select.assert_called_once_with("Invoices", readonly=True)
        self.assertIn("BODY.PEEK", box.uid.call_args.args[-1])
        with intake.database() as db:
            self.assertEqual(tuple(db.execute("SELECT period,vendor,state FROM docs").fetchone()),
                             (MONTH, "digitalocean", "pending"))

    def test_duplicate_and_export(self):
        first = intake.add(MONTH, "1.pdf", PDF, "drop")
        second = intake.add(MONTH, "2.pdf", PDF + b"\n", "drop")
        intake.review(first["id"], "reviewed", "checked", "OpenAI", "A1", MONTH, "user")
        with self.assertRaises(ValueError):
            intake.review(second["id"], "reviewed", "checked", "openai", "a1", MONTH, "user")
        result = intake.package(MONTH, False)
        with zipfile.ZipFile(intake.root() / result["file"]) as bundle:
            docs = json.loads(bundle.read("manifest.json"))["documents"]
            self.assertEqual(len(docs), 1)
            self.assertEqual(bundle.read(docs[0]["path"]), PDF)

    async def test_mcp(self):
        server = FastMCP("integration")
        backend = Mock()
        record = dict(id=5, company_id=7, expense_date="2026-12-01", amount=9900,
                      expense_category_id=1, currency_id=1, exchange_rate=1)
        async def request(method, path, *args, **kwargs):
            if path.endswith("/expenses"):
                return dict(data=[record], meta={"last_page": 1})
            if method == "POST":
                record["attachment_receipt"] = "receipt.pdf"
            return {"data": record}
        backend.request = request
        purchases.register(server, lambda: backend, lambda: "test")
        async with Client(server) as client:
            args = dict(period=MONTH, filename="OpenAI.pdf", content_base64=base64.b64encode(PDF).decode())
            with patch.dict(os.environ, INTAKE_TOKEN_SHA256="invalid"):
                with self.assertRaises(ToolError):
                    await client.call_tool("intake_upload", args)
            key = (await client.call_tool("intake_upload", args)).data["id"]
            self.assertTrue((await client.call_tool("intake_upload", args)).data["duplicate"])
            link = dict(document_id=key, expense_id=5, expected_amount_minor=9900, expected_reference="A")
            with self.assertRaises(ToolError):
                await client.call_tool("intake_attach", link)
            await client.call_tool("intake_review", dict(document_id=key, period=MONTH, decision="reviewed",
                                                        vendor="OpenAI", reference="A", note="checked"))
            await client.call_tool("intake_attach", link)
            self.assertEqual((await client.call_tool("intake_queue", {"period": MONTH})).data[0]["state"], "linked")
            statement = intake.add(MONTH, "bank.csv", CSV, "drop")
            result = await client.call_tool("intake_reconcile", dict(document_id=statement["id"], czk_currency_id=1))
            self.assertEqual(result.data[0]["candidate_ids"], [5])
            intake.review(statement["id"], "rejected", "wrong period", "", "", MONTH, "user")
            with self.assertRaises(ToolError):
                await client.call_tool("intake_reconcile", dict(document_id=statement["id"], czk_currency_id=1))
