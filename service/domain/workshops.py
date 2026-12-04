"""Manage the workshop catalogue and live seat inventory."""

from datetime import datetime
from re import fullmatch


def key(value, label):
    if not isinstance(value, str) or not fullmatch("[a-z0-9][a-z0-9-]{0,63}", value):
        raise ValueError(f"{label} must be a lowercase identifier")
    return value


def integer(value, label, lower=1, upper=10000):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{label} outside {lower}–{upper}")
    return value


def time(value, label):
    if not isinstance(value, str) or not fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
        raise ValueError(f"{label} must be a UTC timestamp")
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


def flag(value, label):
    if type(value) is not bool:
        raise ValueError(f"{label} must be boolean")
    return value


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS workshops(
            workshop TEXT PRIMARY KEY, title TEXT NOT NULL, district TEXT NOT NULL,
            topic TEXT NOT NULL, beginner INTEGER NOT NULL, accessible INTEGER NOT NULL,
            duration INTEGER NOT NULL, capacity INTEGER NOT NULL, reserved INTEGER NOT NULL,
            deadline TEXT NOT NULL, state TEXT NOT NULL, revision INTEGER NOT NULL
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS workshop_matching ON workshops(district, state, deadline)
    """)


def normalized(data):
    item = {field: key(data.get(field), field) for field in ("workshop", "district", "topic")}
    title = data.get("title")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
        raise ValueError("title must have one to one hundred characters")
    item["title"] = title.strip()
    item["beginner"] = int(flag(data.get("beginner", False), "beginner"))
    item["accessible"] = int(flag(data.get("accessible", False), "accessible"))
    item["duration"] = integer(data.get("duration"), "duration", 15, 480)
    item["capacity"] = integer(data.get("capacity"), "capacity", 1, 500)
    time(data.get("deadline"), "deadline")
    item["deadline"] = data["deadline"]
    item["revision"] = integer(data.get("revision"), "revision")
    return item


def get(db, workshop):
    row = db.execute("SELECT * FROM workshops WHERE workshop=?", (workshop,)).fetchone()
    if not row:
        raise ValueError("unknown workshop")
    return row


def show(db, data):
    row = get(db, key(data.get("workshop"), "workshop"))
    values = dict(row)
    values["available"] = values["capacity"] - values["reserved"]
    return values


def publish(db, data):
    item = normalized(data)
    prior = db.execute("SELECT * FROM workshops WHERE workshop=?", (item["workshop"],)).fetchone()
    if prior and prior["revision"] == item["revision"]:
        if all(prior[k] == v for k, v in item.items()):
            return show(db, data)
        raise ValueError("workshop revision already published with different values")
    if item["revision"] != (prior["revision"] if prior else 0) + 1:
        raise ValueError("workshop revisions must be consecutive")
    if prior and item["capacity"] < prior["reserved"]:
        raise ValueError("capacity cannot be less than seats already reserved")
    db.execute("""
        INSERT INTO workshops(workshop,title,district,topic,beginner,accessible,duration,capacity,reserved,
                              deadline,state,revision)
        VALUES(:workshop,:title,:district,:topic,:beginner,:accessible,:duration,:capacity,0,:deadline,'open',:revision)
        ON CONFLICT(workshop) DO UPDATE SET title=excluded.title,district=excluded.district,topic=excluded.topic,
          beginner=excluded.beginner,accessible=excluded.accessible,duration=excluded.duration,
          capacity=excluded.capacity,deadline=excluded.deadline,revision=excluded.revision
    """, item)
    return show(db, data)


def set_state(db, data):
    get(db, key(data.get("workshop"), "workshop"))
    state = data.get("state")
    if state not in ("open", "paused"):
        raise ValueError("state must be open or paused")
    db.execute("UPDATE workshops SET state=? WHERE workshop=?", (state, data["workshop"]))
    return show(db, data)


def block(row, as_of, accessible=False):
    if row["state"] != "open":
        return "paused"
    if as_of >= row["deadline"]:
        return "registration-closed"
    if row["reserved"] >= row["capacity"]:
        return "full"
    if accessible and not row["accessible"]:
        return "accessibility-required"
    return None


def find(db, district):
    return db.execute("SELECT * FROM workshops WHERE district=? ORDER BY workshop", (district,)).fetchall()


def reserve(db, workshop, at, accessible=False):
    row = get(db, workshop)
    reason = block(row, at, accessible)
    if reason:
        raise ValueError(f"cannot reserve workshop: {reason}")
    db.execute("UPDATE workshops SET reserved=reserved+1 WHERE workshop=?", (workshop,))
    return row["capacity"] - row["reserved"] - 1


def release(db, workshop):
    row = get(db, workshop)
    if row["reserved"] < 1:
        raise ValueError("no reserved seat to release")
    db.execute("UPDATE workshops SET reserved=reserved-1 WHERE workshop=?", (workshop,))
    return row["capacity"] - row["reserved"] + 1


def availability(db, data):
    district = key(data.get("district"), "district")
    at = data.get("as_of")
    time(at, "as_of")
    access = flag(data.get("accessible", False), "accessible")
    catalogue = []
    for row in find(db, district):
        catalogue.append({
            "workshop": row["workshop"],
            "available": row["capacity"] - row["reserved"],
            "block_reason": block(row, at, access),
        })
    return {"district": district, "observed_at": at,
            "open_count": sum(card["block_reason"] is None for card in catalogue), "workshops": catalogue}
