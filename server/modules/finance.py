"""Finance ledger: revenue, expenses and refunds in one table (`fin_entries`).

Where the numbers come from:
  * source='manual'    typed in by staff (sponsorships, stall fees, cash, bank transfers, expenses ...).
  * source='gateway'   created automatically from a payment whose notification passed the signature, amount and currency checks.
                       Amount, order and payment link cannot be changed (database trigger), so a manual entry can never pass as one.
  * source='ticketing' a refund that staff recorded on an order.
Every figure on the dashboard and in the reports is a SQL aggregate over these records. Nothing is typed into a total.
Records are never deleted (database trigger); they are archived. Archived records still count, so archiving cannot change the books."""
from __future__ import annotations

import hashlib
import io
import re
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..db import utcnow
from ..security import audit

REV_CATEGORIES = [("ticket_sales", "Ticket Sales"), ("sponsorships", "Sponsorships"), ("management_fees", "Event Management Fees"),
                  ("vendor_fees", "Vendor and Stall Fees"), ("partnerships", "Partnerships"), ("merchandise", "Merchandise Sales"), ("other_income", "Other Income")]
EXP_CATEGORIES = [("venue", "Venue and Infrastructure"), ("equipment", "Equipment and Technical"), ("decorations", "Decorations"),
                  ("marketing", "Marketing and Advertising"), ("transport", "Transportation"), ("food", "Food and Refreshments"),
                  ("staff_ops", "Staff and Operational Costs"), ("other_expense", "Other Expenses")]
REFUND_CATEGORY = ("refund", "Refund")
CATEGORY_LABEL = dict(REV_CATEGORIES + EXP_CATEGORIES + [REFUND_CATEGORY])
METHODS = ["Card (online gateway)", "Bank transfer", "Cash", "Cheque", "Mobile wallet", "Online transfer", "Other"]

# status -> (label, colour name used by the CSS: green / orange / blue / red / grey / purple)
STATUSES = {"received": ("Received", "green"), "pending": ("Pending", "orange"), "partial": ("Partially Received", "blue"),
            "refunded": ("Refunded", "red"), "cancelled": ("Cancelled", "grey"), "verifying": ("Under Verification", "purple")}
STATUS_ORDER = ["received", "pending", "partial", "refunded", "cancelled", "verifying"]
SOURCE_LABEL = {"manual": "Manual entry", "gateway": "Gateway verified", "ticketing": "From order refund"}
MAX_AMOUNT = 1_000_000_000_00           # LKR 1,000,000,000.00
DOC_TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
DOC_MAX = 8 * 1024 * 1024
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._/#:\-]{2,63}$")


class FinanceError(ValueError):
    def __init__(self, *msgs):
        self.messages = [m for m in msgs if m]
        super().__init__("; ".join(self.messages))


def status_label(status, kind="revenue"):
    if kind == "expense" and status == "received":
        return "Paid"
    if kind == "expense" and status == "partial":
        return "Partially Paid"
    return STATUSES[status][0]


# ---------------------------------------------------------------- validation helpers
def parse_amount(text, field="Amount", allow_zero=False):
    """'12,500.50' -> 1250050. Rejects negatives, more than 2 decimals, text, absurd sizes."""
    raw = (text if isinstance(text, str) else str(text or "")).strip().replace(",", "")
    if not re.fullmatch(r"\d{1,12}(\.\d{1,2})?", raw):
        raise FinanceError(f"{field}: enter a positive amount with at most 2 decimals, for example 12500.50.")
    try:
        minor = int((Decimal(raw) * 100).to_integral_value())
    except InvalidOperation:
        raise FinanceError(f"{field} is not a valid number.")
    if minor == 0 and not allow_zero:
        raise FinanceError(f"{field} must be more than zero.")
    if minor > MAX_AMOUNT:
        raise FinanceError(f"{field} is too large.")
    return minor


def parse_date(text, field="Date", allow_future=True):
    try:
        d = datetime.strptime((text or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        raise FinanceError(f"{field}: choose a valid date.")
    if d.year < 2000 or d.year > 2100:
        raise FinanceError(f"{field} is out of range.")
    if not allow_future and d > datetime.now(timezone.utc).date() + timedelta(days=1):
        raise FinanceError(f"{field} cannot be in the future for money that has already been received or paid.")
    return d.isoformat()


def clean_ref(text, required=False):
    t = re.sub(r"\s+", " ", (text or "").strip())
    if not t:
        if required:
            raise FinanceError("A payment reference is required.")
        return ""
    if not REF_RE.match(t):
        raise FinanceError("Reference: 3 to 64 characters; letters, digits, spaces and . _ / # : - only.")
    return t


def clean_text(text, maxlen, label, required=False):
    t = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", (text or "")).strip()
    if required and not t:
        raise FinanceError(f"{label} is required.")
    if len(t) > maxlen:
        raise FinanceError(f"{label} must be at most {maxlen} characters.")
    return t


def money(minor, cur="LKR"):
    return f"{cur} {minor / 100:,.2f}"


# ---------------------------------------------------------------- identifiers
def _txn_id(db, kind):
    prefix = {"revenue": "REV", "expense": "EXP", "refund": "REF"}[kind]
    key = f"{prefix}-{datetime.now(timezone.utc).year}"
    db.execute("INSERT INTO fin_counters (key,last_seq) VALUES (?,1) ON CONFLICT(key) DO UPDATE SET last_seq=last_seq+1", (key,))
    return f"{key}-{db.scalar('SELECT last_seq FROM fin_counters WHERE key=?', (key,)):06d}"


def _balance(status, amount, received):
    """The one place that decides how much money a status represents."""
    if status in ("received", "refunded"):
        return amount
    if status in ("pending", "verifying", "cancelled"):
        return 0
    if status == "partial":
        if not (0 < received < amount):
            raise FinanceError("For Partially Received, enter an amount received that is more than zero and less than the total.")
        return received
    raise FinanceError("Unknown status.")


def get(db, ident):
    return db.one("SELECT * FROM fin_entries WHERE id=?", (ident,)) if isinstance(ident, int) else db.one("SELECT * FROM fin_entries WHERE txn_id=?", (ident,))


def _find_reference(db, kind, ref, exclude_id=None):
    if not ref:
        return None
    q = "SELECT txn_id FROM fin_entries WHERE kind=? AND lower(reference)=lower(?) AND status<>'cancelled'" + (" AND id<>?" if exclude_id else "")
    return db.one(q, (kind, ref, exclude_id) if exclude_id else (kind, ref))


# ---------------------------------------------------------------- create / update (manual records)
def _read_form(db, user, kind, f, existing=None):
    """Validate a submitted revenue/expense form. Returns a dict of column values."""
    cats = dict(REV_CATEGORIES if kind == "revenue" else EXP_CATEGORIES)
    errs = []

    def grab(fn, *a, **k):
        try:
            return fn(*a, **k)
        except FinanceError as e:
            errs.extend(e.messages)
            return None
    d = {}
    d["title"] = grab(clean_text, f.get("title"), 140, "Title", True)
    d["category"] = f.get("category", "")
    if d["category"] not in cats:
        errs.append("Choose a category from the list.")
    d["party"] = grab(clean_text, f.get("party"), 120, "Payer / sponsor" if kind == "revenue" else "Recipient", True)
    d["amount_minor"] = grab(parse_amount, f.get("amount"), "Amount (LKR)")
    status = f.get("status", "pending")
    if status not in STATUSES or status == "refunded":
        errs.append("Choose a status. Refunds are recorded with the Record refund action.")
    d["status"] = status
    allow_future = status not in ("received", "partial")
    d["txn_date"] = grab(parse_date, f.get("txn_date"), "Transaction date" if kind == "revenue" else "Payment date", allow_future)
    d["method"] = f.get("method", "")
    if d["method"] not in METHODS:
        errs.append("Choose a payment method.")
    d["reference"] = grab(clean_ref, f.get("reference"), kind == "revenue" and status in ("received", "partial"))
    d["description"] = grab(clean_text, f.get("description"), 1000, "Description")
    d["notes"] = grab(clean_text, f.get("notes"), 1000, "Internal notes")
    eid = (f.get("event_id") or "").strip()
    d["event_id"] = None
    if eid:
        if not eid.isdigit() or not db.one("SELECT 1 FROM events WHERE id=?", (int(eid),)):
            errs.append("Choose an existing event, or leave it empty.")
        else:
            d["event_id"] = int(eid)
    got = None
    if status == "partial" and d["amount_minor"]:
        got = grab(parse_amount, f.get("received"), "Amount received")
    if d["amount_minor"] is not None and not errs:
        try:
            d["received_minor"] = _balance(status, d["amount_minor"], got or 0)
        except FinanceError as e:
            errs.extend(e.messages)
    if errs:
        raise FinanceError(*errs)
    return d


def _separation(user, kind, d, existing=None):
    """Staff without finance.verify cannot mark money as received/paid directly: the record goes to Under Verification."""
    from ..security import has_perm
    if d["status"] in ("received", "partial") and not has_perm(user, "finance.verify"):
        d["status"] = "verifying"
        d["received_minor"] = 0
        return True
    return False


def _duplicate_guard(db, kind, d, confirm, exclude_id=None):
    hit = _find_reference(db, kind, d["reference"], exclude_id)
    if hit:
        raise FinanceError(f"This reference is already recorded on {hit['txn_id']}. A payment is recorded once.")
    q = ("SELECT txn_id FROM fin_entries WHERE kind=? AND amount_minor=? AND lower(party)=lower(?) AND txn_date=? AND category=? AND status<>'cancelled'"
         + (" AND id<>?" if exclude_id else ""))
    args = (kind, d["amount_minor"], d["party"], d["txn_date"], d["category"]) + ((exclude_id,) if exclude_id else ())
    same = db.one(q, args)
    if same and not confirm:
        raise FinanceError(f"A record with the same amount, name, date and category already exists ({same['txn_id']}). "
                           "If this is a different payment, tick \"This is a different payment\" and save again.")


def create_entry(db, user, kind, f):
    if kind not in ("revenue", "expense"):
        raise FinanceError("Unknown record type.")
    d = _read_form(db, user, kind, f)
    _duplicate_guard(db, kind, d, bool(f.get("confirm_duplicate")))
    downgraded = _separation(user, kind, d)
    now = utcnow()
    try:
        with db.tx():
            tid = _txn_id(db, kind)
            eid = db.execute(
                """INSERT INTO fin_entries (txn_id,kind,title,category,amount_minor,received_minor,currency,party,event_id,method,txn_date,reference,status,description,notes,
                   source,created_by,created_at,updated_by,updated_at) VALUES (?,?,?,?,?,?,'LKR',?,?,?,?,?,?,?,?,'manual',?,?,?,?)""",
                (tid, kind, d["title"], d["category"], d["amount_minor"], d["received_minor"], d["party"], d["event_id"], d["method"], d["txn_date"], d["reference"],
                 d["status"], d["description"], d["notes"], user["email"], now, user["email"], now)).lastrowid
            audit(f"finance.{kind}_created", "fin_entry", tid, {"amount_minor": d["amount_minor"], "category": d["category"], "status": d["status"],
                                                                "event_id": d["event_id"], "sent_to_verification": downgraded}, db=db)
    except sqlite3.IntegrityError:
        raise FinanceError("This reference is already recorded. A payment is recorded once.")
    return eid, downgraded


EDITABLE = ("title", "category", "party", "amount_minor", "received_minor", "status", "txn_date", "method", "reference", "description", "notes", "event_id")


def update_entry(db, user, entry, f):
    """Edit a record. Gateway-verified records only allow notes and the processing fee; manual records can be corrected, with the before/after audited."""
    from ..security import has_perm
    if entry["archived_at"]:
        raise FinanceError("This record is archived. Restore it before editing.")
    if entry["source"] != "manual":
        notes = clean_text(f.get("notes"), 1000, "Internal notes")
        fee = parse_amount(f.get("fee") or "0", "Processing fee", allow_zero=True) if entry["kind"] == "revenue" else 0
        if fee > entry["amount_minor"]:
            raise FinanceError("The processing fee cannot be more than the payment.")
        with db.tx():
            db.execute("UPDATE fin_entries SET notes=?, fee_minor=?, updated_by=?, updated_at=? WHERE id=?", (notes, fee, user["email"], utcnow(), entry["id"]))
            audit("finance.updated", "fin_entry", entry["txn_id"], {"notes_changed": notes != entry["notes"], "fee_minor": [entry["fee_minor"], fee]}, db=db)
        return
    if entry["kind"] == "refund":
        raise FinanceError("Refund records cannot be edited. Add a note instead or ask a finance officer to cancel it.")
    d = _read_form(db, user, entry["kind"], f, entry)
    if entry["status"] in ("received", "partial", "refunded") and not has_perm(user, "finance.verify"):
        raise FinanceError("Only a finance officer can change a record that is already confirmed as received or paid.")
    if entry["status"] == "refunded":
        raise FinanceError("A refunded record cannot be edited.")
    refunds = db.scalar("SELECT COALESCE(SUM(amount_minor),0) FROM fin_entries WHERE parent_id=? AND status<>'cancelled'", (entry["id"],))
    if d["amount_minor"] < refunds:
        raise FinanceError("The amount cannot be lower than the refunds already recorded against it.")
    _duplicate_guard(db, entry["kind"], d, bool(f.get("confirm_duplicate")), entry["id"])
    _separation(user, entry["kind"], d)
    changes = {k: [entry[k], d[k]] for k in EDITABLE if k in d and entry[k] != d[k]}
    if not changes:
        return
    sets = ", ".join(f"{k}=?" for k in changes)
    try:
        with db.tx():
            db.execute(f"UPDATE fin_entries SET {sets}, updated_by=?, updated_at=? WHERE id=?", (*[d[k] for k in changes], user["email"], utcnow(), entry["id"]))
            audit("finance.updated", "fin_entry", entry["txn_id"], {"changes": changes}, db=db)
    except sqlite3.IntegrityError:
        raise FinanceError("This reference is already recorded. A payment is recorded once.")


def set_status(db, user, entry, status, received_text=None, note=""):
    """Change a payment status (manual records). Moving to Received / Partially Received needs finance.verify."""
    from ..security import has_perm
    if entry["source"] != "manual":
        raise FinanceError("The status of a gateway payment follows the payment provider and cannot be set by hand.")
    if entry["kind"] == "refund" or status not in STATUSES or status == "refunded":
        raise FinanceError("That status cannot be set here.")
    if entry["archived_at"]:
        raise FinanceError("This record is archived.")
    if entry["status"] == "refunded":
        raise FinanceError("A refunded record cannot change status.")
    if status in ("received", "partial") and not has_perm(user, "finance.verify"):
        raise FinanceError("Only a finance officer can confirm money as received or paid.")
    if entry["status"] in ("received", "partial") and status in ("pending", "verifying", "cancelled") and not has_perm(user, "finance.verify"):
        raise FinanceError("Only a finance officer can reverse a confirmed payment.")
    if status == "cancelled" and db.scalar("SELECT COUNT(*) FROM fin_entries WHERE parent_id=? AND status<>'cancelled'", (entry["id"],)):
        raise FinanceError("Cancel or review the refunds on this record first.")
    got = parse_amount(received_text, "Amount received") if status == "partial" else 0
    rec = _balance(status, entry["amount_minor"], got)
    if status in ("received", "partial"):
        parse_date(entry["txn_date"], "Transaction date", allow_future=False)
    with db.tx():
        db.execute("UPDATE fin_entries SET status=?, received_minor=?, updated_by=?, updated_at=? WHERE id=?", (status, rec, user["email"], utcnow(), entry["id"]))
        audit("finance.status_changed", "fin_entry", entry["txn_id"], {"from": entry["status"], "to": status, "received_minor": rec, "note": note[:200]}, db=db)


def verify_evidence(db, user, entry, note):
    """A finance officer confirms that the supporting evidence (receipt, bank statement ...) matches the record."""
    if entry["source"] != "manual":
        raise FinanceError("Gateway payments are verified automatically by the signed notification.")
    note = clean_text(note, 300, "Verification note", True)
    docs = db.scalar("SELECT COUNT(*) FROM fin_documents WHERE entry_id=?", (entry["id"],))
    if not docs and not entry["reference"]:
        raise FinanceError("Attach a document or record a payment reference before verifying.")
    with db.tx():
        db.execute("UPDATE fin_entries SET verified_by=?, verified_at=?, verify_note=?, updated_by=?, updated_at=? WHERE id=?",
                   (user["email"], utcnow(), note, user["email"], utcnow(), entry["id"]))
        audit("finance.evidence_verified", "fin_entry", entry["txn_id"], {"documents": docs, "reference": bool(entry["reference"])}, db=db)


def archive(db, user, entry, flag=True):
    with db.tx():
        if flag:
            db.execute("UPDATE fin_entries SET archived_at=?, archived_by=?, updated_by=?, updated_at=? WHERE id=?", (utcnow(), user["email"], user["email"], utcnow(), entry["id"]))
        else:
            db.execute("UPDATE fin_entries SET archived_at=NULL, archived_by=NULL, updated_by=?, updated_at=? WHERE id=?", (user["email"], utcnow(), entry["id"]))
        audit("finance.archived" if flag else "finance.restored", "fin_entry", entry["txn_id"], {}, db=db)


def record_refund(db, user, entry, f):
    """Refund against a manual revenue record. (Ticket orders are refunded from the order page; they appear here automatically.)"""
    if entry["kind"] != "revenue" or entry["source"] != "manual":
        raise FinanceError("Refunds of ticket orders are recorded on the order page and appear here automatically.")
    if entry["status"] not in ("received", "partial"):
        raise FinanceError("Only money that has been received can be refunded.")
    done = db.scalar("SELECT COALESCE(SUM(amount_minor),0) FROM fin_entries WHERE parent_id=? AND kind='refund' AND status<>'cancelled'", (entry["id"],))
    left = entry["received_minor"] - done
    amount = left if f.get("kind") == "full" else parse_amount(f.get("amount"), "Refund amount")
    if amount <= 0 or amount > left:
        raise FinanceError(f"The refund must be more than zero and at most {money(left)} (the amount still refundable).")
    reason = clean_text(f.get("reason"), 200, "Reason", True)
    ref = clean_ref(f.get("reference"))
    day = parse_date(f.get("txn_date") or datetime.now(timezone.utc).date().isoformat(), "Refund date", allow_future=False)
    now = utcnow()
    try:
        with db.tx():
            tid = _txn_id(db, "refund")
            db.execute("""INSERT INTO fin_entries (txn_id,kind,title,category,amount_minor,received_minor,currency,party,event_id,method,txn_date,reference,status,description,source,
                          parent_id,created_by,created_at,updated_by,updated_at) VALUES (?,'refund',?,?,?,?,'LKR',?,?,?,?,?,'refunded',?,'manual',?,?,?,?,?)""",
                       (tid, f"Refund of {entry['txn_id']}", "refund", amount, amount, entry["party"], entry["event_id"], entry["method"], day, ref, reason, entry["id"],
                        user["email"], now, user["email"], now))
            if amount == left and entry["received_minor"] == entry["amount_minor"]:
                db.execute("UPDATE fin_entries SET status='refunded', updated_by=?, updated_at=? WHERE id=?", (user["email"], now, entry["id"]))
            audit("finance.refund_recorded", "fin_entry", entry["txn_id"], {"refund": tid, "amount_minor": amount, "reason": reason}, db=db)
            audit("finance.created", "fin_entry", tid, {"parent": entry["txn_id"], "amount_minor": amount}, db=db)
    except sqlite3.IntegrityError:
        raise FinanceError("That refund reference is already recorded.")


# ---------------------------------------------------------------- supporting documents
def doc_dir(cfg):
    p = Path(cfg.storage_dir) / "finance"
    p.mkdir(parents=True, exist_ok=True)
    try:
        p.chmod(0o700)
    except OSError:
        pass
    return p


def add_document(db, cfg, user, entry, filename, data):
    """Receipts and invoices: PDF, JPG, PNG or WebP up to 8 MB. The extension and the real content must agree. Stored under a random name outside any public folder."""
    name = Path(filename or "").name
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in DOC_TYPES:
        raise FinanceError("Attach a PDF, JPG, PNG or WebP file.")
    if not data:
        raise FinanceError("The file is empty.")
    if len(data) > DOC_MAX:
        raise FinanceError("Files must be 8 MB or smaller.")
    if ext == "pdf":
        if not data.startswith(b"%PDF-"):
            raise FinanceError("That file is not a real PDF.")
    else:
        try:
            from PIL import Image
            Image.MAX_IMAGE_PIXELS = 40_000_000
            fmt = Image.open(io.BytesIO(data)).format
            Image.open(io.BytesIO(data)).load()
        except Exception:
            raise FinanceError("That file is not a valid image.")
        if {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}[ext] != fmt:
            raise FinanceError("The file extension does not match the file's real type.")
    stored = secrets.token_hex(16) + "." + ("jpg" if ext == "jpeg" else ext)
    path = doc_dir(cfg) / stored
    import os
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    with db.tx():
        did = db.execute("INSERT INTO fin_documents (entry_id,stored_name,original_name,mime,size_bytes,sha256,uploaded_by,uploaded_at) VALUES (?,?,?,?,?,?,?,?)",
                         (entry["id"], stored, re.sub(r"[^\w .()\-]", "_", name)[:120], DOC_TYPES[ext], len(data), hashlib.sha256(data).hexdigest(), user["email"], utcnow())).lastrowid
        audit("finance.document_added", "fin_entry", entry["txn_id"], {"file": name[:80], "size": len(data)}, db=db)
    return did


# ---------------------------------------------------------------- automatic synchronisation with ticketing / payments
PAY_MAP = {"paid": "received", "refunded": "refunded", "pending": "pending", "amount_mismatch": "verifying", "failed": "cancelled", "cancelled": "cancelled"}


def _day(ts):
    return (ts or utcnow())[:10]


def sync_order(db, order_id):
    """Idempotent. Creates or updates the ledger records for one order from the payments and refunds tables.
    Safe to run any number of times; the unique (source, source_ref) key makes a duplicate impossible."""
    order = db.one("SELECT o.*, e.name event_name FROM orders o JOIN events e ON e.id=o.event_id WHERE o.id=?", (order_id,))
    if not order:
        return 0
    n = 0
    now = utcnow()
    with db.tx():
        pay_entry = {}
        for p in db.all("SELECT * FROM payments WHERE order_id=? ORDER BY id", (order_id,)):
            status = PAY_MAP.get(p["status"])
            ref = f"payment:{p['id']}"
            cur = db.one("SELECT * FROM fin_entries WHERE source='gateway' AND source_ref=?", (ref,))
            if cur is None:
                if status in (None, "cancelled"):                       # abandoned or failed attempts are not income
                    continue
                tid = _txn_id(db, "revenue")
                reference = (p["gateway_txn_id"] or p["gateway_ref"])
                db.execute("""INSERT INTO fin_entries (txn_id,kind,title,category,amount_minor,received_minor,currency,party,event_id,method,txn_date,reference,status,description,
                              source,source_ref,order_id,payment_id,created_by,created_at,updated_by,updated_at)
                              VALUES (?,'revenue',?,'ticket_sales',?,?,?,?,?,?,?,?,?,?,'gateway',?,?,?,'system',?,'system',?)""",
                           (tid, f"Ticket sales - {order['public_id']}", p["amount_minor"], p["amount_minor"] if status in ("received", "refunded") else 0, p["currency"],
                            order["buyer_name"], order["event_id"], f"Card ({p['gateway']})", _day(order["paid_at"] or p["updated_at"]), reference, status,
                            f"Order {order['public_id']} for {order['event_name']}", ref, order_id, p["id"], now, now))
                audit("finance.auto_recorded", "fin_entry", tid, {"order": order["public_id"], "payment": p["gateway_ref"], "status": status, "amount_minor": p["amount_minor"]},
                      actor="system", db=db)
                n += 1
                cur = db.one("SELECT * FROM fin_entries WHERE source='gateway' AND source_ref=?", (ref,))
            else:
                new_status = status
                if status == "cancelled" and cur["status"] in ("refunded",):
                    new_status = cur["status"]
                if new_status and new_status != cur["status"]:
                    rec = p["amount_minor"] if new_status in ("received", "refunded") else 0
                    db.execute("UPDATE fin_entries SET status=?, received_minor=?, reference=CASE WHEN ?<>'' THEN ? ELSE reference END, updated_by='system', updated_at=? WHERE id=?",
                               (new_status, rec, p["gateway_txn_id"] or "", p["gateway_txn_id"] or "", now, cur["id"]))
                    audit("finance.status_synced", "fin_entry", cur["txn_id"], {"from": cur["status"], "to": new_status}, actor="system", db=db)
                    n += 1
                    cur = db.one("SELECT * FROM fin_entries WHERE id=?", (cur["id"],))
            if cur is not None and p["status"] in ("paid", "refunded"):
                pay_entry[p["id"]] = cur
        parent = next(iter(pay_entry.values()), None)
        rows = db.all("SELECT * FROM refunds WHERE order_id=? ORDER BY id", (order_id,))
        for r in rows:
            ref = f"refund:{r['id']}"
            if db.one("SELECT 1 FROM fin_entries WHERE source='ticketing' AND source_ref=?", (ref,)):
                continue
            tid = _txn_id(db, "refund")
            db.execute("""INSERT INTO fin_entries (txn_id,kind,title,category,amount_minor,received_minor,currency,party,event_id,method,txn_date,reference,status,description,
                          source,source_ref,order_id,parent_id,created_by,created_at,updated_by,updated_at)
                          VALUES (?,'refund',?,'refund',?,?,?,?,?,?,?,?,'refunded',?,'ticketing',?,?,?,?,?,'system',?)""",
                       (tid, f"Refund - {order['public_id']}", r["amount_minor"], r["amount_minor"], order["currency"], order["buyer_name"], order["event_id"],
                        parent["method"] if parent else "", _day(r["created_at"]), (r["reference"] or "")[:64], r["reason"][:300], ref, order_id,
                        parent["id"] if parent else None, r["created_by"] or "system", r["created_at"], now))
            audit("finance.auto_recorded", "fin_entry", tid, {"order": order["public_id"], "refund_id": r["id"], "amount_minor": r["amount_minor"]}, actor="system", db=db)
            n += 1
        if parent is not None and not rows:
            p = db.one("SELECT * FROM payments WHERE id=?", (parent["payment_id"],))
            if p and p["status"] == "refunded" and not db.one("SELECT 1 FROM fin_entries WHERE source='gateway' AND source_ref=?", (f"payrefund:{p['id']}",)):
                tid = _txn_id(db, "refund")
                db.execute("""INSERT INTO fin_entries (txn_id,kind,title,category,amount_minor,received_minor,currency,party,event_id,method,txn_date,reference,status,description,
                              source,source_ref,order_id,payment_id,parent_id,created_by,created_at,updated_by,updated_at)
                              VALUES (?,'refund',?,'refund',?,?,?,?,?,?,?,?,'refunded','Refund reported by the payment provider','gateway',?,?,?,?,'system',?,'system',?)""",
                           (tid, f"Refund - {order['public_id']}", p["amount_minor"], p["amount_minor"], p["currency"], order["buyer_name"], order["event_id"], parent["method"],
                            _day(p["updated_at"]), parent["reference"], f"payrefund:{p['id']}", order_id, p["id"], parent["id"], now, now))
                audit("finance.auto_recorded", "fin_entry", tid, {"order": order["public_id"], "payment": p["gateway_ref"], "provider_refund": True}, actor="system", db=db)
                n += 1
        if parent is not None:                                          # fully refunded through the order page -> parent shows Refunded
            full = db.scalar("SELECT COALESCE(SUM(amount_minor),0) FROM fin_entries WHERE parent_id=? AND kind='refund' AND status<>'cancelled'", (parent["id"],))
            if full >= parent["amount_minor"] and parent["status"] != "refunded":
                db.execute("UPDATE fin_entries SET status='refunded', received_minor=amount_minor, updated_by='system', updated_at=? WHERE id=?", (now, parent["id"]))
                n += 1
    return n


def sync_all(db):
    """Safety net run on every finance page view and from the command line: picks up anything the live hook missed."""
    ids = [r["order_id"] for r in db.all("""SELECT DISTINCT p.order_id FROM payments p WHERE p.status IN ('paid','refunded','pending','amount_mismatch','failed','cancelled')
                                           AND (NOT EXISTS (SELECT 1 FROM fin_entries f WHERE f.source='gateway' AND f.source_ref='payment:'||p.id)
                                                OR EXISTS (SELECT 1 FROM fin_entries f WHERE f.source='gateway' AND f.source_ref='payment:'||p.id
                                                           AND f.status <> CASE p.status WHEN 'paid' THEN 'received' WHEN 'refunded' THEN 'refunded' WHEN 'pending' THEN 'pending'
                                                                                        WHEN 'amount_mismatch' THEN 'verifying' ELSE f.status END))
                                           UNION SELECT order_id FROM refunds r WHERE NOT EXISTS (SELECT 1 FROM fin_entries f WHERE f.source='ticketing' AND f.source_ref='refund:'||r.id)""")]
    return sum(sync_order(db, i) for i in ids)


def safe_sync_order(db, order_id, log=None):
    """Called right after a payment or refund is applied. Money handling must never fail because of bookkeeping, so errors are logged and the safety net catches up."""
    try:
        return sync_order(db, order_id)
    except Exception as e:                                              # noqa: BLE001
        import logging
        logging.getLogger("finance").error("finance sync failed for order %s: %s", order_id, type(e).__name__)
        return 0


# ---------------------------------------------------------------- calculations (all from the ledger)
def _where(cur="LKR", event_id=None, start=None, end=None, extra=""):
    w, a = ["currency=?"], [cur]
    if event_id:
        w.append("event_id=?"); a.append(event_id)
    if start:
        w.append("txn_date>=?"); a.append(start)
    if end:
        w.append("txn_date<=?"); a.append(end)
    return " AND ".join(w) + extra, a


def summary(db, cur="LKR", event_id=None, start=None, end=None):
    w, a = _where(cur, event_id, start, end)
    q = lambda sql, args=None: db.scalar(sql, args if args is not None else a) or 0
    r = {}
    r["gross"] = q(f"SELECT SUM(amount_minor) FROM fin_entries WHERE kind='revenue' AND status<>'cancelled' AND {w}")
    r["received"] = q(f"SELECT SUM(received_minor) FROM fin_entries WHERE kind='revenue' AND status<>'cancelled' AND {w}")
    r["pending"] = q(f"SELECT SUM(amount_minor-received_minor) FROM fin_entries WHERE kind='revenue' AND status IN ('pending','partial','verifying') AND {w}")
    r["refunds"] = q(f"SELECT SUM(amount_minor) FROM fin_entries WHERE kind='refund' AND status<>'cancelled' AND {w}")
    r["fees"] = q(f"SELECT SUM(fee_minor) FROM fin_entries WHERE kind='revenue' AND status IN ('received','partial','refunded') AND {w}")
    r["expenses"] = q(f"SELECT SUM(received_minor) FROM fin_entries WHERE kind='expense' AND status<>'cancelled' AND {w}")
    r["expenses_pending"] = q(f"SELECT SUM(amount_minor-received_minor) FROM fin_entries WHERE kind='expense' AND status IN ('pending','partial','verifying') AND {w}")
    r["net"] = r["received"] - r["refunds"] - r["fees"] - r["expenses"]
    r["count"] = q(f"SELECT COUNT(*) FROM fin_entries WHERE {w}")
    r["verifying"] = q(f"SELECT COUNT(*) FROM fin_entries WHERE status='verifying' AND {w}")
    return r


def by_category(db, kind, cur="LKR", event_id=None, start=None, end=None):
    """[(category_key, label, amount_minor)] where the amount is money actually received/paid (expenses, revenue) or refunded."""
    w, a = _where(cur, event_id, start, end)
    col = "amount_minor" if kind == "refund" else "received_minor"
    rows = db.all(f"SELECT category, SUM({col}) s FROM fin_entries WHERE kind=? AND status<>'cancelled' AND {w} GROUP BY category", (kind, *a))
    got = {r["category"]: r["s"] for r in rows}
    cats = REV_CATEGORIES if kind == "revenue" else EXP_CATEGORIES if kind == "expense" else [REFUND_CATEGORY]
    out = [(k, lbl, got.get(k, 0)) for k, lbl in cats]
    return out


def monthly(db, cur="LKR", months=12, event_id=None, today=None):
    today = today or datetime.now(timezone.utc).date()
    keys = []
    y, m = today.year, today.month
    for _ in range(months):
        keys.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    keys.reverse()
    w, a = _where(cur, event_id, keys[0] + "-01", None)
    data = {k: {"income": 0, "expenses": 0, "refunds": 0, "fees": 0} for k in keys}
    for r in db.all(f"""SELECT substr(txn_date,1,7) mo, kind, SUM(CASE WHEN kind='refund' THEN amount_minor ELSE received_minor END) s, SUM(fee_minor) f
                       FROM fin_entries WHERE status<>'cancelled' AND {w} GROUP BY mo, kind""", a):
        if r["mo"] in data:
            d = data[r["mo"]]
            if r["kind"] == "revenue":
                d["income"] += r["s"]; d["fees"] += r["f"]
            elif r["kind"] == "expense":
                d["expenses"] += r["s"]
            else:
                d["refunds"] += r["s"]
    return [dict(month=k, net=v["income"] - v["expenses"] - v["refunds"] - v["fees"], **v) for k, v in data.items()]


def by_event(db, cur="LKR", start=None, end=None):
    w, a = _where(cur, None, start, end)
    rows = db.all(f"""SELECT f.event_id, COALESCE(e.name,'Not linked to an event') name, e.event_date,
        SUM(CASE WHEN f.kind='revenue' AND f.status<>'cancelled' THEN f.received_minor ELSE 0 END) revenue,
        SUM(CASE WHEN f.kind='revenue' AND f.status IN ('pending','partial','verifying') THEN f.amount_minor-f.received_minor ELSE 0 END) outstanding,
        SUM(CASE WHEN f.kind='expense' AND f.status<>'cancelled' THEN f.received_minor ELSE 0 END) expenses,
        SUM(CASE WHEN f.kind='refund' AND f.status<>'cancelled' THEN f.amount_minor ELSE 0 END) refunds,
        SUM(CASE WHEN f.kind='revenue' AND f.status IN ('received','partial','refunded') THEN f.fee_minor ELSE 0 END) fees
        FROM fin_entries f LEFT JOIN events e ON e.id=f.event_id WHERE {w.replace('currency', 'f.currency').replace('event_id', 'f.event_id').replace('txn_date', 'f.txn_date')}
        GROUP BY f.event_id ORDER BY (e.event_date IS NULL), e.event_date DESC""", a)
    out = []
    for r in rows:
        d = dict(r)
        d["net"] = d["revenue"] - d["refunds"] - d["fees"] - d["expenses"]
        out.append(d)
    return out


def reconcile(db, cur="LKR"):
    """Compare the ledger with the ticketing and payment tables. Returns [(label, ok, detail)]."""
    pay = db.scalar("SELECT COALESCE(SUM(amount_minor),0) FROM payments WHERE status IN ('paid','refunded') AND currency=?", (cur,)) or 0
    led = db.scalar("SELECT COALESCE(SUM(amount_minor),0) FROM fin_entries WHERE source='gateway' AND kind='revenue' AND status IN ('received','refunded') AND currency=?", (cur,)) or 0
    ref = db.scalar("SELECT COALESCE(SUM(amount_minor),0) FROM refunds r JOIN orders o ON o.id=r.order_id WHERE o.currency=?", (cur,)) or 0
    ledr = db.scalar("SELECT COALESCE(SUM(amount_minor),0) FROM fin_entries WHERE source='ticketing' AND kind='refund' AND currency=?", (cur,)) or 0
    ver = db.scalar("SELECT COUNT(*) FROM fin_entries WHERE status='verifying'") or 0
    return [("Verified card payments in the ledger match the payment records", pay == led, f"payments {money(pay, cur)} · ledger {money(led, cur)}"),
            ("Refunds recorded on orders match the ledger", ref == ledr, f"orders {money(ref, cur)} · ledger {money(ledr, cur)}"),
            ("No records are waiting for verification", ver == 0, f"{ver} record(s) under verification")]
