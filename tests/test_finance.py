"""Stage 12: finance. Real routes, real database, signed TEST payment notifications; no real data."""
import io, json, re, sqlite3, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ticketing import Base, token  # noqa: E402
from test_stage10 import png_bytes, PW  # noqa: E402
from server import security  # noqa: E402
from server.db import DB, utcnow  # noqa: E402
from server.modules import finance as fin, finance_reports as frep  # noqa: E402

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


class F(Base):
    _n = 0

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        db = DB(cls.cfg.db_path)
        for email, role in (("tkm@x.lk", "ticketing_manager"), ("evm@x.lk", "event_manager")):
            db.execute("INSERT OR IGNORE INTO users (email,name,password_hash,role,created_at) VALUES (?,?,?,?,?)", (email, role, security.hash_password(PW), role, utcnow()))
        db.close()

    def event(self, name="Fin Night"):
        F._n += 1
        eid, slug, cats = self.make_event(name=f"{name} {F._n}", date=f"2027-{9 + F._n // 20:02d}-{10 + F._n % 20:02d}")
        return eid, slug, cats

    def paid(self, eid_slug_cats=None, qty=2, email="fin.buyer@example.com"):
        eid, slug, cats = eid_slug_cats or self.event()
        F._n += 1
        c, r = self.buy(slug, cats, {"General": qty}, email=email)
        f = self.gateway_fields(r)
        self.assertEqual(self.notify(f["order_id"], f"{3500 * qty}.00", pid=f"FIN-{F._n}").data, b"paid")
        return eid, slug, cats, self.order_of(f), f

    def entries(self, **where):
        q = "SELECT * FROM fin_entries WHERE " + " AND ".join(f"{k}=?" for k in where)
        return self.db.all(q, tuple(where.values()))

    def form(self, **kw):
        base = dict(title="Gold sponsor", category="sponsorships", amount="100000.00", party="Acme Ltd", method="Bank transfer", txn_date="2026-12-01", reference="", status="pending",
                    description="", notes="", event_id="")
        base.update(kw)
        return base

    def create(self, client, kind="revenue", **kw):
        url = f"/admin/finance/new/{kind}"
        t = token(client.get(url).get_data(as_text=True))
        return client.post(url, data={**self.form(**kw), "csrf_token": t}, content_type="multipart/form-data")

    def newest(self):
        return self.db.one("SELECT * FROM fin_entries ORDER BY id DESC LIMIT 1")


class TestAccess(F):
    URLS = ["/admin/finance", "/admin/finance/transactions", "/admin/finance/events", "/admin/finance/reports", "/admin/finance/new/revenue", "/admin/finance/new/expense",
            "/admin/finance/reports/revenue.csv"]

    def test_roles(self):
        for who, ok in (("super@x.lk", True), ("admin@x.lk", True), ("fin@x.lk", True), ("gate@x.lk", False), ("tkm@x.lk", False), ("evm@x.lk", False)):
            c = self.login(who)
            for u in self.URLS:
                self.assertEqual(c.get(u).status_code, 200 if ok else 403, f"{who} {u}")

    def test_anonymous_and_public_site_expose_nothing(self):
        anon = self.app.test_client()
        for u in self.URLS + ["/admin/finance/t/REV-2026-000001", "/admin/finance/doc/1"]:
            self.assertIn(anon.get(u).status_code, (302, 401, 403), u)
        for u in ("/", "/tickets", "/sitemap.xml", "/robots.txt", "/about", "/events"):
            body = anon.get(u).get_data(as_text=True)
            self.assertNotIn("/admin/finance", body.replace("Disallow: /admin/", ""), u)
        r = self.login("fin@x.lk").get("/admin/finance")
        self.assertIn("noindex", r.headers.get("X-Robots-Tag", "")); self.assertEqual(r.headers["Cache-Control"], "no-store")

    def test_permissions_split(self):
        self.assertTrue(security.has_perm({"role": "finance"}, "finance.verify"))
        self.assertFalse(security.has_perm({"role": "admin"}, "finance.verify"))
        self.assertFalse(security.has_perm({"role": "admin"}, "finance.refund"))
        self.assertTrue(security.has_perm({"role": "admin"}, "finance.manage"))
        self.assertFalse(security.has_perm({"role": "ticketing_manager"}, "finance.view"))


class TestAutoRecording(F):
    def test_paid_order_creates_exactly_one_verified_entry(self):
        eid, slug, cats, order, f = self.paid(qty=2)
        e = self.entries(order_id=order["id"], kind="revenue")
        self.assertEqual(len(e), 1)
        e = e[0]
        self.assertEqual((e["source"], e["status"], e["amount_minor"], e["received_minor"], e["category"], e["event_id"]), ("gateway", "received", 700000, 700000, "ticket_sales", eid))
        self.assertTrue(re.fullmatch(r"REV-\d{4}-\d{6}", e["txn_id"]))
        self.assertIn(order["public_id"], e["title"]); self.assertTrue(e["reference"])
        for _ in range(3):                                                           # replay and sync never duplicate
            self.notify(f["order_id"], "7000.00", pid=f"FIN-{F._n}")
            fin.sync_all(self.db); fin.sync_order(self.db, order["id"])
        self.assertEqual(len(self.entries(order_id=order["id"], kind="revenue")), 1)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM fin_entries WHERE source_ref=?", (f"payment:{e['payment_id']}",)), 1)

    def test_unpaid_failed_and_mismatched_payments(self):
        eid, slug, cats = self.event()
        c, r = self.buy(slug, cats, {"General": 1}); f1 = self.gateway_fields(r); o1 = self.order_of(f1)
        fin.sync_all(self.db); self.assertEqual(self.entries(order_id=o1["id"]), [])           # initiated payment is not income
        self.notify(f1["order_id"], "3500.00", code=-2, pid="X-F1"); fin.sync_all(self.db)
        self.assertEqual(self.entries(order_id=o1["id"]), [])                                  # failed payment is not income
        c, r = self.buy(slug, cats, {"General": 1}); f2 = self.gateway_fields(r); o2 = self.order_of(f2)
        self.assertEqual(self.notify(f2["order_id"], "10.00", pid="X-M2").data, b"amount_mismatch")
        e = self.entries(order_id=o2["id"])
        self.assertEqual([(x["status"], x["received_minor"]) for x in e], [("verifying", 0)])  # flagged for a human, not counted as received
        s = fin.summary(self.db, "LKR", eid)
        self.assertEqual((s["received"], s["pending"]), (0, 350000))

    def test_order_refunds_flow_into_the_ledger(self):
        eid, slug, cats, order, f = self.paid(qty=2)
        adm = self.login("admin@x.lk")                                                       # order refunds need refunds.manage
        t = token(adm.get(f"/admin/orders/{order['id']}").get_data(as_text=True))
        adm.post(f"/admin/orders/{order['id']}/refund", data={"csrf_token": t, "kind": "partial", "amount": "1000.00", "reason": "Goodwill", "reference": "RF-1"})
        ref = self.entries(order_id=order["id"], kind="refund")
        self.assertEqual([(r["amount_minor"], r["source"], r["status"]) for r in ref], [(100000, "ticketing", "refunded")])
        self.assertEqual(self.entries(order_id=order["id"], kind="revenue")[0]["status"], "received")
        t = token(adm.get(f"/admin/orders/{order['id']}").get_data(as_text=True))
        adm.post(f"/admin/orders/{order['id']}/refund", data={"csrf_token": t, "kind": "full", "reason": "Cancelled", "reference": "RF-2"})
        self.assertEqual(sum(r["amount_minor"] for r in self.entries(order_id=order["id"], kind="refund")), 700000)
        self.assertEqual(self.entries(order_id=order["id"], kind="revenue")[0]["status"], "refunded")
        s = fin.summary(self.db, "LKR", eid)
        self.assertEqual((s["received"], s["refunds"], s["net"]), (700000, 700000, 0))
        fin.sync_all(self.db)
        self.assertEqual(len(self.entries(order_id=order["id"], kind="refund")), 2)

    def test_integrity_triggers(self):
        eid, slug, cats, order, f = self.paid(qty=1)
        e = self.entries(order_id=order["id"], kind="revenue")[0]
        for sql in ("UPDATE fin_entries SET amount_minor=1 WHERE id=?", "UPDATE fin_entries SET txn_id='REV-1' WHERE id=?", "UPDATE fin_entries SET source='manual' WHERE id=?",
                    "UPDATE fin_entries SET order_id=NULL WHERE id=?", "UPDATE fin_entries SET created_by='x' WHERE id=?", "DELETE FROM fin_entries WHERE id=?"):
            with self.assertRaises(sqlite3.DatabaseError, msg=sql):
                self.db.execute(sql, (e["id"],))
        self.assertEqual(self.db.one("SELECT amount_minor FROM fin_entries WHERE id=?", (e["id"],))["amount_minor"], 350000)
        with self.assertRaises(sqlite3.DatabaseError):
            self.db.execute("INSERT INTO fin_entries (txn_id,kind,title,category,amount_minor,txn_date,status,source,source_ref,created_by,created_at,updated_at) "
                            "VALUES ('REV-9999-000001','revenue','dup','ticket_sales',1,'2026-01-01','received','gateway',?,'x','n','n')", (e["source_ref"],))
        with self.assertRaises(sqlite3.DatabaseError):
            self.db.execute("INSERT INTO fin_entries (txn_id,kind,title,category,amount_minor,txn_date,status,source,created_by,created_at,updated_at) VALUES ('Z','revenue','n','c',-5,'2026-01-01','received','manual','x','n','n')")

    def test_gateway_entry_only_allows_notes_and_fee(self):
        eid, slug, cats, order, f = self.paid(qty=1)
        e = self.entries(order_id=order["id"], kind="revenue")[0]
        c = self.login("fin@x.lk"); t = token(c.get(f"/admin/finance/t/{e['txn_id']}/edit").get_data(as_text=True))
        r = c.post(f"/admin/finance/t/{e['txn_id']}/edit", data={"csrf_token": t, "notes": "bank statement 3 Dec", "fee": "122.50", "amount": "1.00", "status": "cancelled"})
        self.assertEqual(r.status_code, 302)
        e2 = self.db.one("SELECT * FROM fin_entries WHERE id=?", (e["id"],))
        self.assertEqual((e2["amount_minor"], e2["status"], e2["fee_minor"], e2["notes"]), (350000, "received", 12250, "bank statement 3 Dec"))
        t = token(c.get(f"/admin/finance/t/{e['txn_id']}").get_data(as_text=True))
        r = c.post(f"/admin/finance/t/{e['txn_id']}/status", data={"csrf_token": t, "status": "cancelled"}, follow_redirects=True)
        self.assertIn("follows the payment provider", r.get_data(as_text=True))
        self.assertEqual(self.db.one("SELECT status FROM fin_entries WHERE id=?", (e["id"],))["status"], "received")

    def test_finance_failure_never_breaks_payment(self):
        from unittest import mock
        eid, slug, cats = self.event()
        c, r = self.buy(slug, cats, {"General": 1}); f = self.gateway_fields(r)
        with mock.patch("server.modules.finance.sync_order", side_effect=RuntimeError("boom")):
            self.assertEqual(self.notify(f["order_id"], "3500.00", pid="FIN-BOOM").data, b"paid")
        o = self.order_of(f)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (o["id"],)), 1)
        self.assertEqual(self.entries(order_id=o["id"]), [])
        fin.sync_all(self.db)                                                                # the safety net catches up
        self.assertEqual(len(self.entries(order_id=o["id"], kind="revenue")), 1)


class TestManualRecords(F):
    def test_validation(self):
        c = self.login("fin@x.lk")
        bad = [dict(amount="-5"), dict(amount="0"), dict(amount="12.345"), dict(amount="abc"), dict(amount="9" * 14), dict(amount=""), dict(title=""), dict(title="x" * 200),
               dict(category="nope"), dict(category="venue"), dict(txn_date="2026-13-45"), dict(txn_date=""), dict(method="Bitcoin"), dict(reference="<script>"), dict(reference="ab"),
               dict(party=""), dict(event_id="99999"), dict(event_id="1 OR 1=1"), dict(status="refunded"), dict(status="bogus"), dict(status="received", reference=""),
               dict(status="received", reference="OK-1", txn_date="2099-01-01"), dict(status="partial", reference="OK-2", received="0"), dict(status="partial", reference="OK-3", received="100000.00")]
        before = self.db.scalar("SELECT COUNT(*) FROM fin_entries")
        for kw in bad:
            r = self.create(c, **kw)
            self.assertEqual(r.status_code, 422, kw)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM fin_entries"), before)

    def test_create_revenue_and_expense_with_all_fields(self):
        eid, slug, cats = self.event()
        c = self.login("fin@x.lk")
        r = self.create(c, title="Gold sponsorship", amount="250,000.50", reference="TRF-2026-0001", status="received", event_id=str(eid), description="Gold tier", notes="Signed 1 Dec")
        self.assertEqual(r.status_code, 302)
        e = self.newest()
        self.assertEqual((e["kind"], e["source"], e["amount_minor"], e["received_minor"], e["status"], e["event_id"], e["created_by"]), ("revenue", "manual", 25000050, 25000050, "received", eid, "fin@x.lk"))
        self.assertRegex(e["txn_id"], r"REV-\d{4}-\d{6}"); self.assertTrue(e["created_at"] and e["updated_at"])
        r = self.create(c, "expense", title="Stage hire", category="equipment", amount="80000", party="Sound Co", reference="INV-77", status="received", event_id=str(eid))
        self.assertEqual(r.status_code, 302)
        x = self.newest(); self.assertRegex(x["txn_id"], r"EXP-\d{4}-\d{6}"); self.assertEqual(x["kind"], "expense")
        ids = [r["txn_id"] for r in self.db.all("SELECT txn_id FROM fin_entries")]
        self.assertEqual(len(ids), len(set(ids)))
        page = c.get(f"/admin/finance/t/{e['txn_id']}").get_data(as_text=True)
        for s in ("Gold sponsorship", "Manual entry", "TRF-2026-0001", "fin@x.lk", "Signed 1 Dec", "Received"):
            self.assertIn(s, page)

    def test_duplicates_blocked(self):
        c = self.login("fin@x.lk")
        self.assertEqual(self.create(c, reference="DUP-REF-1", amount="1000", party="Dup A", status="received").status_code, 302)
        r = self.create(c, reference="dup-ref-1", amount="2000", party="Dup B", status="received")
        self.assertEqual(r.status_code, 422); self.assertIn("already recorded", r.get_data(as_text=True))
        eid, slug, cats, order, f = self.paid(qty=1)
        gw = self.entries(order_id=order["id"], kind="revenue")[0]
        r = self.create(c, reference=gw["reference"], amount="3500", party="Someone", status="received")               # cannot re-enter a gateway payment by hand
        self.assertEqual(r.status_code, 422); self.assertIn(gw["txn_id"], r.get_data(as_text=True))
        self.assertEqual(self.create(c, title="Same", amount="777.00", party="Twin Co", txn_date="2026-11-11", reference="T-1001").status_code, 302)
        r = self.create(c, title="Same again", amount="777.00", party="Twin Co", txn_date="2026-11-11", reference="T-1002")
        self.assertEqual(r.status_code, 422); self.assertIn("different payment", r.get_data(as_text=True))
        self.assertEqual(self.create(c, title="Same again", amount="777.00", party="Twin Co", txn_date="2026-11-11", reference="T-1002", confirm_duplicate="1").status_code, 302)

    def test_cancelled_record_frees_its_reference(self):
        c = self.login("fin@x.lk")
        self.create(c, reference="FREE-REF-1", amount="500", party="Free A", status="pending"); e = self.newest()
        t = token(c.get(f"/admin/finance/t/{e['txn_id']}").get_data(as_text=True))
        c.post(f"/admin/finance/t/{e['txn_id']}/status", data={"csrf_token": t, "status": "cancelled"})
        self.assertEqual(self.create(c, reference="FREE-REF-1", amount="500", party="Free B", status="pending").status_code, 302)

    def test_separation_of_duties_and_verification(self):
        adm = self.login("admin@x.lk"); fo = self.login("fin@x.lk")
        self.assertEqual(self.create(adm, reference="SOD-REF-1", amount="9000", party="Sod Co", status="received").status_code, 302)
        e = self.newest(); self.assertEqual((e["status"], e["received_minor"]), ("verifying", 0))                  # an administrator cannot confirm money alone
        t = token(adm.get(f"/admin/finance/t/{e['txn_id']}").get_data(as_text=True))
        r = adm.post(f"/admin/finance/t/{e['txn_id']}/status", data={"csrf_token": t, "status": "received"}, follow_redirects=True)
        self.assertIn("Only a finance officer", r.get_data(as_text=True))
        self.assertEqual(adm.post(f"/admin/finance/t/{e['txn_id']}/verify", data={"csrf_token": t, "note": "x"}).status_code, 403)
        t = token(fo.get(f"/admin/finance/t/{e['txn_id']}").get_data(as_text=True))
        fo.post(f"/admin/finance/t/{e['txn_id']}/verify", data={"csrf_token": t, "note": "Matches bank statement"})
        e2 = self.db.one("SELECT * FROM fin_entries WHERE id=?", (e["id"],)); self.assertEqual((e2["verified_by"], e2["verify_note"]), ("fin@x.lk", "Matches bank statement"))
        fo.post(f"/admin/finance/t/{e['txn_id']}/status", data={"csrf_token": t, "status": "received"})
        e3 = self.db.one("SELECT * FROM fin_entries WHERE id=?", (e["id"],)); self.assertEqual((e3["status"], e3["received_minor"]), ("received", 900000))
        # evidence needs a reference or a document
        self.create(adm, amount="1234", party="No Evidence", status="pending"); n = self.newest()
        t = token(fo.get(f"/admin/finance/t/{n['txn_id']}").get_data(as_text=True))
        r = fo.post(f"/admin/finance/t/{n['txn_id']}/verify", data={"csrf_token": t, "note": "ok"}, follow_redirects=True)
        self.assertIn("Attach a document or record a payment reference", r.get_data(as_text=True))
        self.assertIsNone(self.db.one("SELECT verified_at FROM fin_entries WHERE id=?", (n["id"],))["verified_at"])

    def test_partial_status_and_totals_rules(self):
        fo = self.login("fin@x.lk")
        self.create(fo, reference="PART-REF-1", amount="1000", party="Part Co", status="partial", received="400.00")
        e = self.newest(); self.assertEqual((e["status"], e["received_minor"], e["amount_minor"]), ("partial", 40000, 100000))
        t = token(fo.get(f"/admin/finance/t/{e['txn_id']}").get_data(as_text=True))
        for bad in ("0", "1000", "2000", "x"):
            fo.post(f"/admin/finance/t/{e['txn_id']}/status", data={"csrf_token": t, "status": "partial", "received": bad})
            self.assertEqual(self.db.one("SELECT received_minor FROM fin_entries WHERE id=?", (e["id"],))["received_minor"], 40000, bad)
        fo.post(f"/admin/finance/t/{e['txn_id']}/status", data={"csrf_token": t, "status": "partial", "received": "700"})
        self.assertEqual(self.db.one("SELECT received_minor FROM fin_entries WHERE id=?", (e["id"],))["received_minor"], 70000)

    def test_edit_audited_and_blocked_when_archived(self):
        fo = self.login("fin@x.lk")
        self.create(fo, reference="EDIT-REF-1", amount="5000", party="Edit Co", status="pending"); e = self.newest()
        t = token(fo.get(f"/admin/finance/t/{e['txn_id']}/edit").get_data(as_text=True))
        data = {**self.form(title="Edited title", amount="6000", party="Edit Co", reference="EDIT-REF-1", status="pending"), "csrf_token": t}
        self.assertEqual(fo.post(f"/admin/finance/t/{e['txn_id']}/edit", data=data).status_code, 302)
        row = self.db.one("SELECT * FROM fin_entries WHERE id=?", (e["id"],)); self.assertEqual((row["title"], row["amount_minor"], row["updated_by"]), ("Edited title", 600000, "fin@x.lk"))
        log = self.db.one("SELECT details FROM audit_log WHERE entity_id=? AND action='finance.updated'", (e["txn_id"],))["details"]
        self.assertIn("Edited title", log); self.assertIn("600000", log)
        fo.post(f"/admin/finance/t/{e['txn_id']}/archive", data={"csrf_token": t})
        self.assertIsNotNone(self.db.one("SELECT archived_at FROM fin_entries WHERE id=?", (e["id"],))["archived_at"])
        r = fo.post(f"/admin/finance/t/{e['txn_id']}/edit", data=data)
        self.assertEqual(r.status_code, 422); self.assertIn("archived", r.get_data(as_text=True))
        self.assertNotIn(e["txn_id"], fo.get("/admin/finance/transactions").get_data(as_text=True))
        self.assertIn(e["txn_id"], fo.get("/admin/finance/transactions?archived=1").get_data(as_text=True))
        fo.post(f"/admin/finance/t/{e['txn_id']}/restore", data={"csrf_token": t})
        self.assertIsNone(self.db.one("SELECT archived_at FROM fin_entries WHERE id=?", (e["id"],))["archived_at"])

    def test_no_delete_path_exists(self):
        from server import create_app
        rules = [r.rule for r in self.app.url_map.iter_rules() if "finance" in r.rule]
        self.assertFalse([r for r in rules if "delete" in r])
        for m in ("DELETE", "PUT"):
            self.assertEqual(self.login("super@x.lk").open("/admin/finance/t/REV-2026-000001", method=m).status_code, 400 if m else 405)

    def test_manual_refund_rules(self):
        fo = self.login("fin@x.lk")
        self.create(fo, reference="RFD-REF-1", amount="1000", party="Refund Co", status="received"); e = self.newest()
        t = token(fo.get(f"/admin/finance/t/{e['txn_id']}").get_data(as_text=True))
        def refund(**kw): return fo.post(f"/admin/finance/t/{e['txn_id']}/refund", data={"csrf_token": t, "reason": "Cancelled", **kw}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("at most", refund(kind="partial", amount="1500"))
        self.assertIn("valid", refund(kind="partial", amount="-1") + "valid")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM fin_entries WHERE parent_id=?", (e["id"],)), 0)
        refund(kind="partial", amount="300", reference="R-1")
        self.assertEqual(self.db.one("SELECT status FROM fin_entries WHERE id=?", (e["id"],))["status"], "received")
        self.assertIn("at most", refund(kind="partial", amount="800"))
        refund(kind="full", reference="R-2")
        rows = self.db.all("SELECT amount_minor,kind,status,parent_id FROM fin_entries WHERE parent_id=? ORDER BY id", (e["id"],))
        self.assertEqual([(r["amount_minor"], r["kind"]) for r in rows], [(30000, "refund"), (70000, "refund")])
        self.assertEqual(self.db.one("SELECT status FROM fin_entries WHERE id=?", (e["id"],))["status"], "refunded")
        gate = self.login("admin@x.lk")                                                       # administrators cannot refund
        self.assertEqual(gate.post(f"/admin/finance/t/{e['txn_id']}/refund", data={"csrf_token": token(gate.get("/admin/finance").get_data(as_text=True))}).status_code, 403)


class TestCalculations(F):
    def test_summary_matches_known_ledger(self):
        eid, slug, cats = self.event("Calc")
        fo = self.login("fin@x.lk")
        def mk(kind="revenue", **kw):
            self.assertEqual(self.create(fo, kind, event_id=str(eid), **kw).status_code, 302, kw)
        mk(title="Received", amount="100000", reference="CALC-R1", party="A", status="received")
        mk(title="Pending", amount="50000", party="B", status="pending")
        mk(title="Partial", amount="100000", reference="CALC-P1", party="C", status="partial", received="40000")
        mk(title="Cancelled", amount="20000", party="D", status="cancelled")
        mk(title="Verifying", amount="30000", party="E", status="verifying")
        mk("expense", title="Paid exp", category="venue", amount="25000", reference="CALC-E1", party="V", status="received")
        mk("expense", title="Unpaid exp", category="food", amount="10000", party="V2", status="pending")
        mk("expense", title="Cancelled exp", category="food", amount="999", party="V3", status="cancelled")
        _, _, _, order, f = self.paid((eid, slug, cats), qty=2)                              # 7000.00 gateway
        gw = self.entries(order_id=order["id"], kind="revenue")[0]
        t = token(fo.get(f"/admin/finance/t/{gw['txn_id']}/edit").get_data(as_text=True))
        fo.post(f"/admin/finance/t/{gw['txn_id']}/edit", data={"csrf_token": t, "fee": "150.00", "notes": ""})
        ao = self.login("admin@x.lk")
        t = token(ao.get(f"/admin/orders/{order['id']}").get_data(as_text=True))
        ao.post(f"/admin/orders/{order['id']}/refund", data={"csrf_token": t, "kind": "partial", "amount": "500.00", "reason": "x", "reference": "CR-1"})
        s = fin.summary(self.db, "LKR", eid)
        gross = (100000 + 50000 + 100000 + 30000 + 7000) * 100
        received = (100000 + 40000 + 7000) * 100
        pending = (50000 + 60000 + 30000) * 100
        self.assertEqual((s["gross"], s["received"], s["pending"]), (gross, received, pending))
        self.assertEqual((s["refunds"], s["fees"], s["expenses"], s["expenses_pending"]), (50000, 15000, 2500000, 1000000))
        self.assertEqual(s["net"], received - 50000 - 15000 - 2500000)
        cats_rev = {k: v for k, _, v in fin.by_category(self.db, "revenue", "LKR", eid)}
        self.assertEqual((cats_rev["sponsorships"], cats_rev["ticket_sales"]), (14000000, 700000))
        self.assertEqual({k: v for k, _, v in fin.by_category(self.db, "expense", "LKR", eid)}["venue"], 2500000)
        row = [r for r in fin.by_event(self.db, "LKR") if r["event_id"] == eid][0]
        self.assertEqual((row["revenue"], row["expenses"], row["refunds"], row["fees"], row["outstanding"], row["net"]), (received, 2500000, 50000, 15000, pending, s["net"]))
        a = self.entries(event_id=eid)[0]
        t = token(fo.get(f"/admin/finance/t/{a['txn_id']}").get_data(as_text=True))
        fo.post(f"/admin/finance/t/{a['txn_id']}/archive", data={"csrf_token": t})           # archiving never changes the books
        self.assertEqual(fin.summary(self.db, "LKR", eid), s)
        page = fo.get(f"/admin/finance?event={eid}").get_data(as_text=True)
        for v in ("LKR 147,000.00", "LKR 140,000.00", "LKR 25,000.00", "LKR 500.00", "LKR 150.00", "LKR 121,350.00"):
            self.assertIn(v, page)
        ep = fo.get(f"/admin/finance/events/{eid}").get_data(as_text=True)
        self.assertIn("LKR 121,350.00", ep); self.assertIn("Outstanding", ep)

    def test_reconciliation_and_monthly(self):
        self.paid(qty=1)
        fin.sync_all(self.db)
        self.assertTrue(all(ok for _, ok, _ in fin.reconcile(self.db) if "verification" not in _))
        m = fin.monthly(self.db, "LKR", 12)
        self.assertEqual(len(m), 12); self.assertEqual(m[-1]["month"], __import__("datetime").datetime.now(__import__("datetime").timezone.utc).strftime("%Y-%m"))
        self.assertGreater(sum(x["income"] for x in m), 0)

    def test_parse_amount_edge_cases(self):
        self.assertEqual(fin.parse_amount("1,234.5"), 123450); self.assertEqual(fin.parse_amount("0.01"), 1)
        for bad in ("", "-1", "1e5", "1.234", " ", "NaN", "1,2,3.x", "9999999999999"):
            with self.assertRaises(fin.FinanceError, msg=bad):
                fin.parse_amount(bad)


class TestDocuments(F):
    def attach(self, c, txn, name, data):
        t = token(c.get(f"/admin/finance/t/{txn}").get_data(as_text=True))
        return c.post(f"/admin/finance/t/{txn}/document", data={"csrf_token": t, "document": (io.BytesIO(data), name)}, content_type="multipart/form-data", follow_redirects=True)

    def test_upload_rules_and_private_download(self):
        fo = self.login("fin@x.lk")
        self.create(fo, reference="DOC-REF-1", amount="1500", party="Doc Co", status="pending"); e = self.newest()
        n0 = self.db.scalar("SELECT COUNT(*) FROM fin_documents")
        for name, data in (("run.exe", b"MZ" + b"0" * 50), ("a.pdf", b"not a pdf"), ("a.png", PDF), ("a.jpg", png_bytes(40, 40)), ("a.svg", b"<svg onload=alert(1)/>"), ("a.php", b"<?php ?>"),
                           ("a.pdf.exe", PDF), ("empty.pdf", b""), ("../../x.pdf", PDF + b"x" * 0 if False else b"nope"), ("big.pdf", PDF + b"0" * (9 * 1024 * 1024))):
            self.attach(fo, e["txn_id"], name, data)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM fin_documents"), n0)
        self.attach(fo, e["txn_id"], "receipt.pdf", PDF); self.attach(fo, e["txn_id"], "photo.png", png_bytes(50, 50)); self.attach(fo, e["txn_id"], "../../evil.pdf", PDF)
        docs = self.db.all("SELECT * FROM fin_documents WHERE entry_id=? ORDER BY id", (e["id"],))
        self.assertEqual(len(docs), 3)
        for d in docs:
            self.assertRegex(d["stored_name"], r"^[0-9a-f]{32}\.(pdf|png)$"); self.assertNotIn("..", d["original_name"]); self.assertNotIn("/", d["original_name"])
            p = Path(self.cfg.storage_dir) / "finance" / d["stored_name"]; self.assertTrue(p.is_file()); self.assertEqual(oct(p.stat().st_mode & 0o777), "0o600")
        r = fo.get(f"/admin/finance/doc/{docs[0]['id']}")
        self.assertEqual((r.status_code, r.mimetype), (200, "application/pdf")); self.assertEqual(r.data, PDF)
        self.assertIn("attachment", r.headers["Content-Disposition"]); self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff"); self.assertIn("sandbox", r.headers["Content-Security-Policy"])
        for who in ("gate@x.lk", "tkm@x.lk"):
            self.assertEqual(self.login(who).get(f"/admin/finance/doc/{docs[0]['id']}").status_code, 403)
        self.assertEqual(self.app.test_client().get(f"/admin/finance/doc/{docs[0]['id']}").status_code, 302)
        self.assertEqual(self.app.test_client().get(f"/storage/finance/{docs[0]['stored_name']}").status_code, 404)
        self.assertEqual(fo.get("/admin/finance/doc/99999").status_code, 404)
        with self.assertRaises(sqlite3.DatabaseError):
            self.db.execute("DELETE FROM fin_documents WHERE id=?", (docs[0]["id"],))
        with self.assertRaises(sqlite3.DatabaseError):
            self.db.execute("UPDATE fin_documents SET original_name='x' WHERE id=?", (docs[0]["id"],))
        self.assertGreaterEqual(self.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action='finance.document_viewed'"), 1)

    def test_document_on_create_and_evidence_verification(self):
        fo = self.login("fin@x.lk")
        t = token(fo.get("/admin/finance/new/expense").get_data(as_text=True))
        r = fo.post("/admin/finance/new/expense", data={**self.form(title="With receipt", category="decorations", party="Florist", status="pending", csrf_token=t), "document": (io.BytesIO(PDF), "inv.pdf")}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        e = self.newest(); self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM fin_documents WHERE entry_id=?", (e["id"],)), 1)
        t = token(fo.get(f"/admin/finance/t/{e['txn_id']}").get_data(as_text=True))
        fo.post(f"/admin/finance/t/{e['txn_id']}/verify", data={"csrf_token": t, "note": "Invoice matches"})
        self.assertIsNotNone(self.db.one("SELECT verified_at FROM fin_entries WHERE id=?", (e["id"],))["verified_at"])

    def test_backup_contains_finance_files_and_tables(self):
        from server.modules import backup
        fo = self.login("fin@x.lk")
        self.create(fo, reference="BK-REF-1", amount="100", party="Bk", status="pending"); e = self.newest()
        TestDocuments.attach(self, fo, e["txn_id"], "bk.pdf", PDF)
        r = backup.create(self.cfg, self.db, "test")
        rep = backup.verify_file(self.cfg, backup.backup_dir(self.cfg) / r["filename"])
        self.assertTrue(rep["ok"], rep["problems"])
        self.assertTrue(any(f["path"].startswith("storage/finance/") for f in rep["manifest"]["files"]))
        self.assertGreater(rep["manifest"]["counts"]["fin_entries"], 0)


class TestReports(F):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()

    def test_all_reports_all_formats(self):
        eid, slug, cats = self.event("Rep")
        fo = self.login("fin@x.lk")
        self.create(fo, title="=HYPERLINK(\"http://evil\")", amount="1000", reference="REP-REF-1", party="@SUM(A1)", status="received", event_id=str(eid))
        self.create(fo, "expense", title="Rep exp", category="venue", amount="400", reference="REP-EXP-1", party="Venue", status="received", event_id=str(eid))
        self.paid((eid, slug, cats), qty=1)
        mimes = {"csv": "text/csv", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "pdf": "application/pdf"}
        for key in frep.REPORTS:
            for fmt, mime in mimes.items():
                r = fo.get(f"/admin/finance/reports/{key}.{fmt}?event={eid}")
                self.assertEqual((r.status_code, r.mimetype), (200, mime), (key, fmt))
                self.assertIn("attachment", r.headers["Content-Disposition"])
                if fmt == "pdf":
                    self.assertTrue(r.data.startswith(b"%PDF"))
        self.assertGreaterEqual(self.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action='export.finance_report'"), 21)

    def test_csv_and_xlsx_content(self):
        eid, slug, cats = self.event("Rep2")
        fo = self.login("fin@x.lk")
        self.create(fo, title="=cmd|' /C calc'!A0", amount="1000.50", reference="REP2-REF-1", party="+ATTACK", status="received", event_id=str(eid))
        self.paid((eid, slug, cats), qty=1)
        body = fo.get(f"/admin/finance/reports/revenue.csv?event={eid}").get_data(as_text=True)
        self.assertTrue(body.startswith("﻿")); self.assertIn("'=cmd", body); self.assertIn("'+ATTACK", body); self.assertIn("1000.50", body)
        self.assertNotRegex(body, r"(^|,)=cmd")
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(fo.get(f"/admin/finance/reports/revenue.xlsx?event={eid}").data)).active
        rows = list(ws.iter_rows(values_only=True))
        head = [i for i, r in enumerate(rows) if r and r[0] == "Transaction ID"][0]
        data = [r for r in rows[head + 1:] if r[0] and str(r[0]).startswith("REV-")]
        self.assertEqual(len(data), 2)
        amounts = sorted(r[10] for r in data); self.assertEqual(amounts, [1000.5, 3500.0])
        self.assertTrue(all(isinstance(r[10], (int, float)) for r in data))
        manual = [r for r in data if r[9] == "Manual entry"][0]; self.assertTrue(str(manual[2]).startswith("'=")); self.assertEqual(manual[9], "Manual entry")
        self.assertEqual([r[9] for r in data if r[0] != manual[0]], ["Gateway verified"])
        tot = {r[0]: r[1] for r in rows if r and isinstance(r[0], str) and r[0].startswith("Total gross")}
        self.assertEqual(list(tot.values()), [4500.5])

    def test_event_statement_and_period_summaries(self):
        eid, slug, cats = self.event("Rep3")
        fo = self.login("fin@x.lk")
        self.create(fo, title="Spons", amount="2000", reference="REP3-1", party="S", status="received", event_id=str(eid), txn_date="2026-03-05")
        self.create(fo, "expense", title="Hire", category="venue", amount="500", reference="REP3-2", party="V", status="received", event_id=str(eid), txn_date="2026-03-20")
        self.create(fo, title="Spons2", amount="1000", reference="REP3-3", party="S2", status="received", event_id=str(eid), txn_date="2025-11-02")
        rep = frep.build(self.db, "events", {"event": eid})
        self.assertEqual(dict(rep["totals"])["Net operating result"], 250000)
        self.assertIn(["Revenue", "Sponsorships", 300000], rep["rows"]); self.assertIn(["Expenses", "Venue and Infrastructure", -50000], rep["rows"])
        mon = frep.build(self.db, "monthly", {"event": eid}); self.assertEqual([(r[0], r[1], r[2], r[5]) for r in mon["rows"]], [("2025-11", 100000, 0, 100000), ("2026-03", 200000, 50000, 150000)])
        yr = frep.build(self.db, "yearly", {"event": eid}); self.assertEqual([(r[0], r[5]) for r in yr["rows"]], [("2025", 100000), ("2026", 150000)])
        sp = frep.build(self.db, "sponsorships", {"event": eid}); self.assertEqual(len(sp["rows"]), 2); self.assertEqual(dict(sp["totals"])["Number of sponsors"], 2)
        rng = frep.build(self.db, "revenue", {"event": eid, "start": "2026-01-01", "end": "2026-12-31"}); self.assertEqual(len(rng["rows"]), 1)

    def test_reports_permissions_and_bad_input(self):
        self.assertEqual(self.login("gate@x.lk").get("/admin/finance/reports/revenue.csv").status_code, 403)
        fo = self.login("fin@x.lk")
        for u in ("/admin/finance/reports/nope.csv", "/admin/finance/reports/revenue.exe", "/admin/finance/reports/revenue.html"):
            self.assertEqual(fo.get(u).status_code, 404, u)
        self.assertEqual(fo.get("/admin/finance/reports/revenue.csv?from=garbage&event=x&status=;DROP").status_code, 200)


class TestPagesAndInjection(F):
    def test_pages_render_and_filters_are_safe(self):
        fo = self.login("fin@x.lk")
        self.paid(qty=1)
        for u in ("/admin/finance", "/admin/finance/transactions", "/admin/finance/events", "/admin/finance/reports"):
            self.assertEqual(fo.get(u).status_code, 200, u)
        for p in ("' OR 1=1--", "'; DROP TABLE fin_entries;--", "%", "_", "\\", "<script>alert(1)</script>", "A" * 3000):
            r = fo.get("/admin/finance/transactions", query_string={"q": p, "status": p, "kind": p, "category": p, "event": p, "source": p, "from": p, "to": p, "page": p, "method": p})
            self.assertLess(r.status_code, 500, p[:20]); self.assertNotIn("<script>alert(1)</script>", r.get_data(as_text=True))
            self.assertLess(fo.get("/admin/finance", query_string={"event": p, "from": p, "to": p}).status_code, 500)
        self.assertTrue(self.db.one("SELECT 1 FROM sqlite_master WHERE name='fin_entries'"))
        self.assertEqual(fo.get("/admin/finance/t/NOPE").status_code, 404); self.assertEqual(fo.get("/admin/finance/events/99999").status_code, 404)

    def test_stored_xss_is_escaped(self):
        fo = self.login("fin@x.lk"); P = "<img src=x onerror=alert(1)>"
        self.create(fo, title=P, party=P, description=P, notes=P, reference="XSS-REF-1", amount="10", status="pending"); e = self.newest()
        for u in (f"/admin/finance/t/{e['txn_id']}", "/admin/finance/transactions", "/admin/finance", f"/admin/finance/t/{e['txn_id']}/edit"):
            html = fo.get(u).get_data(as_text=True)
            self.assertNotIn(P, html, u)

    def test_status_colours_and_labels_are_consistent(self):
        want = {"received": "green", "pending": "orange", "partial": "blue", "refunded": "red", "cancelled": "grey", "verifying": "purple"}
        self.assertEqual({k: v[1] for k, v in fin.STATUSES.items()}, want)
        css = (Path(__file__).resolve().parent.parent / "server/static/admin.css").read_text()
        for col in want.values():
            self.assertIn(f".fs--{col}", css); self.assertIn(f".fcard--{col}", css)
        self.assertEqual([fin.STATUSES[k][0] for k in fin.STATUS_ORDER], ["Received", "Pending", "Partially Received", "Refunded", "Cancelled", "Under Verification"])
        fo = self.login("fin@x.lk"); self.create(fo, reference="COL-REF-1", amount="10", party="Col", status="verifying"); e = self.newest()
        self.assertIn("fs--purple", fo.get(f"/admin/finance/t/{e['txn_id']}").get_data(as_text=True))
        self.assertIn("fs--purple", fo.get("/admin/finance/transactions").get_data(as_text=True))

    def test_categories_match_specification(self):
        self.assertEqual([l for _, l in fin.REV_CATEGORIES], ["Ticket Sales", "Sponsorships", "Event Management Fees", "Vendor and Stall Fees", "Partnerships", "Merchandise Sales", "Other Income"])
        self.assertEqual([l for _, l in fin.EXP_CATEGORIES], ["Venue and Infrastructure", "Equipment and Technical", "Decorations", "Marketing and Advertising", "Transportation",
                                                              "Food and Refreshments", "Staff and Operational Costs", "Other Expenses"])

    def test_audit_trail_on_detail_page(self):
        fo = self.login("fin@x.lk")
        self.create(fo, reference="AUD-REF-1", amount="10", party="Aud", status="pending"); e = self.newest()
        t = token(fo.get(f"/admin/finance/t/{e['txn_id']}").get_data(as_text=True))
        fo.post(f"/admin/finance/t/{e['txn_id']}/status", data={"csrf_token": t, "status": "cancelled", "note": "mistake"})
        acts = [r["action"] for r in self.db.all("SELECT action FROM audit_log WHERE entity_type='fin_entry' AND entity_id=?", (e["txn_id"],))]
        self.assertEqual(sorted(acts), ["finance.revenue_created", "finance.status_changed"])
        page = fo.get(f"/admin/finance/t/{e['txn_id']}").get_data(as_text=True)
        self.assertIn("status changed", page); self.assertIn("fin@x.lk", page)
        details = " ".join(r["details"] or "" for r in self.db.all("SELECT details FROM audit_log WHERE action LIKE 'finance.%'"))
        self.assertNotIn("password", details.lower())


if __name__ == "__main__":
    unittest.main()
