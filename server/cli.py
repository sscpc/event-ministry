"""Command line tools:  flask --app server <command>"""
import getpass
import os

import click
from flask import g

from .db import DB, utcnow
from .modules import emailer, orders as orders_mod
from .modules.ticket_config import save_category, save_event
from .security import ROLE_LABELS, hash_password, password_problem, valid_email


def register(app):
    @app.cli.command("create-admin")
    @click.option("--email", prompt=True)
    @click.option("--name", prompt=True)
    @click.option("--role", type=click.Choice(list(ROLE_LABELS)), default="superadmin", show_default=True)
    def create_admin(email, name, role):
        """Create an administrator (there is no default account)."""
        email = email.strip().lower()
        if not valid_email(email):
            raise click.ClickException("Invalid email.")
        pw = os.environ.get("EM_ADMIN_PASSWORD")      # for hosts with no interactive shell: set it, run the command once, then delete the variable
        if not pw:
            pw = getpass.getpass("Password (min 12 chars, mixed case + number): ")
            if pw != getpass.getpass("Repeat password: "):
                raise click.ClickException("Passwords do not match.")
        problem = password_problem(pw, email)
        if problem:
            raise click.ClickException(problem)
        db = DB(app.extensions["em_cfg"].db_path)
        if db.one("SELECT 1 FROM users WHERE email=?", (email,)):
            raise click.ClickException("That user already exists.")
        db.execute("INSERT INTO users (email,name,password_hash,role,created_at) VALUES (?,?,?,?,?)", (email, name, hash_password(pw), role, utcnow()))
        click.echo(f"Created {role} {email}")

    @app.cli.command("seed-demo")
    def seed_demo():
        """Create one clearly-labelled SAMPLE event so the purchase flow can be tried. Do not run in production."""
        cfg = app.extensions["em_cfg"]
        db = DB(cfg.db_path)
        if db.one("SELECT 1 FROM events WHERE slug='sample-beyond-the-ordinary'"):
            click.echo("Sample event already exists."); return
        form = {"name": "Sample: Beyond The Ordinary", "slug": "sample-beyond-the-ordinary", "event_date": "2027-03-27", "event_time": "18:30",
                "venue": "Venue to be announced", "currency": cfg.default_currency, "max_tickets_per_order": "6", "published": "1", "ticketing_enabled": "1",
                "description": "SAMPLE EVENT for testing the ticket flow. Not a real event.", "info": "Sample ticket. Gates open 17:30. Photo ID may be requested.",
                "brand_primary": "#047A4A", "brand_accent": "#12A66A", "brand_bg": "#080A09"}
        from .modules.ticket_config import validate_event, validate_category
        d, errs = validate_event(db, form)
        if errs:
            raise click.ClickException("; ".join(errs))
        eid = save_event(db, d)
        ev = db.one("SELECT * FROM events WHERE id=?", (eid,))
        for name, price, qty in (("General Admission", "3500", "200"), ("VIP", "8500", "50")):
            cd, errs = validate_category(db, ev, {"name": name, "price": price, "quantity_total": qty, "max_per_order": "6", "status": "active", "require_attendee": "1"})
            if errs:
                raise click.ClickException("; ".join(errs))
            save_category(db, eid, cd)
        click.echo("Sample event created: /tickets/sample-beyond-the-ordinary")

    @app.cli.command("send-emails")
    def send_emails():
        """Deliver queued emails (run from cron every few minutes if you rely on retries)."""
        cfg = app.extensions["em_cfg"]
        db = DB(cfg.db_path)
        sent, failed, skipped = emailer.deliver_pending(db, cfg, 200)
        click.echo(f"sent={sent} failed={failed} waiting_for_smtp={skipped}")

    @app.cli.command("release-stale-orders")
    def release_stale():
        """Mark unpaid orders past their reservation window as expired (also done automatically on checkout)."""
        db = DB(app.extensions["em_cfg"].db_path)
        orders_mod.expire_stale(db)
        click.echo("done")

    # ---- Stage 11: backups, retention, security check --------------------------------------------------
    @app.cli.command("backup")
    @click.option("--prune/--no-prune", default=True, help="Apply the retention schedule afterwards.")
    def backup_cmd(prune):
        """Make a verified backup (database + media). Run daily from cron / a systemd timer."""
        from .modules import backup
        cfg = app.extensions["em_cfg"]; db = DB(cfg.db_path)
        try:
            r = backup.create(cfg, db, "cli")
        except backup.BackupError as e:
            raise click.ClickException(str(e))
        click.echo(f"OK {r['filename']} ({r['size']} bytes, {'encrypted' if r['encrypted'] else 'NOT encrypted'}) orders={r['counts']['orders']} tickets={r['counts']['tickets']}")
        if not r["encrypted"]:
            click.echo("WARNING: set EM_BACKUP_PASSPHRASE to encrypt backups; the signing key is only included in encrypted backups.")
        if prune:
            click.echo("pruned: " + (", ".join(backup.prune(cfg, db)) or "nothing"))

    @app.cli.command("backup-verify")
    @click.argument("file", type=click.Path(exists=True, dir_okay=False))
    def backup_verify(file):
        """Restore a backup into a temporary folder and check it end to end (does not touch live data)."""
        from .modules import backup
        r = backup.verify_file(app.extensions["em_cfg"], file)
        click.echo("VERIFIED OK" if r["ok"] else "FAILED: " + "; ".join(r["problems"]))
        if r["manifest"]:
            click.echo(f"created {r['manifest']['created_at']} schema v{r['manifest']['schema_version']} counts {r['manifest']['counts']}")
        raise SystemExit(0 if r["ok"] else 1)

    @app.cli.command("restore-backup")
    @click.argument("file", type=click.Path(exists=True, dir_okay=False))
    @click.option("--to", "dest", required=True, type=click.Path(), help="EMPTY folder to unpack into. Live data is never overwritten.")
    def restore_cmd(file, dest):
        """Unpack a backup so you can inspect it and then swap it in (steps in docs/BACKUP_AND_RECOVERY.md)."""
        from .modules import backup
        try:
            m = backup.extract(app.extensions["em_cfg"], file, dest)
        except backup.BackupError as e:
            raise click.ClickException(str(e))
        click.echo(f"Unpacked to {dest}: database from {m['created_at']} (schema v{m['schema_version']}), {len(m['files'])} media files, signing key {'included' if m['includes_secret_key'] else 'NOT included - keep your EM_SECRET_KEY'}.")

    @app.cli.command("finance-sync")
    def finance_sync_cmd():
        """Bring the finance ledger up to date with payments and refunds (safe to run repeatedly; also runs whenever a finance page opens)."""
        from .db import DB
        from .modules import finance
        db = DB(app.extensions["em_cfg"].db_path)
        try:
            n = finance.sync_all(db)
            bad = [c for c in finance.reconcile(db) if not c[1]]
            click.echo(f"synchronised {n} record(s)" + ("; checks needing attention: " + "; ".join(c[0] for c in bad) if bad else "; all reconciliation checks pass"))
        finally:
            db.close()

    @app.cli.command("apply-retention")
    @click.option("--dry-run", is_flag=True, help="Only show what would be anonymised or cleared.")
    def retention_cmd(dry_run):
        """Anonymise personal data past its retention period and clear old email bodies / scan strings. Run daily."""
        from .modules import privacy
        cfg = app.extensions["em_cfg"]; db = DB(cfg.db_path)
        click.echo(("DRY RUN " if dry_run else "") + str(privacy.apply_retention(db, cfg, dry_run)))

    @app.cli.command("security-check")
    def security_check():
        """Print the deployment security checklist (HTTPS, keys, 2FA, backups ...). Exit code 1 if anything is 'bad'."""
        from .modules import posture
        cfg = app.extensions["em_cfg"]; db = DB(cfg.db_path); bad = 0
        for label, st, advice in posture.checks(cfg, db):
            click.echo(f"[{st.upper():4}] {label}" + ("" if st == "ok" else f"\n       -> {advice}")); bad += st == "bad"
        raise SystemExit(1 if bad else 0)
