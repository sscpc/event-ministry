"""Analytics & reports. Everything is computed live from the database; downloadable as CSV and PDF."""
import io
from datetime import datetime, timezone

from flask import Response, abort, g, render_template, request

from .. import charts
from ..modules import stats
from ..security import audit, has_perm, require_perm
from ..util import fmt_money
from .admin import _csv, bp

HONESTY = ("Website visitor/page-view analytics are not collected by this system (no tracking scripts are installed). "
           "Figures here cover events, bookings, tickets, verified revenue and check-ins.")


def _filters():
    ev = request.args.get("event", type=int)
    s, e = stats.parse_date(request.args.get("from")), stats.parse_date(request.args.get("to"))
    return ev, s, e


def _money(d, default):
    return " + ".join(fmt_money(v, c) for c, v in sorted(d.items())) if d else fmt_money(0, default)


def _data():
    ev, s, e = _filters()
    d = {"ev": ev, "start": s, "end": e}
    d["revenue"] = stats.revenue(g.db, ev, s, e)
    d["refunded"] = stats.refunded_total(g.db, ev, s, e)
    d["sold"] = stats.tickets_sold(g.db, ev, s, e)
    d["bookings"] = stats.booking_counts(g.db, ev, s, e)
    d["series"] = stats.sales_by_day(g.db, 30, ev, s, e)
    d["perf"] = stats.event_performance(g.db, ev, s, e)
    d["cats"] = stats.category_performance(g.db, ev, s, e)
    d["checkin"] = stats.checkin_stats(g.db, ev, s, e)
    return d


@bp.get("/reports")
@require_perm("reports.view")
def reports():
    d = _data()
    cur = g.cfg.default_currency
    ch_sales = charts.area_chart([(x, q) for x, q, _ in d["series"]], "Tickets", title="Tickets sold per day")
    ch_rev = charts.area_chart([(x, r / 100) for x, _, r in d["series"]], "Revenue", fmt=lambda v: f"{v:,.0f}", title="Revenue per day")
    cat_bars = charts.hbars([(f"{c['event_name']} - {c['name']}", c["sold"], f"{c['sold']} / {c['quantity_total']}") for c in d["cats"] if c["sold"]][:12], total=None)
    ci = d["checkin"]
    return render_template("admin/reports.html", d=d, ch_sales=ch_sales, ch_rev=ch_rev, cat_bars=cat_bars, ci=ci, q=request.args,
                           revenue_text=_money(d["revenue"], cur), refunded_text=_money(d["refunded"], cur), honesty=HONESTY,
                           events=g.db.all("SELECT id,name FROM events ORDER BY event_date DESC"), money=fmt_money,
                           can_money=has_perm(g.user, "payments.view"))


def _need_money():
    if not has_perm(g.user, "payments.view"):
        abort(403)


@bp.get("/export/report/<kind>.csv")
@require_perm("exports")
def report_csv(kind):
    d = _data()
    if kind == "events":
        _need_money()
        rows = [(p["name"], p["event_date"], "Published" if p["published"] else "Draft", p["capacity"], p["sold"], p["orders_paid"],
                 (p["gross"] - p["part_ref"]) / 100, p["currency"], p["issued"], p["checked_in"]) for p in d["perf"]]
        head = ["Event", "Date", "Status", "Capacity", "Tickets sold", "Paid bookings", "Verified revenue", "Currency", "Tickets issued", "Checked in"]
    elif kind == "categories":
        _need_money()
        rows = [(c["event_name"], c["name"], c["price_minor"] / 100, c["currency"], c["quantity_total"], c["sold"], c["revenue"] / 100, c["checked_in"]) for c in d["cats"]]
        head = ["Event", "Category", "Price", "Currency", "Quantity", "Sold", "Revenue (gross)", "Checked in"]
    elif kind == "daily":
        _need_money()
        rows = [(x, q, r / 100) for x, q, r in d["series"]]
        head = ["Date (UTC)", "Tickets sold", "Verified revenue"]
    elif kind == "summary":
        _need_money()
        rows = [("Verified revenue", _money(d["revenue"], g.cfg.default_currency)), ("Refunds recorded", _money(d["refunded"], g.cfg.default_currency)),
                ("Tickets sold", d["sold"])] + [(f"Bookings: {k}", v) for k, v in sorted(d["bookings"].items())] + \
               [("Tickets issued", d["checkin"]["issued"]), ("Checked in", d["checkin"]["checked_in"])]
        head = ["Measure", "Value"]
    else:
        abort(404)
    audit("export.report", "export", kind, {"event": d["ev"], "from": d["start"], "to": d["end"]})
    return _csv(f"report-{kind}.csv", head, rows)


@bp.get("/export/report.pdf")
@require_perm("exports")
def report_pdf():
    _need_money()
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    d = _data()
    cur = g.cfg.default_currency
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm, title="Event Ministry report")
    st = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=st["Title"], textColor=colors.HexColor("#047857"), alignment=0)
    small = ParagraphStyle("sm", parent=st["Normal"], fontSize=8, textColor=colors.HexColor("#555555"))
    cell = ParagraphStyle("c", parent=st["Normal"], fontSize=8, leading=10)
    ev_name = g.db.scalar("SELECT name FROM events WHERE id=?", (d["ev"],)) if d["ev"] else "All events"
    rng = f"{d['start'] or 'beginning'} to {d['end'] or 'today'}"

    def table(head, rows, widths=None):
        t = Table([[Paragraph(f"<b>{h}</b>", cell) for h in head]] + [[Paragraph(str(c), cell) for c in r] for r in rows], colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#d1fae5")), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#9ca3af")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t
    el = [Paragraph("Event Ministry - sales &amp; attendance report", h1),
          Paragraph(f"{ev_name} &middot; period: {rng} &middot; generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC by {g.user['email']}", small), Spacer(1, 6 * mm)]
    el.append(table(["Measure", "Value"], [("Verified revenue", _money(d["revenue"], cur)), ("Refunds recorded", _money(d["refunded"], cur)), ("Tickets sold", d["sold"]),
                                           ("Paid bookings", d["bookings"].get("paid", 0)), ("Tickets issued", d["checkin"]["issued"]), ("Checked in", d["checkin"]["checked_in"])], [70 * mm, 100 * mm]))
    el += [Spacer(1, 6 * mm), Paragraph("<b>Events</b>", st["Heading3"]),
           table(["Event", "Date", "Sold", "Capacity", "Revenue", "Checked in"],
                 [(p["name"], p["event_date"], p["sold"], p["capacity"], fmt_money(p["gross"] - p["part_ref"], p["currency"]), f"{p['checked_in']}/{p['issued']}") for p in d["perf"]],
                 [60 * mm, 22 * mm, 16 * mm, 20 * mm, 32 * mm, 20 * mm])]
    el += [Spacer(1, 6 * mm), Paragraph("<b>Ticket categories</b>", st["Heading3"]),
           table(["Event", "Category", "Price", "Sold / qty", "Revenue"],
                 [(c["event_name"], c["name"], fmt_money(c["price_minor"], c["currency"]), f"{c['sold']} / {c['quantity_total']}", fmt_money(c["revenue"], c["currency"])) for c in d["cats"]],
                 [50 * mm, 40 * mm, 28 * mm, 25 * mm, 27 * mm])]
    el += [Spacer(1, 6 * mm), Paragraph("Verified revenue counts only payments confirmed by the payment provider, less partial refunds; fully refunded orders are excluded. Dates are UTC.", small)]
    doc.build(el)
    audit("export.report_pdf", "export", "report.pdf", {"event": d["ev"], "from": d["start"], "to": d["end"]})
    return Response(buf.getvalue(), mimetype="application/pdf", headers={"Content-Disposition": 'attachment; filename="event-ministry-report.pdf"'})
