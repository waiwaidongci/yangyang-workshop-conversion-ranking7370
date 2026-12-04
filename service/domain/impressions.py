"""Capture the online context and features used for each impression."""

import json

from . import workshops


FEATURES = ("same_topic", "beginner_fit", "short_session", "near_deadline", "few_seats")
CHANNELS = ("mobile", "desk", "web")


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS workshop_impressions(
            impression TEXT PRIMARY KEY, visitor TEXT NOT NULL, workshop TEXT NOT NULL REFERENCES workshops,
            offered_at TEXT NOT NULL, channel TEXT NOT NULL, model_version INTEGER,
            context TEXT NOT NULL, features TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS workshop_touch_lookup
        ON workshop_impressions(visitor, workshop, offered_at, impression)
    """)


def request(data):
    district = workshops.key(data.get("district"), "district")
    visitor = workshops.key(data.get("visitor"), "visitor")
    topic = workshops.key(data.get("topic"), "topic")
    channel = data.get("channel", "web")
    if channel not in CHANNELS:
        raise ValueError("channel must be mobile, desk or web")
    workshops.time(data.get("as_of"), "as_of")
    return {
        "visitor": visitor,
        "district": district,
        "topic": topic,
        "channel": channel,
        "as_of": data["as_of"],
        "beginner": workshops.flag(data.get("beginner", False), "beginner"),
        "accessible": workshops.flag(data.get("accessible", False), "accessible"),
        "duration_limit": workshops.integer(data.get("duration_limit", 90), "duration_limit", 15, 480),
    }


def vector(workshop, context):
    remaining = workshops.time(workshop["deadline"], "deadline") - workshops.time(context["as_of"], "as_of")
    return (
        int(workshop["topic"] == context["topic"]),
        int(not context["beginner"] or workshop["beginner"]),
        int(workshop["duration"] <= context["duration_limit"]),
        int(remaining.total_seconds() <= 86400),
        int(workshop["capacity"] - workshop["reserved"] <= 3),
    )


def encoded(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def report(row):
    return {
        "impression": row["impression"],
        "visitor": row["visitor"],
        "workshop": row["workshop"],
        "offered_at": row["offered_at"],
        "channel": row["channel"],
        "context": json.loads(row["context"]),
        "features": dict(zip(FEATURES, json.loads(row["features"]))),
        "model_version": row["model_version"],
    }


def previous(db, impression):
    return db.execute("SELECT * FROM workshop_impressions WHERE impression=?", (impression,)).fetchone()


def record(db, data, model_version=None):
    code = workshops.key(data.get("impression"), "impression")
    ctx = request(data)
    item = workshops.get(db, workshops.key(data.get("workshop"), "workshop"))
    existing = previous(db, code)
    if existing:
        if existing["context"] != encoded(ctx) or existing["workshop"] != item["workshop"]:
            raise ValueError("conflicting impression identity")
        return {**report(existing), "recorded": False}
    if item["district"] != ctx["district"]:
        raise ValueError("workshop district differs from impression district")
    failure = workshops.block(item, ctx["as_of"], ctx["accessible"])
    if failure:
        raise ValueError(f"workshop unavailable for impression: {failure}")
    db.execute("""
        INSERT INTO workshop_impressions VALUES(?, ?, ?, ?, ?, ?, ?, ?)
    """, (code, ctx["visitor"], item["workshop"], ctx["as_of"], ctx["channel"], model_version,
          encoded(ctx), encoded(vector(item, ctx))))
    return {**report(previous(db, code)), "recorded": True}


def lookup(db, data):
    row = previous(db, workshops.key(data.get("impression"), "impression"))
    if not row:
        raise ValueError("unknown impression")
    return report(row)


def visitor_history(db, data):
    visitor = workshops.key(data.get("visitor"), "visitor")
    limit = workshops.integer(data.get("limit", 20), "limit", 1, 100)
    rows = db.execute("""
        SELECT * FROM workshop_impressions
        WHERE visitor=? ORDER BY offered_at DESC,impression DESC LIMIT ?
    """, (visitor, limit)).fetchall()
    return {"visitor": visitor, "impressions": [report(row) for row in rows]}


def eligible_touch(db, visitor, workshop, earliest, latest):
    return db.execute("""
        SELECT * FROM workshop_impressions
        WHERE visitor=? AND workshop=? AND offered_at BETWEEN ? AND ?
        ORDER BY offered_at DESC,impression DESC LIMIT 1
    """, (visitor, workshop, earliest, latest)).fetchone()


def window(db, last_available):
    return db.execute("""
        SELECT * FROM workshop_impressions WHERE offered_at<=?
        ORDER BY offered_at,impression
    """, (last_available,)).fetchall()


def feature_shift(db, data):
    from_at = data.get("from")
    through = data.get("through")
    if workshops.time(through, "through") < workshops.time(from_at, "from"):
        raise ValueError("through must follow from")
    rows = db.execute("""
        SELECT channel,features FROM workshop_impressions WHERE offered_at BETWEEN ? AND ?
    """, (from_at, through)).fetchall()
    channels = {}
    for row in rows:
        order = channels.setdefault(row["channel"], [0] * (1 + len(FEATURES)))
        order[0] += 1
        for index, value in enumerate(json.loads(row["features"])):
            order[index + 1] += value
    return {"from": from_at, "through": through,
            "total_impressions": sum(stats[0] for stats in channels.values()), "channels": {
        channel: {"count": stats[0], "feature_rates": dict(zip(FEATURES, (v / stats[0] for v in stats[1:])))}
        for channel, stats in channels.items()
    }}
