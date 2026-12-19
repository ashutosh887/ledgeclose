"""Render a dataset's invoices.csv rows as Indian GST tax-invoice PDFs, for testing PDF ingestion.

Each PDF prints what the CSV row says, exactly as written (messy amounts, lower-case ids, blank or
broken fields stay broken), so extraction is scored against the row it came from. Three layouts;
about a third are "scanned": rasterised at 150 dpi, rotated up to 1.5 degrees, grey speckle, saved
as an image-only PDF (no text layer). The rupee sign prints as "Rs." (the core PDF fonts have no
rupee glyph); num() reads both the same.

The invoice's own id (invoice_id) is the PDF file name, as an AP inbox would name it. The supplier's
vendor code and the buyer's code are printed on the bill (vendor portals require both); the
supplier and buyer names come from the masters.

Selection: --n invoices, stratified across the labelled problem types (about half planted or dirty,
half clean), plus the earlier original of every duplicate picked, so a duplicate is still a duplicate
in the subset. Written in the dataset's file order.

Usage: uv run python scripts/make_invoice_pdfs.py --data data/hard --out data/pdf_hard --n 40 [--seed 7]
       --layouts two_page --scan-share 0   2-page invoices (totals and bank details on page 2)
Writes <out>/pdfs/<invoice_id>.pdf, <out>/truth.csv (the source rows) and <out>/layouts.csv.
"""
from __future__ import annotations

import argparse
import csv
import io
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Table, TableStyle
from reportlab.lib.styles import ParagraphStyle

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledgeclose.records import num  # noqa: E402

W, H = A4
HSN = {"frames": "9003", "lens blanks": "9001", "display units": "9403", "packaging": "4819", "store fixtures": "9403",
       "contact lens solution": "3307", "POS terminals": "8470", "uniforms": "6203", "courier services": "9968",
       "IT support": "9983", "cleaning services": "9985", "signage": "9405"}
CITY = {"07": "New Delhi", "09": "Noida", "19": "Kolkata", "24": "Ahmedabad", "27": "Mumbai", "29": "Bengaluru", "33": "Chennai",
        "36": "Hyderabad", "32": "Kochi", "06": "Gurugram", "08": "Jaipur", "23": "Indore", "10": "Patna", "21": "Bhubaneswar", "03": "Ludhiana"}


def read(p: Path) -> list[dict]:
    with open(p, newline="") as f:
        return list(csv.DictReader(f))


def show(v: str) -> str:
    """What prints on paper: trimmed, rupee sign as Rs."""
    return str(v or "").replace("₹", "Rs.").strip()


def fmt2(x: float) -> str:
    return f"{x:,.2f}"


# ---------------------------------------------------------------- selection
def norm_no(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s).upper()).lstrip("0")


def select(invoices: list[dict], labels: dict[str, dict], n: int, rng: random.Random) -> list[dict]:
    by_prob = defaultdict(list)
    for i in invoices:
        by_prob[labels.get(i["invoice_id"], {}).get("problem", "none")].append(i)
    planted = [p for p in by_prob if p != "none" and not p.startswith("hn_")]
    clean = [p for p in by_prob if p == "none" or p.startswith("hn_")]
    picked: dict[str, dict] = {}

    def take(pool: list[str], k: int):
        pool = pool[:]
        rng.shuffle(pool)
        while k > 0 and any(by_prob[p] for p in pool):
            for p in pool:
                if k <= 0:
                    break
                cand = [i for i in by_prob[p] if i["invoice_id"] not in picked]
                if cand:
                    picked[rng.choice(cand)["invoice_id"]] = None
                    k -= 1

    take(planted, n // 2)
    take(clean, n - n // 2)
    # a duplicate needs its original in the subset; make room by dropping clean picks
    order = {i["invoice_id"]: k for k, i in enumerate(invoices)}
    byid = {i["invoice_id"]: i for i in invoices}
    for iid in [x for x in picked if labels[x]["problem"] == "duplicate"]:
        d = byid[iid]
        for o in invoices[: order[iid]]:
            same_no = o["vendor_id"].strip().upper() == d["vendor_id"].strip().upper() and norm_no(o["invoice_no"]) == norm_no(d["invoice_no"])
            same_amt = (o["po_id"].strip().upper() == d["po_id"].strip().upper() and o["vendor_id"].strip().upper() == d["vendor_id"].strip().upper()
                        and num(o["total_amount"]) is not None and num(o["total_amount"]) == num(d["total_amount"]))
            if same_no or same_amt:
                if o["invoice_id"] not in picked:
                    drop = next((x for x in picked if labels[x]["problem"] in ("none",) or labels[x]["problem"].startswith("hn_")), None)
                    if drop:
                        picked.pop(drop)
                    picked[o["invoice_id"]] = None
                break
    return sorted((byid[x] for x in picked), key=lambda i: order[i["invoice_id"]])


# ---------------------------------------------------------------- drawing
def tax_rows(inv: dict) -> list[tuple[str, str]]:
    gtype = show(inv["gst_type"]).upper().replace(" ", "")
    rate_s = show(inv["gst_rate"]).rstrip("%")
    rate, gst = num(rate_s), num(inv["gst_amount"])
    if "CGST" in gtype:
        half_r = f"{rate / 2:g}" if rate is not None else rate_s
        half_a = fmt2(gst / 2) if gst is not None else show(inv["gst_amount"])
        rows = [(f"CGST @ {half_r}%", half_a), (f"SGST @ {half_r}%", half_a)]
    else:
        rows = [(f"IGST @ {rate_s}%", show(inv["gst_amount"]))]
    rows.append((f"Total GST ({rate_s}%)", show(inv["gst_amount"])))
    return rows


def ctx_for(inv: dict, vendors: dict, companies: dict, pos: dict) -> dict:
    vid, cid = inv["vendor_id"].strip().upper(), inv["company_id"].strip().upper()
    v = vendors.get(vid) or {}
    c = companies.get(cid) or {}
    po = pos.get(inv["po_id"].strip().upper()) or {}
    vnum = re.sub(r"\D", "", vid) or "000"
    return {
        "vname": v.get("name") or (f"Supplier {int(vnum):03d} Traders" if vid else "Supplier Traders"),
        "vstate": v.get("state_code") or show(inv["vendor_gstin"])[:2] or "29",
        "cname": c.get("name") or "Group Entity Pvt Ltd",
        "cgstin": c.get("gstin") or "",
        "cstate": c.get("state_code") or "",
        "item": po.get("item") or "goods as per order",
    }


def para(text: str, size: float, font: str = "Helvetica") -> Paragraph:
    return Paragraph(text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
                     ParagraphStyle("p", fontName=font, fontSize=size, leading=size * 1.25))


def line_table(inv: dict, x: dict, font: str, grid: bool) -> Table:
    data = [["#", "Description of goods / services", "HSN/SAC", "Qty", "Rate", "Taxable value"],
            ["1", para(x["item"].title(), 8.5, font), HSN.get(x["item"], "9999"), show(inv["qty"]), show(inv["unit_price"]), show(inv["taxable_amount"])]]
    t = Table(data, colWidths=[8 * mm, 70 * mm, 20 * mm, 18 * mm, 28 * mm, 34 * mm])
    st = [("FONT", (0, 0), (-1, -1), font, 8.5), ("FONT", (0, 0), (-1, 0), font + "-Bold" if font != "Times-Roman" else "Times-Bold", 8.5),
          ("ALIGN", (3, 0), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
          ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 5)]
    st += [("GRID", (0, 0), (-1, -1), 0.6, colors.black)] if grid else [("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.black), ("LINEBELOW", (0, -1), (-1, -1), 0.4, colors.grey)]
    if not grid:
        st.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEEEEE")))
    t.setStyle(TableStyle(st))
    return t


def kv_table(rows: list[tuple[str, str]], font: str, widths=(45 * mm, 35 * mm), bold_last=True) -> Table:
    t = Table([[k, v] for k, v in rows], colWidths=list(widths))
    bold = "Times-Bold" if font == "Times-Roman" else font + "-Bold"
    st = [("FONT", (0, 0), (-1, -1), font, 9), ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]
    if bold_last:
        st += [("FONT", (0, -1), (-1, -1), bold, 10), ("LINEABOVE", (0, -1), (-1, -1), 0.8, colors.black)]
    t.setStyle(TableStyle(st))
    return t


def draw_notes(c: canvas.Canvas, inv: dict, x0: float, y: float, font: str, width: float) -> float:
    note = show(inv["notes"])
    if not note:
        return y
    p = para("Remarks: " + note, 8.5, font)
    _, h = p.wrap(width, 60 * mm)
    p.drawOn(c, x0, y - h)
    return y - h - 4 * mm


def footer(c, x, font, y=28 * mm):
    c.setFont(font, 8.5)
    c.drawRightString(W - 18 * mm, y + 14 * mm, f"For {x['vname']}")
    c.drawRightString(W - 18 * mm, y, "Authorised Signatory")
    c.setFont(font, 7)
    c.drawString(18 * mm, 14 * mm, "This is a computer generated invoice. Subject to local jurisdiction.")


def layout_boxed(c: canvas.Canvas, inv: dict, x: dict):
    f = "Helvetica"
    c.setLineWidth(1)
    c.rect(12 * mm, 12 * mm, W - 24 * mm, H - 24 * mm)
    c.setFont("Helvetica-Bold", 14)
    c.drawCentredString(W / 2, H - 22 * mm, "TAX INVOICE")
    c.setFont("Helvetica-Bold", 11)
    c.drawString(18 * mm, H - 32 * mm, x["vname"])
    c.setFont(f, 8.5)
    c.drawString(18 * mm, H - 37 * mm, f"Plot 14, Industrial Area, {CITY.get(x['vstate'], 'Bengaluru')}")
    c.drawString(18 * mm, H - 42 * mm, f"GSTIN/UIN: {show(inv['vendor_gstin'])}")
    c.drawString(18 * mm, H - 47 * mm, f"State Code: {x['vstate']}")
    meta = [("Invoice No.", show(inv["invoice_no"])), ("Dated", show(inv["invoice_date"])), ("Buyer's Order No.", show(inv["po_id"])),
            ("Vendor Code", show(inv["vendor_id"])), ("Buyer Code", show(inv["company_id"]))]
    t = Table([[k, v] for k, v in meta], colWidths=[32 * mm, 45 * mm])
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), f, 8.5), ("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    t.wrapOn(c, 0, 0)
    t.drawOn(c, W - 95 * mm, H - 58 * mm)
    c.line(12 * mm, H - 62 * mm, W - 12 * mm, H - 62 * mm)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(18 * mm, H - 68 * mm, "Buyer (Bill to)")
    c.setFont(f, 8.5)
    c.drawString(18 * mm, H - 73 * mm, x["cname"])
    c.drawString(18 * mm, H - 78 * mm, f"GSTIN/UIN: {x['cgstin']}    Place of Supply: {x['cstate']}")
    lt = line_table(inv, x, f, grid=True)
    _, h = lt.wrapOn(c, 0, 0)
    y = H - 86 * mm - h
    lt.drawOn(c, 18 * mm, y)
    kt = kv_table([("Taxable Value", show(inv["taxable_amount"]))] + tax_rows(inv) + [("Total Invoice Value", show(inv["total_amount"]))], f)
    _, h2 = kt.wrapOn(c, 0, 0)
    kt.drawOn(c, W - 98 * mm, y - h2 - 4 * mm)
    y = y - h2 - 12 * mm
    c.setFont("Helvetica-Bold", 9)
    c.drawString(18 * mm, y, "Company's Bank Details")
    c.setFont(f, 8.5)
    c.drawString(18 * mm, y - 5 * mm, f"A/c No.: {show(inv['bank_account'])}")
    c.drawString(18 * mm, y - 10 * mm, f"IFSC Code: {show(inv['ifsc'])}")
    draw_notes(c, inv, 18 * mm, y - 16 * mm, f, W - 36 * mm)
    footer(c, x, f)


def layout_minimal(c: canvas.Canvas, inv: dict, x: dict):
    f = "Times-Roman"
    c.setFont("Times-Bold", 18)
    c.drawString(18 * mm, H - 25 * mm, x["vname"])
    c.setFont(f, 9)
    c.drawString(18 * mm, H - 31 * mm, f"{CITY.get(x['vstate'], 'Mumbai')}  |  GSTIN {show(inv['vendor_gstin'])}")
    c.setFont("Times-Bold", 22)
    c.setFillColor(colors.HexColor("#444444"))
    c.drawRightString(W - 18 * mm, H - 25 * mm, "Tax Invoice")
    c.setFillColor(colors.black)
    c.setFont(f, 9.5)
    yy = H - 33 * mm
    for k, v in [("Invoice #", inv["invoice_no"]), ("Invoice Date", inv["invoice_date"]), ("PO Reference", inv["po_id"]),
                 ("Supplier Code", inv["vendor_id"]), ("Customer Code", inv["company_id"])]:
        c.drawRightString(W - 50 * mm, yy, k + ":")
        c.drawRightString(W - 18 * mm, yy, show(v))
        yy -= 5 * mm
    c.setFont("Times-Bold", 10)
    c.drawString(18 * mm, H - 45 * mm, "Billed To")
    c.setFont(f, 9.5)
    c.drawString(18 * mm, H - 50 * mm, x["cname"])
    c.drawString(18 * mm, H - 55 * mm, f"GSTIN {x['cgstin']}")
    lt = line_table(inv, x, f, grid=False)
    _, h = lt.wrapOn(c, 0, 0)
    y = H - 68 * mm - h
    lt.drawOn(c, 18 * mm, y)
    kt = kv_table([("Sub Total", show(inv["taxable_amount"]))] + tax_rows(inv) + [("Amount Payable", show(inv["total_amount"]))], f)
    _, h2 = kt.wrapOn(c, 0, 0)
    kt.drawOn(c, W - 98 * mm, y - h2 - 4 * mm)
    y = y - h2 - 12 * mm
    c.setFont(f, 9.5)
    c.drawString(18 * mm, y, f"Bank transfer to: Account Number {show(inv['bank_account'])}, IFSC {show(inv['ifsc'])}")
    draw_notes(c, inv, 18 * mm, y - 6 * mm, f, W - 36 * mm)
    footer(c, x, f)


def layout_compact(c: canvas.Canvas, inv: dict, x: dict):
    f = "Courier"
    c.setFont("Courier-Bold", 12)
    c.drawString(15 * mm, H - 18 * mm, "GST TAX INVOICE  (Original for Recipient)")
    grid = [["Supplier", x["vname"], "Inv No", show(inv["invoice_no"])],
            ["GSTIN", show(inv["vendor_gstin"]), "Inv Date", show(inv["invoice_date"])],
            ["Recipient", x["cname"], "P.O. No", show(inv["po_id"])],
            ["Recipient GSTIN", x["cgstin"], "Vendor Code", show(inv["vendor_id"])],
            ["Bank A/c", show(inv["bank_account"]), "Buyer Code", show(inv["company_id"])],
            ["IFSC", show(inv["ifsc"]), "State", x["vstate"]]]
    t = Table(grid, colWidths=[32 * mm, 62 * mm, 26 * mm, 60 * mm])
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), f, 8), ("FONT", (0, 0), (0, -1), "Courier-Bold", 8), ("FONT", (2, 0), (2, -1), "Courier-Bold", 8),
                           ("BOX", (0, 0), (-1, -1), 0.8, colors.black), ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.grey)]))
    _, h = t.wrapOn(c, 0, 0)
    y = H - 24 * mm - h
    t.drawOn(c, 15 * mm, y)
    lt = line_table(inv, x, f, grid=True)
    _, h = lt.wrapOn(c, 0, 0)
    y -= h + 6 * mm
    lt.drawOn(c, 15 * mm, y)
    kt = kv_table([("Taxable Amt", show(inv["taxable_amount"]))] + tax_rows(inv) + [("Grand Total", show(inv["total_amount"]))], f, (50 * mm, 40 * mm))
    _, h2 = kt.wrapOn(c, 0, 0)
    kt.drawOn(c, W - 108 * mm, y - h2 - 4 * mm)
    draw_notes(c, inv, 15 * mm, y - h2 - 12 * mm, f, W - 30 * mm)
    footer(c, x, f)


def layout_two_page(c: canvas.Canvas, inv: dict, x: dict):
    """Two pages, as long supplier bills come: header and line items on page 1; totals, bank details,
    remarks and signature on page 2 under a repeated invoice number (read with asynchronous Textract)."""
    f = "Helvetica"
    c.setFont("Helvetica-Bold", 14)
    c.drawCentredString(W / 2, H - 22 * mm, "TAX INVOICE")
    c.setFont("Helvetica-Bold", 11)
    c.drawString(18 * mm, H - 32 * mm, x["vname"])
    c.setFont(f, 8.5)
    c.drawString(18 * mm, H - 37 * mm, f"Plot 14, Industrial Area, {CITY.get(x['vstate'], 'Bengaluru')}")
    c.drawString(18 * mm, H - 42 * mm, f"GSTIN/UIN: {show(inv['vendor_gstin'])}")
    meta = [("Invoice No.", show(inv["invoice_no"])), ("Dated", show(inv["invoice_date"])), ("Buyer's Order No.", show(inv["po_id"])),
            ("Vendor Code", show(inv["vendor_id"])), ("Buyer Code", show(inv["company_id"]))]
    t = Table([[k, v] for k, v in meta], colWidths=[32 * mm, 45 * mm])
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), f, 8.5), ("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    t.wrapOn(c, 0, 0)
    t.drawOn(c, W - 95 * mm, H - 58 * mm)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(18 * mm, H - 68 * mm, "Buyer (Bill to)")
    c.setFont(f, 8.5)
    c.drawString(18 * mm, H - 73 * mm, x["cname"])
    c.drawString(18 * mm, H - 78 * mm, f"GSTIN/UIN: {x['cgstin']}    Place of Supply: {x['cstate']}")
    lt = line_table(inv, x, f, grid=True)
    _, h = lt.wrapOn(c, 0, 0)
    lt.drawOn(c, 18 * mm, H - 86 * mm - h)
    c.setFont(f, 8)
    c.drawRightString(W - 18 * mm, 14 * mm, "Page 1 of 2  -  continued overleaf")
    c.showPage()
    c.setFont("Helvetica-Bold", 10)
    c.drawString(18 * mm, H - 22 * mm, f"{x['vname']}  -  Invoice No. {show(inv['invoice_no'])} (continued)")
    kt = kv_table([("Taxable Value", show(inv["taxable_amount"]))] + tax_rows(inv) + [("Total Invoice Value", show(inv["total_amount"]))], f)
    _, h2 = kt.wrapOn(c, 0, 0)
    y = H - 32 * mm - h2
    kt.drawOn(c, W - 98 * mm, y)
    y -= 10 * mm
    c.setFont("Helvetica-Bold", 9)
    c.drawString(18 * mm, y, "Company's Bank Details")
    c.setFont(f, 8.5)
    c.drawString(18 * mm, y - 5 * mm, f"A/c No.: {show(inv['bank_account'])}")
    c.drawString(18 * mm, y - 10 * mm, f"IFSC Code: {show(inv['ifsc'])}")
    draw_notes(c, inv, 18 * mm, y - 16 * mm, f, W - 36 * mm)
    footer(c, x, f)
    c.setFont(f, 8)
    c.drawRightString(W - 18 * mm, 8 * mm, "Page 2 of 2")


LAYOUTS = {"boxed": layout_boxed, "minimal": layout_minimal, "compact": layout_compact}
EXTRA_LAYOUTS = {"two_page": layout_two_page}  # chosen only with --layouts


def render(inv: dict, x: dict, layout: str) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"Invoice {show(inv['invoice_no'])}")
    {**LAYOUTS, **EXTRA_LAYOUTS}[layout](c, inv, x)
    c.showPage()
    c.save()
    return buf.getvalue()


def scan(pdf: bytes, rng: random.Random) -> bytes:
    """Rasterise to an image-only PDF that looks scanned: 150 dpi, slight rotation, grey speckle."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter

    doc = pdfium.PdfDocument(pdf)
    img = doc[0].render(scale=150 / 72).to_pil().convert("L")
    img = img.rotate(rng.uniform(-1.5, 1.5), resample=Image.BICUBIC, expand=False, fillcolor=255)
    px = img.load()
    w, h = img.size
    for _ in range(w * h // 400):
        px[rng.randrange(w), rng.randrange(h)] = rng.randint(120, 200)
    img = img.filter(ImageFilter.GaussianBlur(0.4))
    out = io.BytesIO()
    img.save(out, "PDF", resolution=150)
    return out.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/hard")
    ap.add_argument("--out", default="data/pdf_hard")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--scan-share", type=float, default=0.33)
    ap.add_argument("--layouts", default=",".join(LAYOUTS), help="comma list; two_page makes 2-page invoices")
    a = ap.parse_args()
    layouts = [x for x in a.layouts.split(",") if x]
    bad = [x for x in layouts if x not in LAYOUTS and x not in EXTRA_LAYOUTS]
    if bad:
        sys.exit(f"unknown layouts {bad}")
    data, out = Path(a.data), Path(a.out)
    rng = random.Random(a.seed)
    invoices = read(data / "invoices.csv")
    labels = {r["invoice_id"]: r for r in read(data / "labels.csv")} if (data / "labels.csv").exists() else {}
    vendors = {r["vendor_id"].strip().upper(): r for r in read(data / "vendors.csv")}
    companies = {r["company_id"].strip().upper(): r for r in read(data / "companies.csv")}
    pos = {r["po_id"].strip().upper(): r for r in read(data / "purchase_orders.csv")} if (data / "purchase_orders.csv").exists() else {}
    rows = select(invoices, labels, a.n, rng) if labels else invoices[: a.n]
    (out / "pdfs").mkdir(parents=True, exist_ok=True)
    meta = []
    for k, inv in enumerate(rows):
        layout = layouts[k % len(layouts)]
        scanned = rng.random() < a.scan_share
        pdf = render(inv, ctx_for(inv, vendors, companies, pos), layout)
        if scanned:
            pdf = scan(pdf, rng)
        (out / "pdfs" / f"{inv['invoice_id']}.pdf").write_bytes(pdf)
        meta.append({"invoice_id": inv["invoice_id"], "layout": layout, "scanned": scanned, "problem": labels.get(inv["invoice_id"], {}).get("problem", "")})
    with open(out / "truth.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(invoices[0].keys()))
        w.writeheader()
        w.writerows(rows)
    with open(out / "layouts.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(meta[0].keys()))
        w.writeheader()
        w.writerows(meta)
    probs = defaultdict(int)
    for m in meta:
        probs[m["problem"]] += 1
    print(f"wrote {len(rows)} PDFs to {out / 'pdfs'} ({sum(m['scanned'] for m in meta)} scanned); problems: {dict(sorted(probs.items()))}")


if __name__ == "__main__":
    main()
