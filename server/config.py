"""Configuration. Everything comes from environment variables (or a .env file next to the project).

No secret is ever hard-coded. Payment credentials stay empty until supplied by the client, and the
payment layer refuses to take payments while they are missing.
"""
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _persisted_secret(instance_dir: Path) -> str:
    """Session + QR signing key. Taken from EM_SECRET_KEY, otherwise generated once and kept on disk,
    so QR codes already printed stay valid across restarts."""
    env = os.environ.get("EM_SECRET_KEY", "").strip()
    if env:
        return env
    p = instance_dir / "secret.key"
    if p.exists():
        return p.read_text().strip()
    instance_dir.mkdir(parents=True, exist_ok=True)
    key = secrets.token_hex(32)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key)
    return key


class Config:
    def __init__(self):
        _load_dotenv(ROOT / ".env")
        e = os.environ.get
        self.root = ROOT
        self.instance_dir = Path(e("EM_INSTANCE_DIR", ROOT / "instance"))
        self.storage_dir = Path(e("EM_STORAGE_DIR", ROOT / "storage"))
        self.db_path = e("EM_DB_PATH", str(self.instance_dir / "ticketing.db"))
        self.base_url = e("EM_BASE_URL", "http://localhost:5000").rstrip("/")
        self.secret_key = _persisted_secret(self.instance_dir)
        self.timezone = e("EM_TZ", "Asia/Colombo")
        self.reservation_minutes = int(e("EM_RESERVATION_MINUTES", "15"))
        self.trust_proxy = e("EM_TRUST_PROXY", "0") == "1"
        self.cookie_secure = self.base_url.startswith("https://")
        self.default_currency = e("EM_DEFAULT_CURRENCY", "LKR").upper()
        # Search-engine ownership tokens (Stage 09). Empty = tag not emitted. See README "Search Console / Bing".
        self.google_verification = e("EM_GOOGLE_SITE_VERIFICATION", "").strip()
        self.bing_verification = e("EM_BING_SITE_VERIFICATION", "").strip()

        # Payments. One active gateway at a time; add more by dropping a module in server/payments/.
        self.gateway_name = e("EM_PAYMENT_GATEWAY", "").strip().lower()
        self.payhere_merchant_id = e("EM_PAYHERE_MERCHANT_ID", "")
        self.payhere_merchant_secret = e("EM_PAYHERE_MERCHANT_SECRET", "")
        self.payhere_sandbox = e("EM_PAYHERE_SANDBOX", "1") == "1"
        self.payhere_app_id = e("EM_PAYHERE_APP_ID", "")        # optional: server-side retrieval API
        self.payhere_app_secret = e("EM_PAYHERE_APP_SECRET", "")
        self.stripe_secret_key = e("EM_STRIPE_SECRET_KEY", "")
        self.stripe_webhook_secret = e("EM_STRIPE_WEBHOOK_SECRET", "")

        # Publishing the website to a separate static host (GitHub repo that Vercel/Netlify deploys). Token stays in the environment only.
        self.publish_repo = e("EM_PUBLISH_GITHUB_REPO", "").strip()           # owner/name
        self.publish_branch = e("EM_PUBLISH_GITHUB_BRANCH", "main").strip() or "main"
        self.publish_path = e("EM_PUBLISH_PATH", "").strip().strip("/")      # folder inside the repo ("" = repository root)
        self.publish_token = e("EM_PUBLISH_GITHUB_TOKEN", "")
        self.static_app_url = e("EM_STATIC_APP_URL", "").strip().rstrip("/")  # where the ticketing app lives, if different from the static site

        # Email (SMTP). Without it, emails stay queued in email_outbox and are NOT reported as sent.
        self.smtp_host = e("EM_SMTP_HOST", "")
        self.smtp_port = int(e("EM_SMTP_PORT", "587"))
        self.smtp_user = e("EM_SMTP_USER", "")
        self.smtp_password = e("EM_SMTP_PASSWORD", "")
        self.smtp_security = e("EM_SMTP_SECURITY", "starttls")  # starttls | ssl | none
        self.mail_from = e("EM_MAIL_FROM", "Event Ministry <tickets@example.invalid>")

        # Security (Stage 11)
        self.public_csp = e("EM_PUBLIC_CSP", "enforce").lower()                         # enforce | report | off (marketing-page CSP)
        self.admin_idle_minutes = max(5, int(e("EM_ADMIN_IDLE_MINUTES", "30")))        # staff are signed out after this much inactivity
        self.require_2fa = e("EM_REQUIRE_2FA", "0") == "1"                              # force Super administrators / Administrators to use 2FA
        self.allowed_hosts = [h.strip().lower() for h in e("EM_ALLOWED_HOSTS", "").split(",") if h.strip()]   # Host-header allow-list (recommended in production)
        self.backup_dir = Path(e("EM_BACKUP_DIR", str(self.instance_dir / "backups")))
        self.backup_passphrase = e("EM_BACKUP_PASSPHRASE", "")                          # when set, backups are encrypted (AES via Fernet/scrypt)
        self.backup_keep_daily = int(e("EM_BACKUP_KEEP_DAILY", "14"))
        self.backup_keep_weekly = int(e("EM_BACKUP_KEEP_WEEKLY", "8"))
        self.backup_keep_monthly = int(e("EM_BACKUP_KEEP_MONTHLY", "12"))
        # Data retention (days). Financial records of PAID orders are kept for `retain_paid_days` (confirm the period with your accountant).
        self.retain_unpaid_days = int(e("EM_RETAIN_UNPAID_DAYS", "30"))
        self.retain_paid_days = int(e("EM_RETAIN_PAID_DAYS", "2555"))                   # about 7 years
        self.retain_email_days = int(e("EM_RETAIN_EMAIL_DAYS", "60"))
        self.retain_scan_days = int(e("EM_RETAIN_SCAN_DAYS", "365"))

        self.max_poster_bytes = 5 * 1024 * 1024
