"""InvoiceShelf 3.x purchases. Use raw minor units throughout this module."""
import base64
import csv
import io
import os
import re
from collections import Counter
from datetime import datetime
from decimal import Decimal

import httpx
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field, PositiveInt


class Address(BaseModel):
    model_config = ConfigDict(extra="forbid")
    address_street_1: str
    city: str
    zip: str
    country_id: PositiveInt
    address_street_2: str | None = None
    state: str | None = None


class Supplier(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    currency_id: PositiveInt
    payment_terms: int = Field(ge=0, le=3650)
    tax_id: str | None = None
    email: str | None = None
    phone: str | None = None
    website: str | None = None
    notes: str | None = None
    contact_name: str | None = None
    expense_category_id: PositiveInt | None = None
    addresses: list[Address] | None = None


class Line(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = Field(min_length=1)
    expense_category_id: PositiveInt
    tax_type_ids: list[PositiveInt] = Field(default_factory=list, max_length=10)
    quantity: Decimal = Field(gt=0, decimal_places=2)
    price: int = Field(ge=0, strict=True, description="Unit price in minor currency units")


def company():
    value = os.getenv("INVOICESHELF_COMPANY_ID", "")
    if not re.fullmatch("[1-9][0-9]*", value):
        raise ValueError("Configure INVOICESHELF_COMPANY_ID for this instance")
    return int(value)


def parse_statement(encoded):
    if len(encoded) > 2_000_000:
        raise ValueError("Statement too large")
    raw = base64.b64decode(encoded, validate=True)
    data = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    reader = csv.DictReader(io.StringIO(data))
    if not {"Datum zaúčtování", "Částka", "Měna", "Název protiúčtu"} <= set(reader.fieldnames or []):
        raise ValueError("Expected George CSV with Czech headers")
    for row in reader:
        amount = Decimal("".join(row["Částka"].split()).replace(",", "."))
        if row["Měna"] != "CZK" or not amount.is_finite() or amount != amount.quantize(Decimal(".01")):
            raise ValueError("Expected CZK amounts with at most two decimal places")
        if amount < 0:
            yield (datetime.strptime(row["Datum zaúčtování"], "%d.%m.%Y").date().isoformat(),
                   int(-amount * 100), row["Název protiúčtu"])


def register(mcp, client, token):
    read = mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    write = mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True))

    async def api(method, path, **kwargs):
        key = token()
        if not key:
            raise ValueError("Bearer token required")
        company()
        result = await client().request(method, "/api/v1/" + path, key, convert_money=False, **kwargs)
        data = result.get("data", result) if isinstance(result, dict) else result
        for row in data if isinstance(data, list) else [data]:
            if isinstance(row, dict) and "company_id" in row and int(row["company_id"]) != company():
                raise ValueError("Resource or company mismatch")
        return result

    async def record(path):
        result = (await api("GET", path))["data"]
        if result["id"] != int(path.split("/")[-1]) or int(result.get("company_id", company())) != company():
            raise ValueError("Resource or company mismatch")
        return result

    async def rows(path, **filters):
        for page in range(1, 101):
            result = await api("GET", path, params={**filters, "limit": 100, "page": page})
            for row in result["data"]:
                yield row
            if page >= result["meta"]["last_page"]:
                return
        raise ValueError("Too many results to check safely")

    @read
    async def lookup_ares(ico: str) -> dict:
        """Look up a Czech IČO in public ARES. Only the eight digits leave this server."""
        if not re.fullmatch("[0-9]{8}", ico):
            raise ValueError("Expected eight digits")
        async with httpx.AsyncClient(timeout=12) as http:
            response = await http.get("https://ares.gov.cz/ekonomicke-subjekty-v-be/rest/ekonomicke-subjekty/" + ico)
            response.raise_for_status()
            item = response.json()
        return {k: item.get(k) for k in ("ico", "dic", "obchodniJmeno", "sidlo", "datumZaniku")}

    @read
    async def list_suppliers(search: str = "", page: PositiveInt = 1) -> dict:
        """Search suppliers by name. Balances are in minor units."""
        return await api("GET", "suppliers", params={"search": search, "page": page})

    @read
    async def get_supplier(supplier_id: PositiveInt) -> dict:
        """Read a supplier before editing it."""
        return await record(f"suppliers/{supplier_id}")

    async def check_supplier(values, exclude=None):
        def norm(value):
            return "".join((value or "").casefold().split())
        async for row in rows("suppliers"):
            if row["id"] == exclude:
                continue
            if norm(row["name"]) == norm(values["name"]) or (
                norm(values.get("tax_id")) and norm(row.get("tax_id")) == norm(values["tax_id"])
            ):
                raise ValueError(f"Possible duplicate supplier {row['id']}")

    @write
    async def create_supplier(supplier: Supplier) -> dict:
        """Create a supplier after checking name and tax ID for duplicates."""
        values = supplier.model_dump(exclude_none=True)
        await check_supplier(values)
        return await api("POST", "suppliers", json=values)

    @write
    async def update_supplier(supplier_id: PositiveInt, expected_name: str, supplier: Supplier) -> dict:
        """Update a supplier. Supply current required fields. Omitted optional fields are preserved."""
        path = f"suppliers/{supplier_id}"
        current = await record(path)
        if current["name"] != expected_name:
            raise ValueError("Supplier changed")
        values = {k: current[k] for k in (*Supplier.model_fields, "enabled") if k in current}
        values.update(supplier.model_dump(exclude_unset=True))
        await check_supplier(values, supplier_id)
        return await api("PUT", path, json=values)

    @read
    async def list_bills(supplier_id: PositiveInt | None = None, page: PositiveInt = 1) -> dict:
        """List purchase bills in minor units."""
        params = {"page": page}
        if supplier_id:
            params["supplier_id"] = supplier_id
        return await api("GET", "bills", params=params)

    @read
    async def get_bill(bill_id: PositiveInt) -> dict:
        """Read a purchase bill in minor units."""
        return await record(f"bills/{bill_id}")

    @write
    async def create_bill_draft(supplier_id: PositiveInt, reference: str, currency_id: PositiveInt,
                                document_date: str, due_date: str, items: list[Line],
                                exchange_rate: Decimal, notes: str = "", tax_included: bool = False) -> dict:
        """Create a DRAFT only. ISO dates, positive FX rate, prices in minor units, optional purchase tax IDs.
        Check existing expenses first. Do not book a previously recorded expense again.
        """
        if not reference.strip() or not items or not exchange_rate.is_finite() or exchange_rate <= 0:
            raise ValueError("Reference, lines and positive rate required")
        issued, due = (datetime.strptime(d, "%Y-%m-%d").date() for d in (document_date, due_date))
        if due < issued or issued.isoformat() != document_date or due.isoformat() != due_date:
            raise ValueError("Expected ISO dates with due date on or after issue date")
        async for bill in rows("bills", supplier_id=supplier_id):
            if (bill.get("reference") or "").strip().casefold() == reference.strip().casefold():
                raise ValueError("Duplicate supplier reference")
        return await api("POST", "bills", json={
            "supplier_id": supplier_id, "reference": reference.strip(), "currency_id": currency_id,
            "document_date": document_date, "due_date": due_date, "exchange_rate": str(exchange_rate),
            "items": [line.model_dump(mode="json") for line in items], "notes": notes, "status": "DRAFT",
            "tax_included": tax_included,
        })

    async def expense(expense_id, expected_amount_minor):
        item = await record(f"expenses/{expense_id}")
        if item["amount"] != expected_amount_minor or int(item["company_id"]) != company():
            raise ValueError("Check company and gross amount in minor units")
        return item

    def required(item):
        return {k: item[k] for k in ("expense_date", "expense_category_id", "amount", "currency_id", "exchange_rate")}

    @write
    async def edit_purchase_expense(expense_id: PositiveInt, expected_amount_minor: PositiveInt,
                                    supplier_id: PositiveInt | None = None,
                                    category_id: PositiveInt | None = None, notes: str | None = None) -> dict:
        """Set supplier, category or notes without changing money. Expected gross is in minor units."""
        item = await expense(expense_id, expected_amount_minor)
        values = required(item)
        if supplier_id:
            await record(f"suppliers/{supplier_id}")
            values["supplier_id"] = supplier_id
        if category_id:
            values["expense_category_id"] = category_id
        if notes is not None:
            values["notes"] = notes
        if not supplier_id and not category_id and notes is None:
            raise ValueError("No changes requested")
        return await api("PUT", f"expenses/{expense_id}", json=values)

    def decode_pdf(filename, pdf_base64):
        if not re.fullmatch(r"[\w ().-]{1,160}\.pdf", filename, re.I) or len(pdf_base64) > 13_333_336:
            raise ValueError("Invalid PDF filename or size")
        content = base64.b64decode(pdf_base64, validate=True)
        if len(content) > 10_000_000 or not content.startswith(b"%PDF-") or b"%%EOF" not in content[-1024:]:
            raise ValueError("Expected a PDF")
        return content

    @write
    async def attach_bill_pdf(bill_id: PositiveInt, expected_reference: str,
                              filename: str, pdf_base64: str) -> dict:
        """Attach the first PDF to a bill only if its reference matches."""
        content = decode_pdf(filename, pdf_base64)
        bill = await record(f"bills/{bill_id}")
        if not expected_reference.strip() or bill.get("reference") != expected_reference or bill.get("attachments") != []:
            raise ValueError("Check bill reference and existing attachments")
        return await api("POST", f"bills/{bill_id}/attachments",
                         files={"file": (filename, content, "application/pdf")})

    @read
    async def download_purchase_pdf(expense_id: PositiveInt | None = None,
                                    bill_id: PositiveInt | None = None,
                                    attachment_id: PositiveInt | None = None) -> dict:
        """Return PDF bytes as base64. Provide expense_id OR bill_id and attachment_id."""
        if expense_id and not bill_id and not attachment_id:
            path = f"expenses/{expense_id}/show/receipt"
        elif not expense_id and bill_id and attachment_id:
            path = f"bills/{bill_id}/attachments/{attachment_id}"
        else:
            raise ValueError("Select exactly one receipt or bill attachment")
        result = await api("GET", path, pdf_response=True)
        decode_pdf("receipt.pdf", result["pdf_base64"])
        return result

    @write
    async def attach_expense_pdf(expense_id: PositiveInt, expected_amount_minor: PositiveInt,
                                 filename: str, pdf_base64: str) -> dict:
        """Attach one base64 PDF (max 10 MB) to an expense with no receipt. Never use a URL."""
        content = decode_pdf(filename, pdf_base64)
        item = await expense(expense_id, expected_amount_minor)
        if any(item.get(k) for k in ("attachment_receipt", "attachment_receipt_url", "attachment_receipt_meta")):
            raise ValueError("Receipt already exists")
        await api("POST", f"expenses/{expense_id}", data={"_method": "PUT", **required(item)},
                  files={"attachment_receipt": (filename, content, "application/pdf")})
        saved = await expense(expense_id, expected_amount_minor)
        if not (saved.get("attachment_receipt") or saved.get("attachment_receipt_meta")):
            raise ValueError("Upload not verified. Inspect the expense before retrying")
        return {"expense_id": expense_id, "receipt": saved.get("attachment_receipt_meta"), "attached": True}

    @read
    async def reconcile_george_csv(csv_base64: str, czk_currency_id: PositiveInt) -> list[dict]:
        """Preview George CZK debits against expenses by date and amount. No writes or automatic matches."""
        debits = list(parse_statement(csv_base64))
        counts = Counter((d, a) for d, a, _ in debits)
        matches = {}
        async for item in rows("expenses"):
            if int(item["currency_id"]) == czk_currency_id:
                key = (item["expense_date"][:10], int(item["amount"]))
                matches.setdefault(key, []).append(item["id"])
        return [{"date": d, "amount_minor": a, "counterparty": name,
                 "candidate_ids": matches.get((d, a), []), "same_date_amount_count": counts[d, a]}
                for d, a, name in debits]

    if os.getenv("INTAKE_ROOT"):
        from . import intake
        intake.register(read, write, token, attach_expense_pdf, reconcile_george_csv)
