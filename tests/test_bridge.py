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
