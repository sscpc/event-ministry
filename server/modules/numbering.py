"""MODULE: ticket numbering.   EM-[2 LETTERS]-[YYMMDD]-[SEQUENCE]   e.g. EM-SA-261129-0001

Sequences are allocated on the server inside the caller's write transaction (BEGIN IMMEDIATE), from a counter
row per (code, date). The counter row is owned by one event, so each event/date numbers independently and two
events can never produce the same number. A UNIQUE constraint on tickets.ticket_number is the final guard.
"""


class NumberingError(RuntimeError):
    pass


def allocate(db, event, event_date: str = None):
    """Returns (ticket_number, yymmdd, seq). MUST be called inside `with db.tx():`."""
    if not db._depth:
        raise NumberingError("allocate() must run inside a transaction")
    d = event_date or event["event_date"]
    yymmdd = d[2:4] + d[5:7] + d[8:10]
    prefix = event["ticket_prefix"]
    db.execute("INSERT OR IGNORE INTO ticket_sequences (prefix,yymmdd,event_id,last_seq) VALUES (?,?,?,0)", (prefix, yymmdd, event["id"]))
    owner = db.scalar("SELECT event_id FROM ticket_sequences WHERE prefix=? AND yymmdd=?", (prefix, yymmdd))
    if owner != event["id"]:
        raise NumberingError(f"Ticket code {prefix}/{yymmdd} belongs to another event.")
    db.execute("UPDATE ticket_sequences SET last_seq = last_seq + 1 WHERE prefix=? AND yymmdd=?", (prefix, yymmdd))
    seq = db.scalar("SELECT last_seq FROM ticket_sequences WHERE prefix=? AND yymmdd=?", (prefix, yymmdd))
    return f"EM-{prefix}-{yymmdd}-{seq:04d}", yymmdd, seq
