import os
import unittest
from unittest.mock import patch
from src.extract import parse
from src.intake import add, database
import tempfile


class ExtractTests(unittest.TestCase):
    def test_invoice(self):
        for vendor in ("OpenAI", "DigitalOcean", "Twilio", "Stripe"):
            data = parse(f"Supplier: {vendor}\nBill to: Test\nInvoice number: A-1234\nTotal: USD 1,232.10")
            self.assertEqual((data['vendor'], data['reference'], data['gross_minor'], data['currency']),
                             (vendor, "A-1234", 123210, "USD"))

    def test_usage_invoice(self):
        data = parse("Twilio Inc.\nInvoice Amount \nin USD\n$14.87\nNo payment due\n"
                     "Invoice Number\nEX-01\nInvoice for Example\nSubtotal $12.30")
        self.assertEqual((data["reference"], data["buyer"], data["currency"], data["gross_minor"]),
                         ("EX-01", "Example", "USD", 1487))
        self.assertNotIn("gross_minor", parse("Subtotal $12.30"))
        self.assertEqual(parse("Subtotal $12.30\nTotal due $14.87")["gross_minor"], 1487)

    def test_czech(self):
        fields = parse("0123456789Faktura\nOdběratel\nTest\nIČ: 12345678\nK úhradě\n12 345,60 Kč")
        self.assertEqual(fields["buyer_ico"], "12345678")
        self.assertEqual(fields["gross_minor"], 1234560)

    def test_block(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, INTAKE_ROOT=tmp,
                INTAKE_BUYER_ICO="22222222", INVOICESHELF_COMPANY_ID="2"), patch("src.extract.inspect_pdf",
                return_value={"fields": {"buyer_ico":"11111111"}}):
            with self.assertRaisesRegex(ValueError, "Wrong buyer"):
                add("2026-01","test.pdf",b"%PDF-1.4\n%%EOF","test")
            with database() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM docs").fetchone()[0], 0)
