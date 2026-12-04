"""Confirm seats and attribute conversion to the latest eligible impression."""

from datetime import datetime, timedelta

from . import impressions, workshops


WINDOW = timedelta(hours=48)


def shift(timestamp, amount):
    value = workshops.time(timestamp, "timestamp")
    try:
        result = value + amount
    except OverflowError:
        result = datetime.min if amount < timedelta(0) else datetime.max
    return result.isoformat(timespec="seconds") + "Z"


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS workshop_registrations(
            booking TEXT PRIMARY KEY, visitor TEXT NOT NULL, workshop TEXT NOT NULL REFERENCES workshops,
            completed_at TEXT NOT NULL, impression TEXT REFERENCES workshop_impressions,
            accessible INTEGER NOT NULL, cancelled_at TEXT, seats_remaining INTEGER NOT NULL
        )
    """)
    db.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS workshop_active_booking
        ON workshop_registrations(visitor, workshop) WHERE cancelled_at IS NULL
    """)


def report(row):
    return {
        "booking": row["booking"],
        "visitor": row["visitor"],
        "workshop": row["workshop"],
        "completed_at": row["completed_at"],
        "accessible": bool(row["accessible"]),
        "impression": row["impression"],
        "attribution": "last-eligible-impression" if row["impression"] else "direct-booking",
        "state": "cancelled" if row["cancelled_at"] else "confirmed",
        "cancelled_at": row["cancelled_at"],
        "seats_after_booking": row["seats_remaining"],
    }


def row_by_code(db, code):
    return db.execute("SELECT * FROM workshop_registrations WHERE booking=?", (code,)).fetchone()


def confirm(db, data):
    booking, visitor, workshop = [workshops.key(data.get(name), name) for name in ("booking", "visitor", "workshop")]
    completed = data.get("completed_at")
    workshops.time(completed, "completed_at")
    access = workshops.flag(data.get("accessible", False), "accessible")
    row = row_by_code(db, booking)
    if row:
        if (visitor, workshop, completed, access) != (row["visitor"], row["workshop"], row["completed_at"], row["accessible"]):
            raise ValueError("conflicting booking identity")
        return {**report(row), "booked": False}
    if db.execute("""
        SELECT 1 FROM workshop_registrations WHERE visitor=? AND workshop=? AND cancelled_at IS NULL
    """, (visitor, workshop)).fetchone():
        raise ValueError("visitor already has an active workshop booking")
    touch = impressions.eligible_touch(db, visitor, workshop, shift(completed, -WINDOW), completed)
    available = workshops.reserve(db, workshop, completed, accessible=access)
    db.execute("INSERT INTO workshop_registrations VALUES(?,?,?,?,?,?,NULL,?)",
               (booking, visitor, workshop, completed, touch["impression"] if touch else None, int(access), available))
    return {**report(row_by_code(db, booking)), "booked": True}


def read(db, data):
    row = row_by_code(db, workshops.key(data.get("booking"), "booking"))
    if not row:
        raise ValueError("unknown booking")
    return report(row)


def cancel(db, data):
    current = read(db, data)
    through = data.get("cancelled_at")
    workshops.time(through, "cancelled_at")
    if through < current["completed_at"]:
        raise ValueError("cancellation predates booking")
    if current["cancelled_at"]:
        if current["cancelled_at"] != through:
            raise ValueError("booking already has a different cancellation time")
        return {**current, "changed": False}
    db.execute("UPDATE workshop_registrations SET cancelled_at=? WHERE booking=?", (through, current["booking"]))
    workshops.release(db, current["workshop"])
    return {**read(db, data), "changed": True}


def outcome_index(db, as_of):
    rows = db.execute("""
        SELECT impression, completed_at, cancelled_at FROM workshop_registrations
        WHERE impression IS NOT NULL AND completed_at<=?
    """, (as_of,)).fetchall()
    resolved = {}
    for row in rows:
        if row["cancelled_at"] is None or row["cancelled_at"] > as_of:
            resolved.setdefault(row["impression"], []).append(row["completed_at"])
    return resolved


def funnel(db, data):
    code = workshops.key(data.get("workshop"), "workshop")
    workshops.get(db, code)
    at = data.get("as_of")
    workshops.time(at, "as_of")
    channels = {}
    converted = outcome_index(db, at)
    for touch in impressions.window(db, shift(at, -WINDOW)):
        if touch["workshop"] == code:
            stats = channels.setdefault(touch["channel"], {"matured": 0, "converted": 0})
            stats["matured"] += 1
            stats["converted"] += touch["impression"] in converted
    for stats in channels.values():
        stats["rate"] = round(stats["converted"] / stats["matured"], 6)
    return {"workshop": code, "as_of": at, "channels": channels}


def agenda(db, data):
    visitor = workshops.key(data.get("visitor"), "visitor")
    at = data.get("as_of")
    workshops.time(at, "as_of")
    rows = db.execute("""
        SELECT * FROM workshop_registrations
        WHERE visitor=? AND completed_at<=? AND (cancelled_at IS NULL OR cancelled_at>?)
        ORDER BY completed_at DESC,booking
    """, (visitor, at, at)).fetchall()
    results = []
    for row in rows:
        results.append({**report(row), "state": "confirmed", "cancelled_at": None})
    return {"visitor": visitor, "active": results}


def attribution_evidence(db, data):
    booking = read(db, data)
    at = booking["completed_at"]
    if booking["impression"]:
        evidence = impressions.lookup(db, {"impression": booking["impression"]})
        delay = workshops.time(at, "completed_at") - workshops.time(evidence["offered_at"], "offered_at")
        return {"booking": booking["booking"], "reason": booking["attribution"],
                "elapsed_seconds": int(delay.total_seconds()), "touch": evidence}
    return {"booking": booking["booking"], "reason": "direct-booking", "elapsed_seconds": None, "touch": None}
