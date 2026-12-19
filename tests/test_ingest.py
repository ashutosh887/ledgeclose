"""PDF ingestion: Textract and Bedrock are stubbed; nothing here touches the network."""
import json
import os

import pytest

os.environ["LEDGECLOSE_OFFLINE"] = "1"

from ledgeclose import ingest, llm, skills  # noqa: E402
from ledgeclose.records import Close  # noqa: E402

GSTIN = "29ABCDE1234F1Z5"


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv("LEDGECLOSE_OFFLINE", "1")


def field(typ, label, value, conf=99.0):
    f = {"Type": {"Text": typ}, "ValueDetection": {"Text": value, "Confidence": conf}}
    if label:
        f["LabelDetection"] = {"Text": label, "Confidence": conf}
    return f


def response(total="11800.00", gstin=GSTIN, qty="10", price="1000.00", notes="", conf=99.0):
    summary = [
        field("INVOICE_RECEIPT_ID", "Invoice No.", "INV-7"),
        field("INVOICE_RECEIPT_DATE", "Dated", "2026-11-05"),
        field("PO_NUMBER", "Buyer's Order No.", "PO-1"),
        field("VENDOR_GST_NUMBER", "GSTIN/UIN:", gstin, conf),
        field("SUBTOTAL", "Taxable Value", "10000.00"),
        field("TAX", "IGST @ 18%", "1800.00"),
        field("TAX", "Total GST (18%)", "1800.00"),
        field("TOTAL", "Total Invoice Value", total, conf),
        field("OTHER", "Vendor Code", "V001"),
        field("OTHER", "Buyer Code", "C01"),
        field("OTHER", "A/c No.:", "123456789012"),
        field("OTHER", "IFSC Code:", "HDFC0001234"),
    ]
    lines = ["TAX INVOICE", "Invoice No.", "INV-7", "Dated", "2026-11-05", f"GSTIN/UIN: {gstin}", "PO-1", "Vendor Code", "V001",
             "Buyer Code", "C01", "Frames", qty, price, "10000.00", "IGST @ 18%", "1800.00", "Total GST (18%)", "Total Invoice Value", total,
             "A/c No.: 123456789012", "IFSC Code: HDFC0001234"]
    if notes:
        summary.append(field("OTHER", "Remarks:", notes))
        lines.append(f"Remarks: {notes}")
    item = {"LineItemExpenseFields": [field("ITEM", None, "Frames"), field("QUANTITY", None, qty), field("UNIT_PRICE", None, price),
                                      field("PRICE", None, "10000.00")]}
    return {"DocumentMetadata": {"Pages": 1},
            "ExpenseDocuments": [{"SummaryFields": summary, "LineItemGroups": [{"LineItems": [item]}],
                                  "Blocks": [{"BlockType": "LINE", "Text": t, "Confidence": conf} for t in lines]}]}


@pytest.fixture
def pdf(tmp_path):
    p = tmp_path / "hinv0001.pdf"
    p.write_bytes(b"%PDF-1.4 stub")
    return p


def model_says(monkeypatch, payload: dict):
    def fake(tier, system, user, max_tokens, budget=None):
        return llm.LLMResult(text=json.dumps(payload), model_id="stub", ok=True, cost_usd=0.0003, tier=tier)
    monkeypatch.setattr(ingest.llm, "call", fake)


GOOD_MODEL = {"invoice_no": "INV-7", "invoice_date": "2026-11-05", "po_id": "PO-1", "vendor_code": "V001", "buyer_code": "C01",
              "vendor_gstin": GSTIN, "qty": "10", "unit_price": "1000.00", "taxable_amount": "10000.00", "gst_rate": "18",
              "gst_type": "IGST", "gst_amount": "1800.00", "total_amount": "11800.00", "bank_account": "123456789012",
              "ifsc": "HDFC0001234", "notes": ""}


def test_maps_textract_fields_onto_invoice_columns(pdf):
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: response(notes="Partial shipment 2 of 3"))
    assert list(row) == ingest.OUT_COLS
    assert row["invoice_id"] == "HINV0001"
    assert (row["invoice_no"], row["vendor_id"], row["company_id"], row["po_id"]) == ("INV-7", "V001", "C01", "PO-1")
    assert (row["qty"], row["unit_price"], row["taxable_amount"], row["gst_rate"], row["gst_amount"], row["total_amount"]) == \
           ("10", "1000.00", "10000.00", "18", "1800.00", "11800.00")
    assert (row["gst_type"], row["vendor_gstin"], row["bank_account"], row["ifsc"]) == ("IGST", GSTIN, "123456789012", "HDFC0001234")
    assert row["notes"] == "Partial shipment 2 of 3"
    assert row["extraction_ok"] == "True", row["extraction_reason"]


def test_model_and_rules_agree(pdf, monkeypatch):
    model_says(monkeypatch, GOOD_MODEL)
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: response())
    assert row["extraction_ok"] == "True", row["extraction_reason"]


def test_totals_that_do_not_add_up_are_flagged(pdf):
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: response(total="18800.00"))
    assert row["extraction_ok"] == "False"
    assert "taxable + GST" in row["extraction_reason"]


def test_qty_times_price_mismatch_is_flagged(pdf):
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: response(qty="11"))
    assert row["extraction_ok"] == "False" and "qty x price" in row["extraction_reason"]


def test_readers_disagree_on_a_critical_field(pdf, monkeypatch):
    model_says(monkeypatch, {**GOOD_MODEL, "total_amount": "11,900.00"})
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: response())
    assert row["extraction_ok"] == "False" and "readers disagree on total_amount" in row["extraction_reason"]


def test_model_value_not_on_the_page_is_blanked_and_flagged(pdf, monkeypatch):
    model_says(monkeypatch, {**GOOD_MODEL, "bank_account": "999988887777"})  # rules found 123456789012 -> conflict
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: response())
    assert row["extraction_ok"] == "False"
    resp = response()
    resp["ExpenseDocuments"][0]["SummaryFields"] = [f for f in resp["ExpenseDocuments"][0]["SummaryFields"]
                                                    if (f.get("LabelDetection") or {}).get("Text") != "A/c No.:"]
    resp["ExpenseDocuments"][0]["Blocks"] = [b for b in resp["ExpenseDocuments"][0]["Blocks"] if "A/c" not in b["Text"]]
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: resp)
    assert row["bank_account"] == "" and row["extraction_ok"] == "False"
    assert "bank_account not found in the OCR text" in row["extraction_reason"]


def test_low_confidence_is_flagged(pdf):
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: response(conf=55.0))
    assert row["extraction_ok"] == "False" and "low OCR confidence" in row["extraction_reason"]


def test_gstin_repair_only_when_it_matches_the_vendor_master(pdf):
    real, misread = "24KXYGI4367O2Z5", "24KXYG1436702Z5"  # OCR read I as 1 and O as 0 in PAN letter slots
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: response(gstin=misread), known_gstins={real})
    assert row["vendor_gstin"] == real and row["extraction_ok"] == "True", row["extraction_reason"]
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: response(gstin=misread), known_gstins={"07ZZZZZ0000Z1Z1"})
    assert row["vendor_gstin"] == misread and row["extraction_ok"] == "False" and "malformed" in row["extraction_reason"]


def test_offline_makes_no_network_call(pdf, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network called")
    monkeypatch.setattr(ingest, "_textract", boom)
    monkeypatch.setattr(llm, "_bedrock", boom)
    row = ingest.extract_invoice(pdf, llm.Budget(1.0))
    assert row["extraction_ok"] == "False" and "offline" in row["extraction_reason"]
    # with a stubbed Textract, the model step is skipped offline and code mapping still runs
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: response())
    assert row["extraction_ok"] == "True"


def test_multi_page_is_held(pdf):
    resp = response()
    resp["DocumentMetadata"]["Pages"] = 3
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: resp)
    assert row["extraction_ok"] == "False" and "pages" in row["extraction_reason"]


def test_textract_error_is_held(pdf):
    def err(b):
        raise RuntimeError("throttled")
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=err)
    assert row["extraction_ok"] == "False" and "textract error" in row["extraction_reason"]


def test_clean_and_json_helpers():
    assert ingest.clean("bank_account", "481986311556211,") == "481986311556211"
    assert ingest.clean("unit_price", ".10143.06") == "10143.06"
    assert ingest.clean("unit_price", "Rs.10143.06") == "10143.06"
    assert ingest._parse_json('```json\n{"qty": "2"}\n```') == {"qty": "2"}
    assert ingest._parse_json("no json") is None


def test_validate_record_holds_an_untrusted_extraction():
    c = Close({})
    f = skills.validate_record(c, {"invoice_id": "X", "extraction_ok": "False", "extraction_reason": "qty x price 10 != taxable 11"})
    assert not f.ok and f.code == "extraction" and "qty x price" in f.detail


def test_trace_records_cost_and_steps(pdf, tmp_path, monkeypatch):
    from ledgeclose.trace import Trace
    model_says(monkeypatch, GOOD_MODEL)
    tr = Trace(tmp_path / "t.jsonl", "r1")
    ingest.extract_invoice(pdf, llm.Budget(1.0), tr, textract=lambda b: response())
    tr.close()
    steps = [json.loads(l) for l in (tmp_path / "t.jsonl").read_text().splitlines()]
    names = [s["step"] for s in steps]
    assert names == ["textract_analyze_expense", "map_rules", "map_model", "extraction_verdict"]
    assert steps[0]["cost_usd"] == ingest.TEXTRACT_USD_PER_PAGE and "list price" in steps[0]["output"]["price_basis"]
    assert steps[2]["cost_usd"] == 0.0003


# ---------------------------------------------------------------- multi-page: asynchronous Textract
def _two_page_pdf(tmp_path):
    from reportlab.pdfgen import canvas
    p = tmp_path / "hinv0002.pdf"
    c = canvas.Canvas(str(p))
    c.drawString(72, 720, "TAX INVOICE page 1")
    c.showPage()
    c.drawString(72, 720, "page 2: totals")
    c.showPage()
    c.save()
    return p


def _split(resp):
    """The same invoice as Textract returns it for two pages: header on one expense document, totals on the next."""
    doc = resp["ExpenseDocuments"][0]
    head = [f for f in doc["SummaryFields"] if f["Type"]["Text"] in ("INVOICE_RECEIPT_ID", "INVOICE_RECEIPT_DATE", "PO_NUMBER",
                                                                     "VENDOR_GST_NUMBER", "OTHER")]
    tail = [f for f in doc["SummaryFields"] if f not in head]
    return {"DocumentMetadata": {"Pages": 2}, "JobId": "job-1",
            "ExpenseDocuments": [{"SummaryFields": head, "LineItemGroups": doc["LineItemGroups"], "Blocks": doc["Blocks"][:12]},
                                 {"SummaryFields": tail, "LineItemGroups": [], "Blocks": doc["Blocks"][12:]}]}


def test_count_pages(tmp_path):
    assert ingest.count_pages(_two_page_pdf(tmp_path).read_bytes()) == 2
    assert ingest.count_pages(b"not a pdf") is None


def test_multi_page_goes_async_and_passes_the_same_checks(tmp_path, monkeypatch):
    model_says(monkeypatch, GOOD_MODEL)
    pdf = _two_page_pdf(tmp_path)
    calls = []

    def sync(b):
        raise AssertionError("a 2-page PDF must not go to the sync API")

    def async_(b, name):
        calls.append(name)
        return _split(response())
    tr_steps = []

    class Tr:
        def step(self, *a, **k):
            tr_steps.append(a[1])
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), Tr(), textract=sync, textract_async=async_)
    assert calls == ["hinv0002.pdf"]
    assert row["extraction_ok"] == "True", row["extraction_reason"]
    assert row["total_amount"] == "11800.00" and row["invoice_no"] == "INV-7" and row["bank_account"] == "123456789012"
    assert "textract_start_expense_analysis" in tr_steps and "map_model" in tr_steps


def test_multi_page_async_failure_is_held(tmp_path):
    def boom(b, name):
        raise ingest.AsyncTextractError("job x not done after 120 s")
    row = ingest.extract_invoice(_two_page_pdf(tmp_path), llm.Budget(1.0), textract=lambda b: response(), textract_async=boom)
    assert row["extraction_ok"] == "False" and "asynchronous Textract failed" in row["extraction_reason"]


def test_multi_page_async_still_runs_the_cross_checks(tmp_path, monkeypatch):
    model_says(monkeypatch, {**GOOD_MODEL, "total_amount": "18800.00"})
    row = ingest.extract_invoice(_two_page_pdf(tmp_path), llm.Budget(1.0), textract=lambda b: response(),
                                 textract_async=lambda b, n: _split(response(total="18800.00")))
    assert row["extraction_ok"] == "False" and "!= total" in row["extraction_reason"]


def test_sync_refusal_falls_back_to_async(pdf, monkeypatch):
    model_says(monkeypatch, GOOD_MODEL)

    class Unsupported(Exception):
        response = {"Error": {"Code": "UnsupportedDocumentException"}}

    def sync(b):
        raise Unsupported("multi-page")
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=sync, textract_async=lambda b, n: _split(response()))
    assert row["extraction_ok"] == "True", row["extraction_reason"]


class _FakeTextract:
    def __init__(self, statuses, pages=None):
        self.statuses, self.started, self.pages = list(statuses), [], pages or [_split(response())]

    def start_expense_analysis(self, DocumentLocation):
        self.started.append(DocumentLocation["S3Object"])
        return {"JobId": "job-9"}

    def get_expense_analysis(self, JobId, MaxResults, NextToken=None):
        st = self.statuses.pop(0) if self.statuses else "SUCCEEDED"
        if st != "SUCCEEDED":
            return {"JobStatus": st, "StatusMessage": "bad scan"}
        i = int(NextToken or 0)
        page = self.pages[i]
        out = {"JobStatus": "SUCCEEDED", "DocumentMetadata": page["DocumentMetadata"], "ExpenseDocuments": page["ExpenseDocuments"]}
        if i + 1 < len(self.pages):
            out["NextToken"] = str(i + 1)
        return out


class _FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body, **kw):
        assert kw.get("ServerSideEncryption") == "AES256"
        self.objects[(Bucket, Key)] = Body

    def delete_object(self, Bucket, Key):
        self.objects.pop((Bucket, Key))


def test_async_client_polls_joins_pages_and_deletes_the_upload():
    r1 = _split(response())
    second = {"DocumentMetadata": {"Pages": 2}, "ExpenseDocuments": [r1["ExpenseDocuments"][1]]}
    first = {"DocumentMetadata": {"Pages": 2}, "ExpenseDocuments": [r1["ExpenseDocuments"][0]]}
    tx, s3, slept = _FakeTextract(["IN_PROGRESS", "IN_PROGRESS"], [first, second]), _FakeS3(), []
    out = ingest.analyze_expense_async(b"%PDF", "a b.pdf", client=tx, s3=s3, bucket="bkt", sleep=slept.append)
    assert len(out["ExpenseDocuments"]) == 2 and out["JobId"] == "job-9" and len(slept) == 2
    assert tx.started[0]["Bucket"] == "bkt" and tx.started[0]["Name"].endswith("/a_b.pdf")
    assert s3.objects == {}  # the upload is removed


def test_async_client_times_out_and_fails_cleanly():
    t = iter(range(0, 1000, 50))
    s3 = _FakeS3()
    with pytest.raises(ingest.AsyncTextractError, match="not done"):
        ingest.analyze_expense_async(b"%PDF", "x.pdf", client=_FakeTextract(["IN_PROGRESS"] * 99), s3=s3, bucket="b",
                                     timeout_s=120, sleep=lambda s: None, clock=lambda: next(t))
    with pytest.raises(ingest.AsyncTextractError, match="failed"):
        ingest.analyze_expense_async(b"%PDF", "x.pdf", client=_FakeTextract(["FAILED"]), s3=s3, bucket="b", sleep=lambda s: None)
    assert s3.objects == {}
    with pytest.raises(ingest.AsyncTextractError, match="no S3 bucket"):
        os.environ.pop("LEDGECLOSE_RUNS_BUCKET", None)
        import ledgeclose.aws_guards as ag
        orig = ag.load_resources
        ag.load_resources = lambda: {}
        try:
            ingest.analyze_expense_async(b"%PDF", "x.pdf", client=_FakeTextract([]), s3=s3)
        finally:
            ag.load_resources = orig


def test_padded_amount_is_grounded_as_printed(pdf, monkeypatch):
    resp = response(total="11800.0")
    model_says(monkeypatch, {**GOOD_MODEL, "total_amount": "11800.0"})
    row = ingest.extract_invoice(pdf, llm.Budget(1.0), textract=lambda b: resp)
    assert row["total_amount"] == "11800.00" and row["extraction_ok"] == "True", row["extraction_reason"]
