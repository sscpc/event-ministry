"""Security posture: a plain checklist of the settings that decide how safe a live deployment is. Read-only."""
import os
import stat
from pathlib import Path

from . import backup


def _mode(path):
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except OSError:
        return None


def checks(cfg, db):
    """Returns a list of (label, status, advice) where status is ok | warn | bad."""
    out = []

    def add(label, ok, advice, level="warn"):
        out.append((label, "ok" if ok else level, advice))

    add("Site is served over HTTPS", cfg.cookie_secure, "Set EM_BASE_URL to your https:// address. Without HTTPS, passwords and ticket links travel in clear text.", "bad")
    key_env = bool(os.environ.get("EM_SECRET_KEY", "").strip())
    kf = Path(cfg.instance_dir) / "secret.key"
    add("Signing key is protected", key_env or (kf.exists() and (_mode(kf) or 0) & 0o077 == 0), "secret.key must be readable only by the app user (chmod 600), or set EM_SECRET_KEY in the server environment.", "bad")
    dbm = _mode(cfg.db_path)
    add("Database file is private", dbm is not None and dbm & 0o007 == 0, "Run: chmod 600 on the database file and 700 on the instance folder.")
    add("Admin two-step sign-in is enforced", cfg.require_2fa, "Set EM_REQUIRE_2FA=1 so every Super administrator and Administrator must use an authenticator app.")
    n_admin = db.scalar("SELECT COUNT(*) FROM users WHERE active=1 AND role IN ('superadmin','admin')")
    n_2fa = db.scalar("SELECT COUNT(*) FROM users WHERE active=1 AND role IN ('superadmin','admin') AND totp_enabled=1")
    add(f"Administrators using 2FA ({n_2fa} of {n_admin})", n_admin == n_2fa and n_admin > 0, "Ask each administrator to turn it on under My account.")
    add("Host header is restricted", bool(cfg.allowed_hosts), "Set EM_ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com so forged Host headers are refused.")
    add("Payment provider is live-ready", bool(cfg.gateway_name) and not (cfg.gateway_name == "payhere" and cfg.payhere_sandbox and cfg.cookie_secure),
        "Payments are not configured, or PayHere is still in SANDBOX mode on an https site. Set EM_PAYHERE_SANDBOX=0 only when your live merchant account is approved.")
    add("Email (SMTP) is configured", bool(cfg.smtp_host), "Without SMTP no ticket, receipt or password-reset email can be delivered.")
    last = backup.last_ok(db)
    from datetime import datetime, timezone
    age_h = None
    if last:
        age_h = (datetime.now(timezone.utc) - datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds() / 3600
    add("A verified backup exists from the last 36 hours", age_h is not None and age_h <= 36, "Schedule `flask --app server backup` daily (see docs/BACKUP_AND_RECOVERY.md).", "bad")
    add("Backups are encrypted", bool(cfg.backup_passphrase), "Set EM_BACKUP_PASSPHRASE so backups cannot be read if the file is copied or stolen. Store the passphrase separately.")
    add("Proxy headers are trusted only when behind a proxy", True if not cfg.trust_proxy else bool(cfg.allowed_hosts), "If EM_TRUST_PROXY=1, also set EM_ALLOWED_HOSTS; otherwise client IPs and rate limits can be spoofed.")
    add("Inactive sessions expire", cfg.admin_idle_minutes <= 60, f"Admin sessions end after {cfg.admin_idle_minutes} minutes of inactivity; 30-60 is recommended.")
    return out
