"""MODULE: backups and recovery.

A backup is ONE file: a consistent snapshot of the database (SQLite online-backup API, safe while the site is running) plus the
uploaded media/posters, a manifest with checksums, and - only when the backup is encrypted - the signing key that makes already
printed QR codes valid. Encrypted with a passphrase (scrypt -> Fernet/AES) when EM_BACKUP_PASSPHRASE is set.
Restore never overwrites the live system: it unpacks to a directory you choose, so a mistake cannot destroy data."""
import base64
import hashlib
import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from ..db import utcnow

MAGIC = b"EMBK1"
PREFIX = "em-backup-"


class BackupError(Exception):
    pass


def _key(passphrase: str, salt: bytes):
    return base64.urlsafe_b64encode(hashlib.scrypt(passphrase.encode(), salt=salt, n=2 ** 15, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024))


def _encrypt(data: bytes, passphrase: str) -> bytes:
    from cryptography.fernet import Fernet
    salt = os.urandom(16)
    return MAGIC + salt + Fernet(_key(passphrase, salt)).encrypt(data)


def _decrypt(blob: bytes, passphrase: str) -> bytes:
    from cryptography.fernet import Fernet, InvalidToken
    if not blob.startswith(MAGIC):
        raise BackupError("This file is not an encrypted Event Ministry backup.")
    if not passphrase:
        raise BackupError("This backup is encrypted - the passphrase is required.")
    try:
        return Fernet(_key(passphrase, blob[5:21])).decrypt(blob[21:])
    except InvalidToken:
        raise BackupError("Wrong passphrase, or the backup file is damaged.")


def backup_dir(cfg) -> Path:
    d = Path(cfg.backup_dir)
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _snapshot_db(db_path: str, dest: Path):
    src = sqlite3.connect(db_path, timeout=30)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)                                   # consistent even while the site is taking orders
    finally:
        dst.close(); src.close()


def _tar_add(tar, name, data: bytes):
    ti = tarfile.TarInfo(name); ti.size = len(data); ti.mtime = int(datetime.now(timezone.utc).timestamp()); ti.mode = 0o600
    tar.addfile(ti, io.BytesIO(data))


def create(cfg, db, created_by="system"):
    """Make a backup file, verify it can be read back, record it. Returns the row dict."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    encrypted = bool(cfg.backup_passphrase)
    name = f"{PREFIX}{stamp}.tar.gz" + (".enc" if encrypted else "")
    out_dir = backup_dir(cfg)
    with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
        snap = Path(tmp) / "ticketing.db"
        _snapshot_db(cfg.db_path, snap)
        chk = sqlite3.connect(snap)
        try:
            if chk.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupError("The database failed its integrity check - backup aborted. Do not overwrite older backups.")
            counts = {t: chk.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("orders", "tickets", "payments", "events", "users", "fin_entries", "fin_documents")}
            schema = chk.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
        finally:
            chk.close()
        db_bytes = snap.read_bytes()
        files = []
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            _tar_add(tar, "ticketing.db", db_bytes)
            for sub in ("media", "posters", "finance"):
                root = Path(cfg.storage_dir) / sub
                if root.is_dir():
                    for p in sorted(root.rglob("*")):
                        if p.is_file() and not p.is_symlink():
                            rel = f"storage/{sub}/{p.relative_to(root).as_posix()}"
                            data = p.read_bytes(); files.append({"path": rel, "sha256": hashlib.sha256(data).hexdigest()}); _tar_add(tar, rel, data)
            keyfile = Path(cfg.instance_dir) / "secret.key"
            has_key = encrypted and keyfile.is_file()
            if has_key:
                _tar_add(tar, "instance/secret.key", keyfile.read_bytes())
            manifest = {"format": 1, "created_at": utcnow(), "schema_version": schema, "db_sha256": hashlib.sha256(db_bytes).hexdigest(), "counts": counts,
                        "files": files, "includes_secret_key": has_key, "encrypted": encrypted, "created_by": created_by}
            _tar_add(tar, "manifest.json", json.dumps(manifest, indent=1).encode())
        payload = _encrypt(buf.getvalue(), cfg.backup_passphrase) if encrypted else buf.getvalue()
    path = out_dir / name
    n = 1
    while path.exists():                                   # two backups in the same second must never overwrite each other
        n += 1
        path = out_dir / name.replace(".tar.gz", f"-{n}.tar.gz")
    name = path.name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(payload)
    sha = hashlib.sha256(payload).hexdigest()
    rep = verify_file(cfg, path)                           # a backup you have not read back is not a backup
    db.execute("INSERT INTO backups (filename,created_at,size_bytes,sha256,encrypted,includes_media,verified_at,verify_ok,created_by) VALUES (?,?,?,?,?,1,?,?,?)",
               (name, utcnow(), len(payload), sha, int(encrypted), utcnow(), int(rep["ok"]), created_by))
    if not rep["ok"]:
        raise BackupError("Backup was written but failed verification: " + "; ".join(rep["problems"]))
    return {"filename": name, "size": len(payload), "sha256": sha, "encrypted": encrypted, "counts": counts, "includes_secret_key": has_key}


def _open_tar(cfg, path: Path):
    raw = Path(path).read_bytes()
    if raw.startswith(MAGIC):
        raw = _decrypt(raw, cfg.backup_passphrase)
    return tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz")


def _safe_members(tar):
    for m in tar.getmembers():
        n = m.name
        if m.issym() or m.islnk() or m.isdev() or n.startswith("/") or ".." in Path(n).parts:
            raise BackupError(f"Unsafe entry in backup: {n}")
        yield m


def extract(cfg, path: Path, dest: Path):
    """Unpack a backup into `dest` (must be empty or new). Refuses anything that could write outside it."""
    dest = Path(dest)
    if dest.exists() and any(dest.iterdir()):
        raise BackupError("The destination folder must be empty - restore never overwrites existing data.")
    dest.mkdir(parents=True, exist_ok=True)
    with _open_tar(cfg, path) as tar:
        members = list(_safe_members(tar))
        for m in members:
            if m.isfile():
                target = dest / m.name
                target.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(m) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                os.chmod(target, 0o600)
    return json.loads((dest / "manifest.json").read_text())


def verify_file(cfg, path: Path):
    """Restore into a temp dir and check: manifest, database integrity, foreign keys, row counts, file checksums."""
    problems = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            man = extract(cfg, path, Path(tmp) / "r")
            r = Path(tmp) / "r"
            if hashlib.sha256((r / "ticketing.db").read_bytes()).hexdigest() != man["db_sha256"]:
                problems.append("database checksum differs from manifest")
            c = sqlite3.connect(r / "ticketing.db")
            try:
                if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    problems.append("integrity_check failed")
                if c.execute("PRAGMA foreign_key_check").fetchall():
                    problems.append("foreign key violations")
                for t, n in man["counts"].items():
                    if c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] != n:
                        problems.append(f"row count mismatch in {t}")
            finally:
                c.close()
            for f in man["files"]:
                p = r / f["path"]
                if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != f["sha256"]:
                    problems.append(f"file missing or altered: {f['path']}")
            return {"ok": not problems, "problems": problems, "manifest": man}
    except BackupError as e:
        return {"ok": False, "problems": [str(e)], "manifest": None}
    except Exception as e:                                     # damaged archive etc.
        return {"ok": False, "problems": [f"unreadable backup ({type(e).__name__})"], "manifest": None}


def list_files(cfg):
    d = backup_dir(cfg)
    return sorted((p for p in d.iterdir() if p.is_file() and p.name.startswith(PREFIX)), reverse=True)


def prune(cfg, db):
    """Grandfather-father-son: keep the newest backup of each of the last N days / weeks / months, delete the rest. Never deletes the newest."""
    files = list_files(cfg)
    keep, seen = set(), {"d": set(), "w": set(), "m": set()}
    for i, p in enumerate(files):                              # newest first
        try:
            ts = datetime.strptime(p.name[len(PREFIX):len(PREFIX) + 15], "%Y%m%d-%H%M%S")
        except ValueError:
            keep.add(p); continue
        if i == 0:
            keep.add(p)
        for k, key, limit in (("d", ts.strftime("%Y%m%d"), cfg.backup_keep_daily), ("w", ts.strftime("%G%V"), cfg.backup_keep_weekly), ("m", ts.strftime("%Y%m"), cfg.backup_keep_monthly)):
            if key not in seen[k] and len(seen[k]) < limit:
                seen[k].add(key); keep.add(p)
    removed = []
    for p in files:
        if p not in keep:
            p.unlink(missing_ok=True); db.execute("DELETE FROM backups WHERE filename=?", (p.name,)); removed.append(p.name)
    return removed


def last_ok(db):
    return db.scalar("SELECT MAX(created_at) FROM backups WHERE verify_ok=1")
