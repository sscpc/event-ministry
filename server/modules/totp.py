"""Optional two-factor authentication (RFC 6238 TOTP, SHA-1, 6 digits, 30 s) with the secret encrypted at rest.

Works with Google Authenticator, Microsoft Authenticator, Authy, 1Password, etc. Stdlib only, except that the secret is
encrypted with Fernet (cryptography) using a key derived from the server's secret key, so a stolen database alone does
not reveal the second factor."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _code(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    h = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    o = h[-1] & 15
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7fffffff) % 1000000:06d}"


def verify(secret: str, code: str, last_step: int = 0, now: float = None):
    """Returns the matched time-step (store it to refuse replays) or None. Allows one step of clock drift either way."""
    code = (code or "").strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return None
    step = int((now if now is not None else time.time()) // 30)
    for s in (step - 1, step, step + 1):
        if s > last_step and hmac.compare_digest(_code(secret, s), code):
            return s
    return None


def uri(secret: str, email: str, issuer="Event Ministry") -> str:
    return f"otpauth://totp/{quote(issuer)}:{quote(email)}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"


def _fernet(server_key: str):
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"em-totp-v1|" + server_key.encode()).digest()))


def seal(server_key: str, secret: str) -> str:
    return _fernet(server_key).encrypt(secret.encode()).decode()


def unseal(server_key: str, blob: str) -> str:
    return _fernet(server_key).decrypt(blob.encode()).decode()
