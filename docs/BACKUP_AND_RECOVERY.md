# Backup and recovery

What is protected: the database (orders, tickets, payments, check-ins, users, audit log, site content), uploaded media and posters, finance records and their receipts, and - in encrypted backups only - the signing key `instance/secret.key` that validates QR codes. Ticket PDFs are not backed up because they can be regenerated from the database.

## 1. Schedule (set this up once)

| What | How often | Command |
|---|---|---|
| Backup + verify + prune | daily, 02:30 | `flask --app server:create_app backup --prune` |
| Release stale reservations | every 5 min | `flask --app server:create_app release-stale-orders` |
| Send queued emails | every 2 min | `flask --app server:create_app send-emails` |
| Apply retention policy | daily, 03:30 | `flask --app server:create_app apply-retention` |
| Copy backups off the server | daily, after the backup | `rclone copy` / `rsync` of `EM_BACKUP_DIR` to another machine or bucket |

cron example (run as the app's own user, with the same environment as the web app):

```
30 2 * * *  cd /srv/event-ministry && . ./.env && flask --app server:create_app backup --prune >> /var/log/em-backup.log 2>&1
30 3 * * *  cd /srv/event-ministry && . ./.env && flask --app server:create_app apply-retention >> /var/log/em-retention.log 2>&1
```

Retention of backups: the newest backup of each of the last 14 days, 8 weeks and 12 months (`EM_BACKUP_KEEP_*`). The newest backup is never deleted. A backup taken during an event day should be followed by one the next morning.

## 2. Protection of the backups

- Set `EM_BACKUP_PASSPHRASE`. Backups are then encrypted (scrypt-derived key, Fernet/AES) and include the signing key. Without a passphrase they are plain and the signing key is left out - do not run production like that.
- Files are created with mode 0600 in a 0700 folder. Only the Super administrator sees the Backups page; there is no download link, so a backup cannot be fetched through the website.
- Keep the passphrase in a password manager and give a second trusted person access. **A lost passphrase means an unreadable backup.**
- Never put `.env`, the passphrase or backup files in Git (`.gitignore` already excludes them).
- Keep at least one copy on a different machine/provider (an off-site copy protects against a lost server or ransomware). Use storage credentials that can only add files, not delete them, where the provider allows it.

## 3. Every backup is tested when it is made

After writing the file the app unpacks it into a temporary folder and checks the manifest, the SHA-256 of the database, `PRAGMA integrity_check`, foreign keys, row counts and every media checksum. A backup that fails is reported as failed and the dashboard warns if there has been no verified backup for 36 hours. You can re-check any file: `flask ... backup-verify FILE` or the Verify button.

## 4. Restore procedure

Restore never overwrites live data: it unpacks into an empty folder.

1. Stop the site (or enable maintenance mode if the admin still works).
2. Pick a backup: `ls $EM_BACKUP_DIR` (newest first) - or fetch it from the off-site copy.
3. `export EM_BACKUP_PASSPHRASE='...'` then `flask --app server:create_app backup-verify FILE`. Proceed only on `VERIFIED OK`.
4. `flask --app server:create_app restore-backup FILE --to /srv/restore-YYYYMMDD`
5. Check the restored copy: `sqlite3 /srv/restore-*/ticketing.db "PRAGMA integrity_check; SELECT COUNT(*) FROM orders; SELECT COUNT(*) FROM tickets;"` and compare with `manifest.json`.
6. Move the damaged files aside (do not delete them yet): `mv instance/ticketing.db instance/ticketing.db.damaged` (also the `-wal` and `-shm` files).
7. Copy `ticketing.db` into `instance/`, copy `storage/` into place, and copy `instance/secret.key` from the restore folder **only if the old key is lost** (tickets already issued stay valid only with the same signing key).
8. Set file modes: `chmod 700 instance storage; chmod 600 instance/ticketing.db`.
9. Start the app, sign in, open Security (posture checklist) and Orders, and scan one known ticket in the gate scanner.
10. Orders paid between the backup time and the failure: compare with the payment provider's dashboard (PayHere) and use the order page / admin to reconcile. Paid notifications are idempotent, so asking the provider to resend them is safe.
11. Make a new backup straight away and note the incident (what failed, which backup was used, how much time was lost).

## 5. Recovery targets and failure plans

- Recovery point: up to 24 hours of data with the daily schedule. Run the backup more often (e.g. every 4 hours) before and during big sales if that is too much.
- Recovery time target: under an hour on a prepared replacement server (Python, this code, `.env`, latest backup).
- Server lost: build a new server from the repository, restore `.env` from your password manager, restore the latest off-site backup (steps 3-9).
- Database corrupted: restore as above. SQLite's `PRAGMA integrity_check` output goes in the incident note.
- Signing key lost and no backup: previously issued QR codes cannot be verified. Fall back to verifying by ticket number in the scanner (the database is the source of truth) and re-issue links.
- Payment provider outage: orders stay `pending_payment`; nothing is issued without a verified payment; reservations expire normally.
- Suspected compromise: enable maintenance mode, rotate `EM_PAYHERE_MERCHANT_SECRET` at the provider, rotate `EM_SECRET_KEY` only after deciding how to handle issued QR codes, reset staff passwords, review the Security log, restore from a backup taken before the incident.

## 6. Restore drill

Do a drill before launch and then every quarter: restore the latest backup to a scratch folder, run the checks in step 5 and open it with a test copy of the app. The drill for this release (cloud test environment, demo data) passed: backup, verify, restore, integrity check, wrong passphrase refused, restore into a non-empty folder refused. A drill on your real server and storage still has to be done by you.
