import os
import base64
import unittest
import tempfile
from unittest.mock import patch
from src.bridge import dispatch


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, INTAKE_ROOT=folder, INVOICESHELF_COMPANY_ID="2"))
        self.args = dict(company=2, actor=1, period="2026-12")

    def test_company(self):
        with self.assertRaisesRegex(ValueError, "company_mismatch"):
            dispatch(dict(self.args, action="queue", company=3))

    def test_statement(self):
        csv = "Datum zaúčtování,Částka,Měna,Název protiúčtu\n" + "31.12.2026,-123.45,CZK,Vendor\n"*2
        req = dict(self.args, action="upload",format="csv",payload=base64.b64encode(csv.encode()).decode())
        first = dispatch(req)
        self.assertTrue(dispatch(req)["duplicate"])
        self.assertEqual(len(dispatch(dict(self.args,action="queue"))["documents"]),1)
        args = dict(self.args,id=first["id"])
        rows = dispatch(dict(args,action="statement"))["debits"]
        self.assertEqual([x["count"] for x in rows],[2,2])
        dispatch(dict(args,action="review",decision="rejected",note="fixture"))
        with self.assertRaises(ValueError):
            dispatch(dict(args,action="statement"))

    def test_duplicate_after_reservation_and_link(self):
        with patch("src.extract.inspect_pdf", return_value={}):
            first, second = [dispatch(dict(self.args, action="upload", format="pdf",
                             payload=base64.b64encode(b"%PDF-1.4%%EOF" + tail).decode()))["id"]
                             for tail in (b"", b" ")]
        review = dict(self.args, action="review", decision="reviewed", note="fixture",
                      vendor="Test", reference="Test-1", id=first)
        with self.assertRaises(ValueError):
            dispatch(dict(review, vendor=" unknown "))
        dispatch(review)
        for action in ("reserve", "complete"):
            dispatch(dict(self.args, action=action, id=first, expense_id=3,
                          currency="CZK", amount_minor=100, reference="Test-1"))
            with self.assertRaisesRegex(ValueError, "already reviewed"):
                dispatch(dict(review, id=second, vendor=" TEST ", reference="test-1"))

    def test_receipt_recovery(self):
        def upload(content):
            return dispatch(dict(self.args, action="upload",format="pdf",
                                 payload=base64.b64encode(content).decode()))["id"]
        with patch("src.extract.inspect_pdf",return_value={"fields":{"gross_minor":12345,"currency":"CZK"}}):
            key = upload(b"%PDF-1.4\n%%EOF")
            other = upload(b"%PDF-1.4\n%%EOF\n")
        args = dict(self.args,action="reserve",amount_minor=12345,currency="CZK",id=key,expense_id=1,reference="T")
        self.assertEqual(dispatch(args)["error"],"review_required")
        for doc,ref in [(key,"T"),(other,"X")]:
            dispatch(dict(self.args,action="review",id=doc,reference=ref,vendor="Test",note="fixture",decision="reviewed"))
        self.assertIn("error",dispatch(dict(args,amount_minor=5)))
        self.assertIn("error",dispatch(dict(args,currency="USD")))
        self.assertIn("error",dispatch(dict(args,reference="wrong")))
        self.assertIn("payload",dispatch(args))
        self.assertEqual(dispatch(dict(args,id=other,reference="X"))["error"],"expense_taken")
        self.assertIn("error",dispatch(dict(args,expense_id=2)))
        self.assertIn("payload",dispatch(args))
        self.assertTrue(dispatch(dict(args,action="complete"))["linked"])
        self.assertTrue(dispatch(args)["linked"])
        self.assertIn("error",dispatch(dict(args,expense_id=3)))
