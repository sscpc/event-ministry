# Finance (Stage 12)

Admin > Finance. Everything is calculated from the `fin_entries` table at the moment a page is opened. Nothing on the public website reads or shows finance data.

## What is recorded
| Kind | Source | How it gets there |
|---|---|---|
| Revenue, ticket sales | Gateway verified | Created automatically when a payment passes the signature and amount checks. One row per paid order. |
| Refund | From order refund | Created automatically when a refund is recorded on an order (Admin > Orders). |
| Revenue / expense | Manual entry | Typed in by staff (Add revenue / Add expense). |

Manual entries always carry the label "Manual entry", even if the category is Ticket Sales. A gateway row cannot be created or edited by hand: its amount, order, payment and currency are locked by database triggers. The only editable parts are notes and the processing fee.

## Transaction IDs
`REV-YYYY-NNNNNN`, `EXP-YYYY-NNNNNN`, `REF-YYYY-NNNNNN`. Numbers run per year and are never reused.

## Statuses (same colours everywhere)
Received (green), Pending (orange), Partially Received (blue), Refunded (red), Cancelled (grey), Under Verification (purple). Expenses use "Paid" in place of "Received".

## Totals
- **Gross revenue**: all recorded income except cancelled records.
- **Confirmed received**: money actually received (full amount of Received records, the received part of Partially Received).
- **Pending income**: gross minus received.
- **Total expenses**: expenses paid. Unpaid expenses are shown separately as "still to pay".
- **Refunds**: all refund rows.
- **Processing fees**: only where a fee was recorded; never estimated.
- **Net operating result** = received - refunds - fees - expenses paid.

## Preventing duplicates
1. Unique `(source, source_ref)`: the same order or refund can never produce two rows.
2. Unique manual reference per kind (cancelled records excluded).
3. References are also checked against gateway rows; a near-duplicate (same payer, amount and date) asks for confirmation.
4. Syncing is idempotent and safe to repeat.

## Automatic sync
- A payment or refund triggers a sync of that order straight away.
- A catch-up sync runs when finance pages open, and on demand with `python3 -m flask --app server finance-sync`.
- A sync failure is logged and never blocks a payment.
- The app does not call the gateway. "Sync when the provider supports it" means the gateway notification (webhook) drives status. If the provider is later changed, only `payment_service` needs to change.

## Roles and permissions
| Permission | Administrator | Finance officer | Others |
|---|---|---|---|
| finance.view, manage, export | yes | yes | no |
| finance.verify (mark money received/paid) | no | yes | no |
| finance.refund (refund a manual entry) | no | yes | no |

Without `finance.verify`, a record that claims to be received is saved as **Under Verification**. Order refunds still need `refunds.manage` (Administrator, Ticketing manager). Superadmin has everything.

## Records can't be deleted
Confirmed records have no delete action and a database trigger blocks DELETE. Use Archive (reversible, audited) or Cancel / Refund.

## Documents
Receipts and invoices (PDF, JPG, PNG or WebP, up to 8 MB): the extension must match the real file content, files are stored outside the web root under random names, downloads are forced as attachments with `nosniff`, and they are append-only.

## Audit
Every create, edit, status change, verification, refund, archive, document upload and download is written to the append-only activity log with who and when. Each transaction page shows its own history.

## Reports (PDF, XLSX, CSV)
Revenue, expense, event financial statement, sponsorship, payment, monthly, yearly. Filters: event, status, date range. CSV and XLSX neutralise spreadsheet formulas; money is a real number in XLSX. Every download is audited.

## Backups
Finance documents are in the backup, and the backup manifest counts finance records. Restore uses the same drill as other data (docs/BACKUP_AND_RECOVERY.md).

## Limits
- Money is not moved by this app; it records what the payment provider reports.
- The processing fee is only known if staff enter it (the payment notification handled here does not carry one).
- Single currency per event; totals group by LKR.
- Nothing here is accounting or tax advice. Have an accountant confirm how the figures map to your books.
