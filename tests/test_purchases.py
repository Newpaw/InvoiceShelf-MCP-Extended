import base64
import json
import os
import unittest
from unittest.mock import patch

import httpx
from fastmcp import Client
from fastmcp.exceptions import ToolError

from src import main
from src.client import InvoiceShelfClient
from src.purchases import parse_statement


def encode(data):
    return base64.b64encode(data).decode()


class PurchaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        env = patch.dict(os.environ, INVOICESHELF_COMPANY_ID="7")
        env.start()
        self.addCleanup(env.stop)
        self.calls = []
        self.expense = dict(id=1, company_id=7, expense_date="2026-02-01", amount=12345,
                            expense_category_id=4, exchange_rate="1.25", currency_id=2,
                            attachment_receipt=None)
        self.pdf = dict(expense_id=1, expected_amount_minor=12345, filename="test.pdf",
                        pdf_base64=encode(b"%PDF-1.4\n%%EOF"))
        backend = InvoiceShelfClient("https://example.invalid")
        original = httpx.AsyncClient
        transport = httpx.MockTransport(self.handle)
        network = patch("src.client.httpx.AsyncClient",
                        lambda **kw: original(transport=transport, **kw))
        network.start()
        self.addCleanup(network.stop)
        fake = patch.object(main, "_client", backend)
        fake.start()
        self.addCleanup(fake.stop)
        self.auth = main._current_user_token.set("test")
        self.addCleanup(main._current_user_token.reset, self.auth)
        self.client = await self.enterAsyncContext(Client(main.mcp))

    def handle(self, request):
        self.calls.append(request)
        self.assertEqual(request.headers["company"], "7")
        self.assertEqual(request.headers["authorization"], "Bearer test")
        path = request.url.path
        if path.endswith("/show/receipt"):
            return httpx.Response(200, content=base64.b64decode(self.pdf["pdf_base64"]))
        if path.endswith("/bills/3"):
            return httpx.Response(200, json={"data": {"id": 3, "reference": "ABC", "attachments": []}})
        if path.endswith("/bills/3/attachments"):
            self.assertIn(b'name="file"', request.content)
            return httpx.Response(201, json={"data": {"id": 2}})
        if path.endswith("/expenses/1"):
            if request.method == "POST":
                self.assertIn("multipart/form-data", request.headers["content-type"])
                self.assertIn(b"attachment_receipt", request.content)
                self.assertIn(b"PUT", request.content)
                self.expense["attachment_receipt"] = "file.pdf"
            return httpx.Response(200, json={"data": self.expense})
        if request.method == "GET":
            rows = {"/api/v1/suppliers": [{"id": 8, "name": "Example"}],
                    "/api/v1/bills": [{"reference": "OLD"}],
                    "/api/v1/expenses": [self.expense]}
            return httpx.Response(200, json={"data": rows[path], "meta": {"last_page": 1}})
        return httpx.Response(200, json={"data": json.loads(request.content)})

    async def test_tools(self):
        tools = {t.name for t in await self.client.list_tools()}
        self.assertTrue({"update_expense", "attach_expense_pdf", "create_supplier"} <= tools)
        self.assertGreaterEqual(len(tools), 120)

    async def test_pdf(self):
        await self.client.call_tool("attach_expense_pdf", self.pdf)
        self.assertEqual([r.method for r in self.calls], ["GET", "POST", "GET"])
        with self.assertRaises(ToolError):
            await self.client.call_tool("attach_expense_pdf", self.pdf)
        self.assertEqual(len(self.calls), 4)

    async def test_guards(self):
        for change in ({"filename": "../x.pdf"}, {"pdf_base64": encode(b"no")},
                       {"expected_amount_minor": 123}):
            with self.assertRaises(ToolError):
                await self.client.call_tool("attach_expense_pdf", self.pdf | change)
        self.expense["company_id"] = 9
        with self.assertRaises(ToolError):
            await self.client.call_tool("attach_expense_pdf", self.pdf)
        self.assertTrue(all(r.method == "GET" for r in self.calls))

    async def test_edit(self):
        await self.client.call_tool("edit_purchase_expense",
                                    dict(expense_id=1, expected_amount_minor=12345, notes="test"))
        body = json.loads(self.calls[-1].content)
        self.assertEqual((body["amount"], body["exchange_rate"]), (12345, "1.25"))
        self.assertNotIn("taxes", body)

    async def test_supplier(self):
        args = dict(name="example", currency_id=2, payment_terms=7)
        with self.assertRaises(ToolError):
            await self.client.call_tool("create_supplier", {"supplier": args})
        args["name"] = "Other"
        await self.client.call_tool("create_supplier", {"supplier": args})
        self.assertEqual(json.loads(self.calls[-1].content), args)

    async def test_bill(self):
        args = dict(supplier_id=8, reference="OLD", currency_id=2, exchange_rate="1",
                    document_date="2026-01-02", due_date="2026-01-03",
                    items=[dict(description="test", price=12345, quantity="1", expense_category_id=4)])
        with self.assertRaises(ToolError):
            await self.client.call_tool("create_bill_draft", args)
        with self.assertRaises(ToolError):
            await self.client.call_tool("create_bill_draft", args | {"reference": "NEW", "due_date": "2025-01-01"})
        await self.client.call_tool("create_bill_draft", args | {"reference": "NEW"})
        body = json.loads(self.calls[-1].content)
        self.assertEqual(body["status"], "DRAFT")
        self.assertEqual(body["items"][0]["price"], 12345)

    async def test_statement(self):
        data = 'Datum zaúčtování,Částka,Měna,Název protiúčtu\n01.02.2026,"-123,45",CZK,Demo\n'
        encoded = encode(data.encode("utf-16"))
        self.assertEqual(list(parse_statement(encoded)), [("2026-02-01", 12345, "Demo")])
        result = await self.client.call_tool("reconcile_george_csv",
                                             dict(csv_base64=encoded, czk_currency_id=2))
        self.assertIn("candidate_ids", str(result.content))
        self.assertEqual([r.method for r in self.calls], ["GET"])

    async def test_bill_pdf(self):
        args = dict(bill_id=3, expected_reference="ABC", filename="x.pdf", pdf_base64=self.pdf["pdf_base64"])
        await self.client.call_tool("attach_bill_pdf", args)
        self.assertEqual(self.calls[-1].method, "POST")
        with self.assertRaises(ToolError):
            await self.client.call_tool("attach_bill_pdf", args | {"expected_reference": "OTHER"})
        self.assertEqual(self.calls[-1].method, "GET")

    async def test_download(self):
        result = await self.client.call_tool("download_purchase_pdf", {"expense_id": 1})
        self.assertIn(self.pdf["pdf_base64"], str(result.content))

    async def test_missing_company(self):
        with patch.dict(os.environ, INVOICESHELF_COMPANY_ID=""):
            with self.assertRaises(ToolError):
                await self.client.call_tool("get_supplier", {"supplier_id": 1})
        self.assertFalse(self.calls)

    async def test_token_reset(self):
        seen = []

        async def handler(*args):
            seen.append(main.get_user_token())

        middleware = main.AuthMiddleware(handler)
        for headers in ([(b"authorization", b"Bearer other")], []):
            await middleware({"type": "http", "headers": headers}, None, None)
        self.assertEqual(seen, ["other", None])
        self.assertEqual(main.get_user_token(), "test")

    async def test_original_update_keeps_currency(self):
        backend = main.get_client()
        backend._bootstrap_seeded = True
        backend._currencies_by_id = {2: {"precision": 2}}
        await self.client.call_tool("update_expense", {"id": 1, "notes": "edited"})
        sent = json.loads(self.calls[-1].content)
        self.assertEqual(sent["amount"], 12345)
        self.assertEqual(sent["currency_id"], 2)
        self.assertEqual(sent["exchange_rate"], "1.25")
        self.assertNotIn("taxes", sent)

    async def test_mismatched_list_company(self):
        self.expense["company_id"] = 9
        with self.assertRaises(ToolError):
            await self.client.call_tool("reconcile_george_csv", {
                "csv_base64": base64.b64encode(
                    "Datum zaúčtování,Částka,Měna,Název protiúčtu\n01.02.2026,-123.45,CZK,A".encode()
                ).decode(), "czk_currency_id": 2})
        self.assertEqual(len(self.calls), 1)

    async def test_invalid_headers_are_rejected(self):
        async def handler(*args):
            self.fail("Invalid credentials reached the application")

        async def send(message):
            if "status" in message:
                self.assertEqual(message["status"], 401)
                statuses.append(message["status"])

        statuses = []
        for values in ([b"Bearer a", b"Bearer b"], [b"Bearer "], [b"Bearer "+bytes([255])]):
            await main.AuthMiddleware(handler)(
                {"type": "http", "headers": [(b"authorization", v) for v in values]}, None, send)
        self.assertEqual(len(statuses), 3)
        self.assertEqual(main.get_user_token(), "test")
