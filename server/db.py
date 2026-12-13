"""Database layer: SQLite (WAL) with plain portable SQL, explicit transactions and a tiny migration runner.

Money is always stored as integer minor units (cents). Timestamps are UTC ISO-8601 strings.
To move to PostgreSQL later, swap this module (the SQL is ANSI apart from INSERT OR IGNORE / PRAGMA).
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

SCHEMA_V1 = """
CREATE TABLE users (
  id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('superadmin','admin','finance','gate')),
  active INTEGER NOT NULL DEFAULT 1, failed_logins INTEGER NOT NULL DEFAULT 0, locked_until TEXT,
  created_at TEXT NOT NULL, last_login_at TEXT
);

CREATE TABLE events (
  id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
  ticket_prefix TEXT NOT NULL,                       -- 2 chars used in ticket numbers
  description TEXT NOT NULL DEFAULT '', info TEXT NOT NULL DEFAULT '',   -- info = essential info printed on the ticket
  event_date TEXT NOT NULL, event_time TEXT NOT NULL, venue TEXT NOT NULL, venue_address TEXT NOT NULL DEFAULT '',
  poster_path TEXT, brand_primary TEXT NOT NULL DEFAULT '#047A4A', brand_accent TEXT NOT NULL DEFAULT '#12A66A',
  brand_bg TEXT NOT NULL DEFAULT '#080A09',
  currency TEXT NOT NULL DEFAULT 'LKR',
  published INTEGER NOT NULL DEFAULT 0, ticketing_enabled INTEGER NOT NULL DEFAULT 0,
  max_tickets_per_order INTEGER NOT NULL DEFAULT 10,
  fee_percent_bp INTEGER NOT NULL DEFAULT 0, fee_fixed_minor INTEGER NOT NULL DEFAULT 0, fee_label TEXT NOT NULL DEFAULT 'Service fee',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE ticket_categories (
  id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
  name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  price_minor INTEGER NOT NULL CHECK (price_minor > 0),
  quantity_total INTEGER NOT NULL CHECK (quantity_total >= 0),
  max_per_order INTEGER NOT NULL DEFAULT 10 CHECK (max_per_order >= 1),
  sales_start TEXT, sales_end TEXT,                  -- UTC; NULL = open-ended
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','hidden')),
  require_attendee INTEGER NOT NULL DEFAULT 1, sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE (event_id, name)
);

CREATE TABLE orders (
  id INTEGER PRIMARY KEY, public_id TEXT NOT NULL UNIQUE, event_id INTEGER NOT NULL REFERENCES events(id),
  buyer_name TEXT NOT NULL, buyer_email TEXT NOT NULL, buyer_phone TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending_payment','paid','failed','cancelled','expired','paid_unfulfilled','refunded')),
  currency TEXT NOT NULL, subtotal_minor INTEGER NOT NULL, fee_minor INTEGER NOT NULL, total_minor INTEGER NOT NULL,
  access_token TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE,
  reserved_until TEXT, created_at TEXT NOT NULL, paid_at TEXT, ip TEXT
);
CREATE INDEX idx_orders_email ON orders(buyer_email);
CREATE INDEX idx_orders_event ON orders(event_id, status);

CREATE TABLE order_items (
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  category_id INTEGER NOT NULL REFERENCES ticket_categories(id), category_name TEXT NOT NULL,
  unit_price_minor INTEGER NOT NULL, quantity INTEGER NOT NULL CHECK (quantity > 0), line_total_minor INTEGER NOT NULL
);
CREATE TABLE order_attendees (            -- attendee details captured at checkout (before payment, no ticket yet)
  id INTEGER PRIMARY KEY, order_item_id INTEGER NOT NULL REFERENCES order_items(id) ON DELETE CASCADE,
  position INTEGER NOT NULL, name TEXT NOT NULL, email TEXT, UNIQUE (order_item_id, position)
);

CREATE TABLE payments (
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id), gateway TEXT NOT NULL,
  gateway_ref TEXT NOT NULL UNIQUE,         -- our merchant reference sent to the gateway (one per attempt)
  gateway_txn_id TEXT,                      -- gateway's own payment id once known
  status TEXT NOT NULL CHECK (status IN ('initiated','pending','paid','failed','cancelled','amount_mismatch','refunded')),
  amount_minor INTEGER NOT NULL, currency TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX uq_payment_txn ON payments(gateway, gateway_txn_id) WHERE gateway_txn_id IS NOT NULL;
CREATE INDEX idx_payments_order ON payments(order_id);

CREATE TABLE payment_events (             -- every webhook/verification received; unique key makes replays harmless
  id INTEGER PRIMARY KEY, gateway TEXT NOT NULL, event_key TEXT NOT NULL, gateway_ref TEXT, signature_valid INTEGER NOT NULL,
  outcome TEXT NOT NULL, summary TEXT, created_at TEXT NOT NULL, UNIQUE (gateway, event_key)
);

CREATE TABLE ticket_sequences (           -- one counter per (code, YYMMDD); owned by exactly one event
  prefix TEXT NOT NULL, yymmdd TEXT NOT NULL, event_id INTEGER NOT NULL REFERENCES events(id),
  last_seq INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (prefix, yymmdd)
);

CREATE TABLE tickets (
  id INTEGER PRIMARY KEY, ticket_number TEXT NOT NULL UNIQUE,
  order_id INTEGER NOT NULL REFERENCES orders(id), order_item_id INTEGER NOT NULL REFERENCES order_items(id),
  event_id INTEGER NOT NULL REFERENCES events(id), category_id INTEGER NOT NULL REFERENCES ticket_categories(id),
  category_name TEXT NOT NULL, attendee_name TEXT, attendee_email TEXT,
  qr_token TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'valid' CHECK (status IN ('valid','redeemed','void')),
  number_date TEXT NOT NULL, seq INTEGER NOT NULL, pdf_path TEXT, pdf_sha256 TEXT,
  issued_at TEXT NOT NULL, redeemed_at TEXT, redeemed_by INTEGER REFERENCES users(id),
  UNIQUE (order_item_id, seq), UNIQUE (event_id, number_date, seq)
);
CREATE INDEX idx_tickets_order ON tickets(order_id);
CREATE INDEX idx_tickets_event ON tickets(event_id, status);

CREATE TABLE ticket_scans (               -- individual verification record for every scan attempt
  id INTEGER PRIMARY KEY, ticket_id INTEGER REFERENCES tickets(id), presented TEXT NOT NULL,
  result TEXT NOT NULL, user_id INTEGER REFERENCES users(id), gate TEXT, created_at TEXT NOT NULL
);

CREATE TABLE email_outbox (
  id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), kind TEXT NOT NULL, to_email TEXT NOT NULL,
  subject TEXT NOT NULL, body_text TEXT NOT NULL, body_html TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','failed')),
  attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, created_at TEXT NOT NULL, sent_at TEXT
);

CREATE TABLE audit_log (                  -- append-only: the application never updates or deletes rows here
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, actor_type TEXT NOT NULL, actor_id INTEGER, actor_label TEXT,
  action TEXT NOT NULL, entity_type TEXT, entity_id TEXT, details TEXT, ip TEXT
);
CREATE INDEX idx_audit_entity ON audit_log(entity_type, entity_id);
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_log BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_log BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
"""

SCHEMA_V2 = """
ALTER TABLE events ADD COLUMN seo_noindex INTEGER NOT NULL DEFAULT 0;   -- 1 = keep this event out of search engines and the sitemap
"""

SCHEMA_V3 = """
-- Stage 10: complete admin dashboard & content management
ALTER TABLE events ADD COLUMN cover_media_id INTEGER;
ALTER TABLE events ADD COLUMN featured INTEGER NOT NULL DEFAULT 0;
ALTER TABLE events ADD COLUMN category_id INTEGER;

CREATE TABLE event_categories (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, slug TEXT NOT NULL UNIQUE, sort_order INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);

CREATE TABLE media (
  id INTEGER PRIMARY KEY, stored_name TEXT NOT NULL UNIQUE, original_name TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('image','video')),
  mime TEXT NOT NULL, size_bytes INTEGER NOT NULL, width INTEGER, height INTEGER,
  alt TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '', event_id INTEGER REFERENCES events(id) ON DELETE SET NULL,
  created_by INTEGER, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX idx_media_event ON media(event_id);

CREATE TABLE event_gallery (
  id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE, sort_order INTEGER NOT NULL DEFAULT 0, UNIQUE (event_id, media_id)
);

CREATE TABLE site_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT);
CREATE TABLE site_content (                                                  -- homepage/about/contact/footer text; draft is previewed, published is public
  key TEXT PRIMARY KEY, published TEXT, draft TEXT, updated_at TEXT NOT NULL, updated_by TEXT
);

CREATE TABLE announcements (
  id INTEGER PRIMARY KEY, message TEXT NOT NULL, link_label TEXT NOT NULL DEFAULT '', link_url TEXT NOT NULL DEFAULT '',
  starts_at TEXT, ends_at TEXT, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE promos (
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', button_label TEXT NOT NULL DEFAULT '', button_url TEXT NOT NULL DEFAULT '',
  media_id INTEGER REFERENCES media(id) ON DELETE SET NULL, active INTEGER NOT NULL DEFAULT 1, sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE notifications (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', link TEXT,
  created_at TEXT NOT NULL, read_at TEXT, read_by TEXT
);
CREATE INDEX idx_notifications_unread ON notifications(read_at, id);

CREATE TABLE password_resets (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, token_hash TEXT NOT NULL UNIQUE,
  expires_at TEXT NOT NULL, used_at TEXT, created_at TEXT NOT NULL
);

CREATE TABLE refunds (                                                       -- record of money returned (done in the gateway dashboard)
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id), kind TEXT NOT NULL CHECK (kind IN ('full','partial')),
  amount_minor INTEGER NOT NULL CHECK (amount_minor > 0), reason TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '',
  created_by TEXT, created_at TEXT NOT NULL
);
CREATE INDEX idx_refunds_order ON refunds(order_id);
"""

NEW_ROLES = ("superadmin", "admin", "event_manager", "ticketing_manager", "finance", "content_manager", "gate")


def _v3_users_roles(db):
    """SQLite cannot alter a CHECK constraint, so the users table is rebuilt with the wider role list (data kept)."""
    roles = ",".join(f"'{r}'" for r in NEW_ROLES)
    db.execute(f"""CREATE TABLE users_new (
      id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, password_hash TEXT NOT NULL,
      role TEXT NOT NULL CHECK (role IN ({roles})),
      active INTEGER NOT NULL DEFAULT 1, failed_logins INTEGER NOT NULL DEFAULT 0, locked_until TEXT,
      created_at TEXT NOT NULL, last_login_at TEXT)""")
    db.execute("INSERT INTO users_new SELECT id,email,name,password_hash,role,active,failed_logins,locked_until,created_at,last_login_at FROM users")
    db.execute("DROP TABLE users")
    db.execute("ALTER TABLE users_new RENAME TO users")


def _v3(db):
    for stmt in _split(SCHEMA_V3):
        db.execute(stmt)
    _v3_users_roles(db)
    bad = db.all("PRAGMA foreign_key_check")
    if bad:
        raise RuntimeError("foreign key check failed after migration 3")


SCHEMA_V4 = """
ALTER TABLE users ADD COLUMN totp_secret TEXT;
ALTER TABLE users ADD COLUMN totp_enabled INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN totp_last_step INTEGER NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN consent_at TEXT;
ALTER TABLE orders ADD COLUMN consent_version TEXT;
ALTER TABLE orders ADD COLUMN anonymised_at TEXT;
CREATE TABLE privacy_requests (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('access','erase','correct','object','other')),
  subject_email TEXT NOT NULL, details TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','done','rejected')),
  received_at TEXT NOT NULL, due_at TEXT, completed_at TEXT, handled_by TEXT, outcome TEXT NOT NULL DEFAULT ''
);
CREATE TABLE backups (
  id INTEGER PRIMARY KEY, filename TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, size_bytes INTEGER NOT NULL, sha256 TEXT NOT NULL,
  encrypted INTEGER NOT NULL DEFAULT 0, includes_media INTEGER NOT NULL DEFAULT 1, verified_at TEXT, verify_ok INTEGER, created_by TEXT
);
CREATE INDEX idx_audit_action ON audit_log(action, ts);
CREATE INDEX idx_audit_ts ON audit_log(ts);
"""


def _v4(db):
    for stmt in _split(SCHEMA_V4):
        db.execute(stmt)


SCHEMA_V5 = """
CREATE TABLE fin_entries (                       -- the finance ledger: manual records plus records created automatically from verified payments
  id INTEGER PRIMARY KEY,
  txn_id TEXT NOT NULL UNIQUE,                   -- REV-2026-000001 / EXP-... / REF-...
  kind TEXT NOT NULL CHECK (kind IN ('revenue','expense','refund')),
  title TEXT NOT NULL, category TEXT NOT NULL,
  amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
  received_minor INTEGER NOT NULL DEFAULT 0 CHECK (received_minor >= 0 AND received_minor <= amount_minor),   -- money actually received (revenue) or paid (expense)
  fee_minor INTEGER NOT NULL DEFAULT 0 CHECK (fee_minor >= 0),                                               -- payment processing fee, only when known
  currency TEXT NOT NULL DEFAULT 'LKR',
  party TEXT NOT NULL DEFAULT '',                -- payer / sponsor, or recipient of an expense
  event_id INTEGER REFERENCES events(id),
  method TEXT NOT NULL DEFAULT '', txn_date TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK (status IN ('received','pending','partial','refunded','cancelled','verifying')),
  description TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL CHECK (source IN ('manual','gateway','ticketing')),   -- manual = typed in; gateway = created from a signature-verified payment; ticketing = from a refund recorded on an order
  source_ref TEXT,                               -- payment:<id> / refund:<id>: unique, so the same payment can never be recorded twice
  order_id INTEGER REFERENCES orders(id), payment_id INTEGER REFERENCES payments(id), parent_id INTEGER REFERENCES fin_entries(id),
  verified_by TEXT, verified_at TEXT, verify_note TEXT NOT NULL DEFAULT '',
  archived_at TEXT, archived_by TEXT,
  created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_by TEXT, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX uq_fin_source ON fin_entries(source, source_ref) WHERE source_ref IS NOT NULL;
CREATE UNIQUE INDEX uq_fin_manual_ref ON fin_entries(kind, lower(reference)) WHERE source = 'manual' AND reference <> '' AND status <> 'cancelled';
CREATE INDEX idx_fin_date ON fin_entries(txn_date);
CREATE INDEX idx_fin_event ON fin_entries(event_id);
CREATE INDEX idx_fin_kind ON fin_entries(kind, status);
CREATE INDEX idx_fin_order ON fin_entries(order_id);
CREATE TRIGGER fin_no_delete BEFORE DELETE ON fin_entries BEGIN SELECT RAISE(ABORT, 'financial records are archived, never deleted'); END;
CREATE TRIGGER fin_fixed_fields BEFORE UPDATE ON fin_entries WHEN NEW.txn_id <> OLD.txn_id OR NEW.kind <> OLD.kind OR NEW.source <> OLD.source OR IFNULL(NEW.source_ref,'') <> IFNULL(OLD.source_ref,'') OR NEW.created_by <> OLD.created_by OR NEW.created_at <> OLD.created_at OR (OLD.source <> 'manual' AND (NEW.amount_minor <> OLD.amount_minor OR NEW.currency <> OLD.currency OR IFNULL(NEW.order_id,0) <> IFNULL(OLD.order_id,0) OR IFNULL(NEW.payment_id,0) <> IFNULL(OLD.payment_id,0))) BEGIN SELECT RAISE(ABORT, 'this financial field cannot be changed'); END;
CREATE TABLE fin_documents (                     -- receipts, invoices, proof of payment (files live in storage/finance, never in a public folder)
  id INTEGER PRIMARY KEY, entry_id INTEGER NOT NULL REFERENCES fin_entries(id), stored_name TEXT NOT NULL UNIQUE, original_name TEXT NOT NULL,
  mime TEXT NOT NULL, size_bytes INTEGER NOT NULL, sha256 TEXT NOT NULL, uploaded_by TEXT NOT NULL, uploaded_at TEXT NOT NULL
);
CREATE INDEX idx_fin_docs_entry ON fin_documents(entry_id);
CREATE TRIGGER fin_docs_no_update BEFORE UPDATE ON fin_documents BEGIN SELECT RAISE(ABORT, 'documents are append-only'); END;
CREATE TRIGGER fin_docs_no_delete BEFORE DELETE ON fin_documents BEGIN SELECT RAISE(ABORT, 'documents are append-only'); END;
CREATE TABLE fin_counters (key TEXT PRIMARY KEY, last_seq INTEGER NOT NULL);
"""


def _v5(db):
    for stmt in _split(SCHEMA_V5):
        db.execute(stmt)


SCHEMA_V6 = """
-- approved: 0 = signed up themselves, waiting for an administrator to choose their role
ALTER TABLE users ADD COLUMN approved INTEGER NOT NULL DEFAULT 1;
ALTER TABLE users ADD COLUMN signed_up_at TEXT;
-- app_secrets holds hashed values only (never shown, never part of the public site settings)
CREATE TABLE app_secrets (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT);
"""

def _v7(db):
    db.execute("""CREATE TABLE event_portfolio (event_id INTEGER PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,
      overview TEXT NOT NULL DEFAULT '', highlights TEXT NOT NULL DEFAULT '', stats TEXT NOT NULL DEFAULT '',
      stats_verified INTEGER NOT NULL DEFAULT 0, sponsors TEXT NOT NULL DEFAULT '', coverage TEXT NOT NULL DEFAULT '')""")
    names = ["Corporate Events", "Entertainment Events", "Concerts and Music", "Cultural Events", "Educational Events",
             "Community Events", "Private and Special Events"]
    for i, n in enumerate(names):
        db.execute("INSERT OR IGNORE INTO event_categories (name,slug,sort_order,created_at) VALUES (?,?,?,?)",
                   (n, n.lower().replace(" ", "-"), i, utcnow()))


def _v8(db):
    db.execute("""CREATE TABLE inquiries (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new',
      name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL, kind TEXT NOT NULL, event_type TEXT NOT NULL DEFAULT '',
      audience TEXT NOT NULL DEFAULT '', preferred_date TEXT NOT NULL DEFAULT '', venue TEXT NOT NULL DEFAULT '',
      budget TEXT NOT NULL DEFAULT '', message TEXT NOT NULL)""")


SCHEMA_V9 = """
-- Visitor (ticket buyer) accounts. Kept completely separate from staff `users`: a customer can never reach /admin.
CREATE TABLE customers (
  id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE, name TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '',
  password_hash TEXT NOT NULL, email_verified_at TEXT, active INTEGER NOT NULL DEFAULT 1,
  failed_logins INTEGER NOT NULL DEFAULT 0, locked_until TEXT,
  consent_at TEXT, consent_version TEXT, created_at TEXT NOT NULL, last_login_at TEXT
);
-- one-time links for email verification and password reset; only a hash of the token is stored
CREATE TABLE customer_tokens (
  id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  purpose TEXT NOT NULL CHECK (purpose IN ('verify','reset')), token_hash TEXT NOT NULL UNIQUE,
  expires_at TEXT NOT NULL, used_at TEXT, created_at TEXT NOT NULL
);
ALTER TABLE orders ADD COLUMN customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL;
CREATE INDEX idx_orders_customer ON orders(customer_id);
"""

SCHEMA_V10 = """
-- 6-digit email codes (OTP) for confirming a visitor's email. Only an HMAC of the code is stored; wrong guesses are counted per code.
CREATE TABLE customer_otps (
  id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  code_hash TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, expires_at TEXT NOT NULL, used_at TEXT, created_at TEXT NOT NULL
);
CREATE INDEX idx_customer_otps_customer ON customer_otps(customer_id)
"""

MIGRATIONS = [(1, SCHEMA_V1), (2, SCHEMA_V2), (3, _v3), (4, _v4), (5, _v5), (6, SCHEMA_V6), (7, _v7), (8, _v8), (9, SCHEMA_V9), (10, SCHEMA_V10)]


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DB:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, isolation_level=None, timeout=20, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA trusted_schema=OFF")       # SQL in the schema (views/triggers) cannot call risky functions
        self.conn.execute("PRAGMA secure_delete=ON")         # deleted/erased personal data is overwritten, not left in free pages
        self.conn.execute("PRAGMA busy_timeout=20000")
        self._depth = 0

    def execute(self, sql, params=()):
        return self.conn.execute(sql, params)

    def one(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()

    def all(self, sql, params=()):
        return self.conn.execute(sql, params).fetchall()

    def scalar(self, sql, params=()):
        r = self.conn.execute(sql, params).fetchone()
        return r[0] if r else None

    @contextmanager
    def tx(self):
        """BEGIN IMMEDIATE takes the write lock up-front, so capacity checks and ticket-number allocation
        inside it cannot interleave with another writer. Re-entrant."""
        if self._depth:
            self._depth += 1
            try:
                yield self
            finally:
                self._depth -= 1
            return
        self.conn.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            yield self
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        finally:
            self._depth = 0

    def close(self):
        self.conn.close()


def migrate(db: DB):
    db.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    current = db.scalar("SELECT COALESCE(MAX(version),0) FROM schema_version")
    for version, sql in MIGRATIONS:
        if version > current:
            if callable(sql):                                   # Python migration (needs foreign keys off while tables are rebuilt)
                db.execute("PRAGMA foreign_keys=OFF")
                try:
                    with db.tx():
                        sql(db)
                        db.execute("INSERT INTO schema_version VALUES (?,?)", (version, utcnow()))
                finally:
                    db.execute("PRAGMA foreign_keys=ON")
                continue
            with db.tx():
                for stmt in _split(sql):
                    db.execute(stmt)
                db.execute("INSERT INTO schema_version VALUES (?,?)", (version, utcnow()))


def _split(script: str):
    """Split on ';' at statement ends, keeping CREATE TRIGGER ... BEGIN ... END; bodies together."""
    out, buf, in_trigger = [], [], False
    for line in script.splitlines():
        s = line.strip()
        if not s or s.startswith("--"):
            continue
        buf.append(line)
        if s.upper().startswith("CREATE TRIGGER"):
            in_trigger = True
        if in_trigger:
            if s.rstrip(";").upper().endswith("END"):
                out.append("\n".join(buf)); buf, in_trigger = [], False
        elif s.endswith(";"):
            out.append("\n".join(buf)); buf = []
    if buf:
        out.append("\n".join(buf))
    return out
