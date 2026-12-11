"""Admin > Finance (Stage 12 routes).

RECONSTRUCTED IN STAGE 7 QA: the original file was not in the delivered archive, although `admin.py` imports it and the app cannot start
without it. This version was rebuilt from the finance templates, `modules/finance.py`, `modules/finance_reports.py`, `docs/FINANCE.md` and
`tests/test_finance.py`, which together define every URL, permission, status code and template variable. If the original `admin_finance.py`
exists in your repository, keep that one and discard this file.

All money rules live in `modules/finance.py` (validation, separation of duties, duplicate guard, balances, triggers).
Routes here only authenticate, authorise, parse filters defensively, call the module and render."""
import logging
import re
from pathlib import Path

from flask import Response, abort, flash, g, redirect, render_template, request, send_file

from .. import charts
from ..db import utcnow  # noqa: F401  (kept for parity with sibling modules)
from ..modules import finance as fin, finance_reports as frep, stats
from ..security import audit, has_perm, require_perm
from .admin import PER_PAGE, _like, _page, bp

log = logging.getLogger("finance")
CUR = "LKR"
_TXN_RE = re.compile(r"^[A-Z]{3}-\d{4}-\d{6}$")
_STORED_RE = re.compile(r"^[0-9a-f]{32}\.(pdf|jpg|png|webp)$")


# ------------------------------------------------------------------ helpers
def _filters():
    """Query-string filters, validated. Anything malformed is ignored rather than trusted."""
    ev = request.args.get("event", "").strip()
    return (int(ev) if ev.isdigit() and len(ev) < 10 else None,
            stats.parse_date(request.args.get("from")), stats.parse_date(request.args.get("to")))


def _perms():
    return dict(can_manage=has_perm(g.user, "finance.manage"), can_verify=has_perm(g.user, "finance.verify"),
                can_refund=has_perm(g.user, "finance.refund"), can_export=has_perm(g.user, "finance.export"))


def _render(tpl, status=200, **ctx):
    # templates call money(x) with one argument (LKR) as well as money(x, currency)
    return render_template(tpl, fin=fin, money=fin.money, all_events=g.db.all("SELECT id,name FROM events ORDER BY event_date DESC, id DESC"), **_perms(), **ctx), status


def _catch_up():
    """Safety net: pick up any payment or refund the live hook missed. Never allowed to break a page."""
    try:
        fin.sync_all(g.db)
    except Exception as e:                                       # noqa: BLE001
        log.error("finance catch-up sync failed: %s", type(e).__name__)


def _entry_or_404(txn):
    if not _TXN_RE.match(txn or ""):
        abort(404)
    e = fin.get(g.db, txn)
    if not e:
        abort(404)
    return e


def _status_counts(where="archived_at IS NULL", args=()):
    return {r["status"]: r["n"] for r in g.db.all(f"SELECT status, COUNT(*) n FROM fin_entries WHERE {where} GROUP BY status", args)}


def _bars(kind, ev, start, end):
    items = [(lbl, v, "") for _, lbl, v in fin.by_category(g.db, kind, CUR, ev, start, end) if v]
    return charts.hbars(items, fmt=fin.money)


def _form_from_entry(e):
    def amt(v):
        return f"{v / 100:.2f}"
    return {"title": e["title"], "category": e["category"], "amount": amt(e["amount_minor"]), "party": e["party"], "event_id": e["event_id"] or "",
            "method": e["method"], "txn_date": e["txn_date"], "reference": e["reference"] or "", "status": e["status"],
            "received": amt(e["received_minor"]) if e["status"] == "partial" else "", "description": e["description"] or "", "notes": e["notes"] or "",
            "fee": amt(e["fee_minor"] or 0)}


# ------------------------------------------------------------------ overview
@bp.get("/finance")
@require_perm("finance.view")
def finance_home():
    _catch_up()
    ev, start, end = _filters()
    s = fin.summary(g.db, CUR, ev, start, end)
    months = fin.monthly(g.db, CUR, 12, ev)
    chart = charts.area_chart([(m["month"], m["income"] / 100) for m in months], "Income received", fmt=lambda v: f"{v:,.0f}", title="Income received per month")
    rows = [r for r in fin.by_event(g.db, CUR, start, end) if not ev or r["event_id"] == ev][:8]
    w, a = fin._where(CUR, ev, start, end)
    recent = g.db.all(f"SELECT * FROM fin_entries WHERE {w} AND archived_at IS NULL ORDER BY id DESC LIMIT 8", a)
    return _render("admin/finance_home.html", s=s, months=months, chart=chart, events=rows, rev_bars=_bars("revenue", ev, start, end),
                   exp_bars=_bars("expense", ev, start, end), counts=_status_counts(), checks=fin.reconcile(g.db, CUR), recent=recent, q=request.args,
                   other=g.db.scalar("SELECT COUNT(*) FROM fin_entries WHERE currency<>?", (CUR,)) or 0)


# ------------------------------------------------------------------ transactions
@bp.get("/finance/transactions")
@require_perm("finance.view")
def finance_list():
    _catch_up()
    ev, start, end = _filters()
    a = request.args
    where, args = ["1=1"], []
    where.append("f.archived_at IS NOT NULL" if a.get("archived") == "1" else "f.archived_at IS NULL")
    q = a.get("q", "").strip()[:100]
    if q:
        where.append("(f.txn_id LIKE ? ESCAPE '\\' OR f.title LIKE ? ESCAPE '\\' OR f.party LIKE ? ESCAPE '\\' OR f.reference LIKE ? ESCAPE '\\')"); args += [_like(q)] * 4
    if a.get("kind") in ("revenue", "expense", "refund"):
        where.append("f.kind=?"); args.append(a["kind"])
    if a.get("status") in fin.STATUSES:
        where.append("f.status=?"); args.append(a["status"])
    if a.get("category") in fin.CATEGORY_LABEL:
        where.append("f.category=?"); args.append(a["category"])
    if a.get("source") in fin.SOURCE_LABEL:
        where.append("f.source=?"); args.append(a["source"])
    if a.get("method") in fin.METHODS:
        where.append("f.method=?"); args.append(a["method"])
    if ev:
        where.append("f.event_id=?"); args.append(ev)
    if start:
        where.append("f.txn_date>=?"); args.append(start)
    if end:
        where.append("f.txn_date<=?"); args.append(end)
    w = " AND ".join(where)
    page, off = _page()
    total = g.db.scalar(f"SELECT COUNT(*) FROM fin_entries f WHERE {w}", args)
    rows = g.db.all(f"""SELECT f.*, e.name event_name FROM fin_entries f LEFT JOIN events e ON e.id=f.event_id WHERE {w}
                        ORDER BY f.txn_date DESC, f.id DESC LIMIT ? OFFSET ?""", (*args, PER_PAGE, off))
    return _render("admin/finance_list.html", rows=rows, total=total, page=page, pages=max(1, -(-total // PER_PAGE)), q=a,
                   counts=_status_counts("archived_at IS NULL"))


# ------------------------------------------------------------------ event-wise
@bp.get("/finance/events")
@require_perm("finance.view")
def finance_events():
    _catch_up()
    _, start, end = _filters()
    return _render("admin/finance_events.html", rows=fin.by_event(g.db, CUR, start, end), q=request.args)


@bp.get("/finance/events/<int:eid>")
@require_perm("finance.view")
def finance_event(eid):
    ev = g.db.one("SELECT * FROM events WHERE id=?", (eid,))
    if not ev:
        abort(404)
    s = fin.summary(g.db, CUR, eid)
    outstanding = g.db.all("""SELECT * FROM fin_entries WHERE event_id=? AND kind='revenue' AND status IN ('pending','partial','verifying') AND currency=?
                              ORDER BY txn_date, id""", (eid, CUR))
    recent = g.db.all("SELECT * FROM fin_entries WHERE event_id=? AND archived_at IS NULL ORDER BY txn_date DESC, id DESC LIMIT 15", (eid,))
    return _render("admin/finance_event.html", ev=ev, s=s, rev_bars=_bars("revenue", eid, None, None), exp_bars=_bars("expense", eid, None, None),
                   outstanding=outstanding, recent=recent)


# ------------------------------------------------------------------ create / edit
def _kind_or_404(kind):
    if kind not in ("revenue", "expense"):
        abort(404)
    return kind


def _cats(kind):
    return fin.REV_CATEGORIES if kind == "revenue" else fin.EXP_CATEGORIES


@bp.route("/finance/new/<kind>", methods=["GET", "POST"])
@require_perm("finance.manage")
def finance_new(kind):
    _kind_or_404(kind)
    if request.method == "GET":
        return _render("admin/finance_form.html", kind=kind, entry=None, form={}, errors=[], cats=_cats(kind))
    try:
        eid, downgraded = fin.create_entry(g.db, g.user, kind, request.form)
    except fin.FinanceError as e:
        return _render("admin/finance_form.html", 422, kind=kind, entry=None, form=request.form, errors=e.messages, cats=_cats(kind))
    entry = fin.get(g.db, eid)
    up = request.files.get("document")
    if up and up.filename:
        try:
            fin.add_document(g.db, g.cfg, g.user, entry, up.filename, up.read(fin.DOC_MAX + 1))
        except fin.FinanceError as e:
            flash(f"The record was saved, but the document was not attached: {e}")
    flash(f"{entry['txn_id']} saved." + (" It is Under Verification until a finance officer confirms the payment." if downgraded else ""))
    return redirect(f"/admin/finance/t/{entry['txn_id']}")


@bp.route("/finance/t/<txn>/edit", methods=["GET", "POST"])
@require_perm("finance.manage")
def finance_edit(txn):
    e = _entry_or_404(txn)
    kind = e["kind"]
    ctx = dict(kind=kind, entry=e, cats=_cats(kind) if kind != "refund" else [])
    if request.method == "GET":
        return _render("admin/finance_form.html", form=_form_from_entry(e), errors=[], **ctx)
    try:
        fin.update_entry(g.db, g.user, e, request.form)
    except fin.FinanceError as err:
        return _render("admin/finance_form.html", 422, form=request.form, errors=err.messages, **ctx)
    flash("Changes saved.")
    return redirect(f"/admin/finance/t/{txn}")


# ------------------------------------------------------------------ one transaction
@bp.get("/finance/t/<txn>")
@require_perm("finance.view")
def finance_view(txn):
    e = _entry_or_404(txn)
    ev = g.db.one("SELECT id,name FROM events WHERE id=?", (e["event_id"],)) if e["event_id"] else None
    order = g.db.one("SELECT id, public_id FROM orders WHERE id=?", (e["order_id"],)) if e["order_id"] else None
    parent = fin.get(g.db, e["parent_id"]) if e["parent_id"] else None
    children = g.db.all("SELECT * FROM fin_entries WHERE parent_id=? ORDER BY id", (e["id"],))
    refunded = sum(c["amount_minor"] for c in children if c["kind"] == "refund" and c["status"] != "cancelled")
    docs = g.db.all("SELECT * FROM fin_documents WHERE entry_id=? ORDER BY id", (e["id"],))
    history = g.db.all("SELECT * FROM audit_log WHERE entity_type='fin_entry' AND entity_id=? ORDER BY id DESC LIMIT 100", (e["txn_id"],))
    return _render("admin/finance_view.html", e=e, ev=ev, order=order, parent=parent, children=children, refunded=refunded, docs=docs, history=history)


def _act(txn, fn, ok_msg):
    """Run a finance action on one record; every business-rule refusal is shown as a message on the record page."""
    e = _entry_or_404(txn)
    try:
        fn(e)
        flash(ok_msg)
    except fin.FinanceError as err:
        flash(" ".join(err.messages))
    return redirect(f"/admin/finance/t/{txn}")


@bp.post("/finance/t/<txn>/status")
@require_perm("finance.manage")
def finance_status(txn):
    f = request.form
    return _act(txn, lambda e: fin.set_status(g.db, g.user, e, f.get("status", ""), f.get("received"), (f.get("note") or "")[:200]), "Status updated.")


@bp.post("/finance/t/<txn>/verify")
@require_perm("finance.verify")
def finance_verify(txn):
    return _act(txn, lambda e: fin.verify_evidence(g.db, g.user, e, request.form.get("note")), "Evidence marked as verified.")


@bp.post("/finance/t/<txn>/refund")
@require_perm("finance.refund")
def finance_refund(txn):
    return _act(txn, lambda e: fin.record_refund(g.db, g.user, e, request.form), "Refund recorded.")


@bp.post("/finance/t/<txn>/archive")
@require_perm("finance.manage")
def finance_archive(txn):
    return _act(txn, lambda e: fin.archive(g.db, g.user, e, True), "Record archived. It still counts in the totals.")


@bp.post("/finance/t/<txn>/restore")
@require_perm("finance.manage")
def finance_restore(txn):
    return _act(txn, lambda e: fin.archive(g.db, g.user, e, False), "Record restored.")


@bp.post("/finance/t/<txn>/document")
@require_perm("finance.manage")
def finance_document(txn):
    def go(e):
        if e["archived_at"]:
            raise fin.FinanceError("This record is archived. Restore it before attaching documents.")
        up = request.files.get("document")
        if not up or not up.filename:
            raise fin.FinanceError("Choose a file to attach.")
        fin.add_document(g.db, g.cfg, g.user, e, up.filename, up.read(fin.DOC_MAX + 1))
    return _act(txn, go, "Document attached.")


@bp.get("/finance/doc/<int:did>")
@require_perm("finance.view")
def finance_doc(did):
    d = g.db.one("SELECT d.*, f.txn_id FROM fin_documents d JOIN fin_entries f ON f.id=d.entry_id WHERE d.id=?", (did,))
    if not d or not _STORED_RE.match(d["stored_name"]):
        abort(404)
    base = fin.doc_dir(g.cfg).resolve()
    p = (base / d["stored_name"]).resolve()
    if base not in p.parents or not p.is_file():
        abort(404)
    audit("finance.document_viewed", "fin_entry", d["txn_id"], {"document": d["id"], "file": d["original_name"][:80]})
    resp = send_file(p, mimetype=d["mime"], as_attachment=True, download_name=d["original_name"])
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------------------------------------------------ reports
@bp.get("/finance/reports")
@require_perm("finance.export")
def finance_reports():
    return _render("admin/finance_reports.html", reports=frep.REPORTS, q=request.args)


MIME = {"csv": "text/csv", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "pdf": "application/pdf"}


@bp.get("/finance/reports/<name>")
@require_perm("finance.export")
def finance_report_file(name):
    key, _, ext = name.rpartition(".")
    if key not in frep.REPORTS or ext not in MIME:
        abort(404)
    ev, start, end = _filters()
    a = request.args
    f = {"start": start, "end": end, "event": ev, "status": a.get("status") if a.get("status") in fin.STATUSES else None,
         "category": a.get("category") if a.get("category") in fin.CATEGORY_LABEL else None}
    rep = frep.build(g.db, key, f)
    body = frep.to_csv(rep) if ext == "csv" else frep.to_xlsx(rep) if ext == "xlsx" else frep.to_pdf(rep, g.user["email"])
    audit("export.finance_report", None, None, {"report": key, "format": ext, "rows": len(rep["rows"]), "event": ev, "from": start, "to": end})
    stamp = utcnow()[:10]
    return Response(body, mimetype=MIME[ext], headers={"Content-Disposition": f'attachment; filename="finance-{key}-{stamp}.{ext}"', "Cache-Control": "no-store"})
