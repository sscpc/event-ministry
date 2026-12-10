"""Finance reports. Each builder returns one dict: {title, subtitle, head, rows, kinds, totals, notes}; the writers below turn it into CSV, XLSX or PDF.
`kinds` tells the writers which columns are money ('m', value in minor units) or plain text ('t'), so money is a real number in spreadsheets."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from ..security import csv_safe
from . import finance as fin

REPORTS = {
    "revenue": "Revenue report", "expenses": "Expense report", "events": "Event financial statement", "sponsorships": "Sponsorship report",
    "payments": "Payment report", "monthly": "Monthly summary", "yearly": "Yearly summary",
}


def _filters(db, f):
    w, a = ["currency='LKR'"], []
    if f.get("start"):
        w.append("f.txn_date>=?"); a.append(f["start"])
    if f.get("end"):
        w.append("f.txn_date<=?"); a.append(f["end"])
    if f.get("event"):
        w.append("f.event_id=?"); a.append(f["event"])
    if f.get("status"):
        w.append("f.status=?"); a.append(f["status"])
    if f.get("category"):
        w.append("f.category=?"); a.append(f["category"])
    return " AND ".join(w).replace("currency", "f.currency"), a


def _sub(db, f):
    ev = db.scalar("SELECT name FROM events WHERE id=?", (f.get("event"),)) if f.get("event") else "All events"
    return f"{ev} · {f.get('start') or 'beginning'} to {f.get('end') or 'today'} · amounts in LKR"


def _txn_rows(db, kinds, f, order="f.txn_date, f.id"):
    w, a = _filters(db, f)
    ph = ",".join("?" * len(kinds))
    return db.all(f"""SELECT f.*, e.name event_name, o.public_id order_public FROM fin_entries f LEFT JOIN events e ON e.id=f.event_id LEFT JOIN orders o ON o.id=f.order_id
                      WHERE f.kind IN ({ph}) AND {w} ORDER BY {order}""", (*kinds, *a))


def build(db, key, f):
    if key == "revenue":
        rows = _txn_rows(db, ("revenue",), f)
        live = [r for r in rows if r["status"] != "cancelled"]
        return dict(title="Revenue report", subtitle=_sub(db, f),
                    head=["Transaction ID", "Date", "Title", "Category", "Payer / sponsor", "Event", "Method", "Reference", "Status", "Source", "Amount", "Received", "Outstanding", "Fee"],
                    kinds="ttttttttttmmmm",
                    rows=[[r["txn_id"], r["txn_date"], r["title"], fin.CATEGORY_LABEL.get(r["category"], r["category"]), r["party"], r["event_name"] or "", r["method"], r["reference"],
                           fin.STATUSES[r["status"]][0], fin.SOURCE_LABEL[r["source"]], r["amount_minor"], r["received_minor"],
                           (r["amount_minor"] - r["received_minor"]) if r["status"] in ("pending", "partial", "verifying") else 0, r["fee_minor"]] for r in rows],
                    totals=[("Total gross revenue (excluding cancelled)", sum(r["amount_minor"] for r in live)), ("Confirmed received", sum(r["received_minor"] for r in live)),
                            ("Pending income", sum(r["amount_minor"] - r["received_minor"] for r in live if r["status"] in ("pending", "partial", "verifying"))),
                            ("Processing fees recorded", sum(r["fee_minor"] for r in live))],
                    notes=["Cancelled records are listed but not counted. Records marked Manual entry were typed in by staff; Gateway verified records come from signed payment notifications."])
    if key == "expenses":
        rows = _txn_rows(db, ("expense",), f)
        live = [r for r in rows if r["status"] != "cancelled"]
        return dict(title="Expense report", subtitle=_sub(db, f),
                    head=["Transaction ID", "Payment date", "Title", "Category", "Recipient", "Event", "Method", "Reference", "Status", "Amount", "Paid", "Outstanding", "Recorded by"],
                    kinds="tttttttttmmmt",
                    rows=[[r["txn_id"], r["txn_date"], r["title"], fin.CATEGORY_LABEL.get(r["category"], r["category"]), r["party"], r["event_name"] or "", r["method"], r["reference"],
                           fin.status_label(r["status"], "expense"), r["amount_minor"], r["received_minor"],
                           (r["amount_minor"] - r["received_minor"]) if r["status"] in ("pending", "partial", "verifying") else 0, r["created_by"]] for r in rows],
                    totals=[("Total expenses (excluding cancelled)", sum(r["amount_minor"] for r in live)), ("Paid", sum(r["received_minor"] for r in live)),
                            ("Outstanding", sum(r["amount_minor"] - r["received_minor"] for r in live if r["status"] in ("pending", "partial", "verifying")))],
                    notes=[])
    if key == "sponsorships":
        g = dict(f); g["category"] = "sponsorships"
        rows = _txn_rows(db, ("revenue",), g, "lower(f.party), f.txn_date")
        live = [r for r in rows if r["status"] != "cancelled"]
        return dict(title="Sponsorship report", subtitle=_sub(db, f),
                    head=["Sponsor", "Transaction ID", "Date", "Title", "Event", "Method", "Reference", "Status", "Amount", "Received", "Outstanding"], kinds="ttttttttmmm",
                    rows=[[r["party"], r["txn_id"], r["txn_date"], r["title"], r["event_name"] or "", r["method"], r["reference"], fin.STATUSES[r["status"]][0], r["amount_minor"],
                           r["received_minor"], (r["amount_minor"] - r["received_minor"]) if r["status"] in ("pending", "partial", "verifying") else 0] for r in rows],
                    totals=[("Total committed", sum(r["amount_minor"] for r in live)), ("Received", sum(r["received_minor"] for r in live)),
                            ("Outstanding", sum(r["amount_minor"] - r["received_minor"] for r in live if r["status"] in ("pending", "partial", "verifying"))),
                            ("Number of sponsors", len({r["party"].lower() for r in live}))], notes=["Sponsorship category only. Partnerships are a separate category."])
    if key == "payments":
        rows = _txn_rows(db, ("revenue", "refund"), f)
        by_status, by_method = {}, {}
        for r in rows:
            if r["status"] == "cancelled":
                continue
            amt = r["received_minor"] if r["kind"] == "revenue" else -r["amount_minor"]
            by_status[fin.STATUSES[r["status"]][0]] = by_status.get(fin.STATUSES[r["status"]][0], 0) + amt
            by_method[r["method"] or "Not stated"] = by_method.get(r["method"] or "Not stated", 0) + amt
        return dict(title="Payment report", subtitle=_sub(db, f),
                    head=["Transaction ID", "Date", "Type", "Source", "Method", "Reference", "Order", "Payer", "Status", "Amount", "Received / refunded", "Verified by", "Verified at (UTC)"],
                    kinds="tttttttttmmtt",
                    rows=[[r["txn_id"], r["txn_date"], "Refund" if r["kind"] == "refund" else "Payment", fin.SOURCE_LABEL[r["source"]], r["method"], r["reference"], r["order_public"] or "",
                           r["party"], fin.STATUSES[r["status"]][0], r["amount_minor"], r["received_minor"] if r["kind"] == "revenue" else -r["amount_minor"],
                           r["verified_by"] or ("Signed gateway notification" if r["source"] == "gateway" else ""), r["verified_at"] or ""] for r in rows],
                    totals=[(f"Net by status: {k}", v) for k, v in sorted(by_status.items())] + [(f"Net by method: {k}", v) for k, v in sorted(by_method.items())],
                    notes=["Refunds are shown as negative amounts."])
    if key in ("monthly", "yearly"):
        w, a = _filters(db, {k: v for k, v in f.items() if k in ("start", "end", "event")})
        n = 7 if key == "monthly" else 4
        rows = db.all(f"""SELECT substr(f.txn_date,1,{n}) p,
            SUM(CASE WHEN f.kind='revenue' AND f.status<>'cancelled' THEN f.received_minor ELSE 0 END) income,
            SUM(CASE WHEN f.kind='expense' AND f.status<>'cancelled' THEN f.received_minor ELSE 0 END) expenses,
            SUM(CASE WHEN f.kind='refund' AND f.status<>'cancelled' THEN f.amount_minor ELSE 0 END) refunds,
            SUM(CASE WHEN f.kind='revenue' AND f.status IN ('received','partial','refunded') THEN f.fee_minor ELSE 0 END) fees,
            SUM(CASE WHEN f.kind='revenue' AND f.status IN ('pending','partial','verifying') THEN f.amount_minor-f.received_minor ELSE 0 END) pending
            FROM fin_entries f WHERE {w} GROUP BY p ORDER BY p""", a)
        out = [[r["p"], r["income"], r["expenses"], r["refunds"], r["fees"], r["income"] - r["expenses"] - r["refunds"] - r["fees"], r["pending"]] for r in rows]
        tot = [sum(r[i] for r in out) for i in range(1, 7)]
        return dict(title="Monthly summary" if key == "monthly" else "Yearly summary", subtitle=_sub(db, f),
                    head=["Month" if key == "monthly" else "Year", "Income received", "Expenses paid", "Refunds", "Processing fees", "Net operating result", "Pending income"], kinds="tmmmmmm",
                    rows=out, totals=[("Income received", tot[0]), ("Expenses paid", tot[1]), ("Refunds", tot[2]), ("Processing fees", tot[3]), ("Net operating result", tot[4])],
                    notes=["Periods follow the transaction date of each record. Net operating result = income received - expenses paid - refunds - processing fees."])
    if key == "events":
        ev = f.get("event")
        if not ev:
            rows = fin.by_event(db, "LKR", f.get("start"), f.get("end"))
            return dict(title="Event financial statements", subtitle=_sub(db, f),
                        head=["Event", "Event date", "Revenue received", "Outstanding", "Refunds", "Processing fees", "Expenses paid", "Net operating result"], kinds="ttmmmmmm",
                        rows=[[r["name"], r["event_date"] or "", r["revenue"], r["outstanding"], r["refunds"], r["fees"], r["expenses"], r["net"]] for r in rows],
                        totals=[("Revenue received", sum(r["revenue"] for r in rows)), ("Expenses paid", sum(r["expenses"] for r in rows)),
                                ("Net operating result", sum(r["net"] for r in rows))], notes=["Choose one event for its full statement."])
        s = fin.summary(db, "LKR", int(ev), f.get("start"), f.get("end"))
        rows = [["Revenue", lbl, v] for _, lbl, v in fin.by_category(db, "revenue", "LKR", int(ev), f.get("start"), f.get("end")) if v]
        rows += [["Refunds", "Refunds recorded", -s["refunds"]]] if s["refunds"] else []
        rows += [["Processing fees", "Payment processing fees", -s["fees"]]] if s["fees"] else []
        rows += [["Expenses", lbl, -v] for _, lbl, v in fin.by_category(db, "expense", "LKR", int(ev), f.get("start"), f.get("end")) if v]
        return dict(title="Event financial statement", subtitle=_sub(db, f), head=["Section", "Item", "Amount"], kinds="ttm", rows=rows,
                    totals=[("Revenue received", s["received"]), ("Expenses paid", s["expenses"]), ("Refunds", s["refunds"]), ("Processing fees", s["fees"]),
                            ("Net operating result", s["net"]), ("Outstanding payments (income)", s["pending"]), ("Outstanding payments (expenses)", s["expenses_pending"])],
                    notes=["Revenue and expense lines show money actually received or paid. Outstanding amounts are not included in the net result."])
    raise KeyError(key)


# ---------------------------------------------------------------- writers
def _plain(v, k):
    return f"{v / 100:.2f}" if k == "m" else ("" if v is None else str(v))


def to_csv(rep):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([rep["title"]]); w.writerow([rep["subtitle"]]); w.writerow([])
    w.writerow(rep["head"])
    for r in rep["rows"]:
        w.writerow([csv_safe(_plain(v, k)) for v, k in zip(r, rep["kinds"])])
    w.writerow([])
    for label, v in rep["totals"]:
        w.writerow([label, v] if "Number" in label else [csv_safe(label), f"{v / 100:.2f}"])
    return ("﻿" + buf.getvalue()).encode("utf-8")


def to_xlsx(rep):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = rep["title"][:31]
    ws["A1"] = rep["title"]; ws["A1"].font = Font(bold=True, size=14, color="047857")
    ws["A2"] = rep["subtitle"]; ws["A2"].font = Font(italic=True, color="555555")
    hr = 4
    for i, h in enumerate(rep["head"], 1):
        c = ws.cell(hr, i, h); c.font = Font(bold=True); c.fill = PatternFill("solid", fgColor="D1FAE5"); c.alignment = Alignment(wrap_text=True, vertical="top")
    for ri, r in enumerate(rep["rows"], hr + 1):
        for ci, (v, k) in enumerate(zip(r, rep["kinds"]), 1):
            if k == "m":
                c = ws.cell(ri, ci, v / 100); c.number_format = '#,##0.00;[Red]-#,##0.00'
            else:
                s = csv_safe(v)                                       # strings that look like formulas are neutralised
                c = ws.cell(ri, ci); c.value = s; c.data_type = "s"
    ws.freeze_panes = ws.cell(hr + 1, 1)
    tr = hr + len(rep["rows"]) + 2
    for j, (label, v) in enumerate(rep["totals"]):
        ws.cell(tr + j, 1, label).font = Font(bold=True)
        c = ws.cell(tr + j, 2, v if "Number" in label else v / 100)
        if "Number" not in label:
            c.number_format = '#,##0.00;[Red]-#,##0.00'
        c.font = Font(bold=True)
    for i in range(1, len(rep["head"]) + 1):
        width = max([len(str(rep["head"][i - 1]))] + [len(str(r[i - 1])) for r in rep["rows"][:200]] + [10])
        ws.column_dimensions[get_column_letter(i)].width = min(48, width + 2)
    if rep["notes"]:
        ws.cell(tr + len(rep["totals"]) + 1, 1, " ".join(rep["notes"])).font = Font(italic=True, color="555555")
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


def to_pdf(rep, who):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    buf = io.BytesIO()
    wide = len(rep["head"]) > 6
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4) if wide else A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=14 * mm, bottomMargin=14 * mm, title=rep["title"])
    st = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=st["Title"], textColor=colors.HexColor("#047857"), alignment=0, fontSize=18)
    small = ParagraphStyle("sm", parent=st["Normal"], fontSize=8, textColor=colors.HexColor("#555555"))
    cell = ParagraphStyle("c", parent=st["Normal"], fontSize=7 if wide else 8.5, leading=9 if wide else 11)
    right = ParagraphStyle("r", parent=cell, alignment=2)
    from xml.sax.saxutils import escape as esc

    def fmt(v, k):
        return f"{v / 100:,.2f}" if k == "m" else esc(str(v if v is not None else ""))
    data = [[Paragraph(f"<b>{esc(h)}</b>", right if k == "m" else cell) for h, k in zip(rep["head"], rep["kinds"])]]
    for r in rep["rows"]:
        data.append([Paragraph(fmt(v, k), right if k == "m" else cell) for v, k in zip(r, rep["kinds"])])
    if not rep["rows"]:
        data.append([Paragraph("No records match these filters.", cell)] + [""] * (len(rep["head"]) - 1))
    t = Table(data, repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#d1fae5")), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#9ca3af")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f6faf8")])]))
    tot = Table([[Paragraph(f"<b>{esc(l)}</b>", cell), Paragraph(f"<b>{v if 'Number' in l else f'{v / 100:,.2f}'}</b>", right)] for l, v in rep["totals"]], colWidths=[90 * mm, 40 * mm])
    tot.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 0.6, colors.HexColor("#047857")), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d1d5db"))]))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    el = [Paragraph(f"Event Ministry - {esc(rep['title'])}", h1), Paragraph(f"{esc(rep['subtitle'])} &middot; generated {now} UTC by {esc(who)}", small), Spacer(1, 5 * mm), t,
          Spacer(1, 5 * mm), tot]
    if rep["notes"]:
        el += [Spacer(1, 4 * mm), Paragraph(esc(" ".join(rep["notes"])), small)]
    el += [Spacer(1, 3 * mm), Paragraph("Confidential - internal financial information.", small)]
    doc.build(el)
    return buf.getvalue()
