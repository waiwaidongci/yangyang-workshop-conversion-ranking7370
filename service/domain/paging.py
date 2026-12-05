"""Issue workshop card batches, acknowledge what reached the screen, and resume.

Issuing a batch only renders cards: no exposure is stored yet.  A device
acknowledges the cards it actually displayed with an on-screen receipt, and that
receipt is the moment the exposure is recorded: its time is the receipt time
while the visitor context and five features stay frozen at issuance.  Resuming
the same batch keeps every card that already has a receipt at its position; an
unacknowledged card that is now full or paused is replaced at the same position
from the current ranking.  Receipts and replacements are serialised by the
write transaction, so a receipt that lands first keeps the original card, while
a late receipt for a card already replaced still records its exposure and never
takes the position back.  Reading a batch version returns the on-screen cards
and their positions.
"""

import json

from . import impressions, ranking, workshops

MAX_LIST = 60
MAX_LIMIT = 50
MAX_SEQUENCE = 999999
MAX_VERSION = 10000


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS workshop_card_batches(
            list_id TEXT PRIMARY KEY, context TEXT NOT NULL, version INTEGER NOT NULL,
            model_version INTEGER, release_revision INTEGER, sequence INTEGER NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS workshop_card_slots(
            list_id TEXT NOT NULL REFERENCES workshop_card_batches(list_id),
            version INTEGER NOT NULL, position INTEGER NOT NULL, card TEXT NOT NULL,
            sequence INTEGER NOT NULL, workshop TEXT NOT NULL REFERENCES workshops,
            title TEXT NOT NULL, score REAL NOT NULL, features TEXT NOT NULL,
            context TEXT NOT NULL, model_version INTEGER, available INTEGER NOT NULL,
            PRIMARY KEY(list_id, version, position)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS workshop_card_receipts(
            list_id TEXT NOT NULL REFERENCES workshop_card_batches(list_id),
            card TEXT NOT NULL, position INTEGER NOT NULL, workshop TEXT NOT NULL,
            impression TEXT NOT NULL, received_at TEXT NOT NULL,
            PRIMARY KEY(list_id, card)
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS workshop_card_receipt_order
        ON workshop_card_receipts(list_id, position, card)
    """)


def list_key(value):
    code = workshops.key(value, "list_id")
    if len(code) > MAX_LIST:
        raise ValueError(f"list_id is limited to {MAX_LIST} characters for card batches")
    return code


def card_token(list_id, sequence):
    token = f"{list_id}-{sequence}"
    if len(token) > 64:
        raise ValueError("card identifier is too long")
    return token


def batch_row(db, list_id):
    return db.execute("SELECT * FROM workshop_card_batches WHERE list_id=?", (list_id,)).fetchone()


def require_batch(db, list_id):
    row = batch_row(db, list_id)
    if row is None:
        raise ValueError("unknown card batch")
    return row


def slots(db, list_id, version):
    return db.execute("""
        SELECT * FROM workshop_card_slots WHERE list_id=? AND version=?
        ORDER BY position
    """, (list_id, version)).fetchall()


def receipts(db, list_id):
    rows = db.execute("""
        SELECT * FROM workshop_card_receipts WHERE list_id=? ORDER BY position, card
    """, (list_id,)).fetchall()
    return {row["card"]: row for row in rows}


def card(db, list_id, token):
    return db.execute("""
        SELECT * FROM workshop_card_slots WHERE list_id=? AND card=?
        ORDER BY version DESC LIMIT 1
    """, (list_id, token)).fetchone()


def versions(db, list_id):
    return [row[0] for row in db.execute("""
        SELECT DISTINCT version FROM workshop_card_slots WHERE list_id=? ORDER BY version
    """, (list_id,))]


def feature_list(order):
    return [order["features"][name] for name in impressions.FEATURES]


def feature_map(value):
    return dict(zip(impressions.FEATURES, json.loads(value)))


def rebind_context(context, as_of):
    return impressions.encoded({**context, "as_of": as_of})


def view(db, row, receipt=None, retained=False, refilled=False, as_of=None):
    context = json.loads(row["context"])
    reason = workshops.block(workshops.get(db, row["workshop"]),
                             as_of or context["as_of"], context["accessible"])
    accepted = receipt is not None
    return {
        "position": row["position"],
        "card": row["card"],
        "impression": row["card"],
        "workshop": row["workshop"],
        "title": row["title"],
        "predicted_completion": row["score"],
        "available": row["available"],
        "features": feature_map(row["features"]),
        "model_version": row["model_version"],
        "issued_at": context["as_of"],
        "received": accepted,
        "acknowledged": accepted,
        "confirmed": accepted,
        "received_at": receipt["received_at"] if receipt else None,
        "retained": retained,
        "refilled": refilled,
        "block_reason": reason,
    }


def presentation(db, batch, version, created, retained=(), refilled=(), dropped=(), as_of=None):
    held = receipts(db, batch["list_id"])
    cards = [view(db, row, held.get(row["card"]), row["card"] in retained,
                  row["card"] in refilled, as_of)
             for row in slots(db, batch["list_id"], version)]
    return {
        "list_id": batch["list_id"],
        "version": version,
        "versions": versions(db, batch["list_id"]),
        "issued_at": json.loads(batch["context"])["as_of"],
        "observed_as_of": as_of,
        "mode": "conversion-model" if batch["model_version"] else "catalogue-prior",
        "model_version": batch["model_version"],
        "release_revision": batch["release_revision"],
        "cards": cards,
        "slate": cards,
        "positions": {item["card"]: item["position"] for item in cards},
        "retained": [item["card"] for item in cards if item["retained"]],
        "retained_positions": [item["position"] for item in cards if item["retained"]],
        "received": [item["card"] for item in cards if item["received"]],
        "received_positions": {item["card"]: item["position"] for item in cards if item["received"]},
        "refill_positions": [item["position"] for item in cards if item["refilled"]],
        "refilled": [{"position": item["position"], "card": item["card"],
                      "workshop": item["workshop"], "title": item["title"]}
                     for item in cards if item["refilled"]],
        "dropped": list(dropped),
        "created": created,
    }


def add_slot(db, list_id, version, position, sequence, order, context, model_version):
    db.execute("""
        INSERT INTO workshop_card_slots
        VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (list_id, version, position, card_token(list_id, sequence), sequence,
          order["workshop"], order["title"], order["predicted_completion"],
          impressions.encoded(feature_list(order)), context, model_version,
          order["available"]))


def identity(context):
    """Everything that binds a batch, except the viewing time of the issue."""
    return {name: value for name, value in context.items() if name != "as_of"}


def batch_identifier(data):
    for name in ("list_id", "batch", "batch_id", "card_batch"):
        if data.get(name) is not None:
            return list_key(data[name])
    raise ValueError("list_id is required for a card batch")


def issue(db, data):
    list_id = batch_identifier(data)
    context = impressions.request(data)
    limit = workshops.integer(data.get("limit", 10), "limit", 1, MAX_LIMIT)
    bound = impressions.encoded({**context, "limit": limit})
    prior = batch_row(db, list_id)
    if prior is not None:
        stored = json.loads(prior["context"])
        if identity(stored) != identity({**context, "limit": limit}):
            raise ValueError("list identity already recorded for a different context or size")
        if context["as_of"] > stored["as_of"]:
            return resume(db, {**data, "list_id": list_id})
        if context["as_of"] < stored["as_of"]:
            raise ValueError("issue time cannot precede the batch")
        return presentation(db, prior, prior["version"], created=False)
    ranked = ranking.rank(db, {**data, "limit": limit})
    when = context["as_of"]
    db.execute("""
        INSERT INTO workshop_card_batches
        VALUES(?, ?, 1, ?, ?, ?, ?, ?)
    """, (list_id, bound, ranked["model_version"], ranked["release_revision"],
          len(ranked["cards"]), when, when))
    slot_context = impressions.encoded(context)
    for sequence, order in enumerate(ranked["cards"], 1):
        add_slot(db, list_id, 1, sequence, sequence, order, slot_context, ranked["model_version"])
    return presentation(db, batch_row(db, list_id), 1, created=True)


def resolve(db, list_id, spec):
    if type(spec) is int:
        spec = {"position": spec}
    if isinstance(spec, str):
        row = card(db, list_id, workshops.key(spec, "card"))
        if row is None:
            raise ValueError("card was not issued for this list")
        return row
    if not isinstance(spec, dict):
        raise ValueError("cards must be card identifiers or position objects")
    token = spec.get("card", spec.get("impression"))
    if token is not None:
        row = card(db, list_id, workshops.key(token, "card"))
        if row is None:
            raise ValueError("card was not issued for this list")
        for name in ("position", "workshop"):
            if spec.get(name) is not None and spec[name] != row[name]:
                raise ValueError(f"card does not belong to that {name}")
        return row
    position = workshops.integer(spec.get("position", spec.get("slot")), "position", 1, MAX_LIMIT)
    for number in reversed(versions(db, list_id)):
        query = "SELECT * FROM workshop_card_slots WHERE list_id=? AND version=? AND position=?"
        params = [list_id, number, position]
        if spec.get("workshop") is not None:
            query += " AND workshop=?"
            params.append(workshops.key(spec["workshop"], "workshop"))
        row = db.execute(query, params).fetchone()
        if row is not None:
            return row
    raise ValueError("position was not issued for this list")


def requested(data):
    raw = data.get("cards", data.get("received"))
    if raw is None and data.get("card") is not None:
        raw = [data["card"]]
    if raw is None and data.get("positions") is not None:
        raw = data["positions"]
    if raw is None or not isinstance(raw, list) or not 1 <= len(raw) <= MAX_LIMIT:
        raise ValueError(f"cards must contain 1–{MAX_LIMIT} displayed cards")
    return raw


def freeze(db, row, received_at):
    existing = impressions.previous(db, row["card"])
    if existing is not None:
        if existing["workshop"] != row["workshop"] or json.loads(existing["context"]) != json.loads(row["context"]):
            raise ValueError("card exposure identity conflicts with stored impression")
        return impressions.report(existing), False
    context = json.loads(row["context"])
    db.execute("""
        INSERT INTO workshop_impressions
        VALUES(?, ?, ?, ?, ?, ?, ?, ?)
    """, (row["card"], context["visitor"], row["workshop"], received_at,
          context["channel"], row["model_version"], row["context"], row["features"]))
    return impressions.report(impressions.previous(db, row["card"])), True


def confirm(db, data):
    list_id = batch_identifier(data)
    batch = require_batch(db, list_id)
    when = data.get("received_at", data.get("at", json.loads(batch["context"])["as_of"]))
    workshops.time(when, "received_at")
    if when < json.loads(batch["context"])["as_of"]:
        raise ValueError("receipt cannot precede card issuance")
    recorded = already = 0
    seen = []
    for spec in requested(data):
        row = resolve(db, list_id, spec)
        if row["card"] in seen:
            continue
        seen.append(row["card"])
        evidence, created = freeze(db, row, when)
        if created:
            recorded += 1
        else:
            already += 1
        if row["card"] not in receipts(db, list_id):
            db.execute("""
                INSERT INTO workshop_card_receipts
                VALUES(?, ?, ?, ?, ?, ?)
            """, (list_id, row["card"], row["position"], row["workshop"], row["card"], when))
    held = receipts(db, list_id)
    cards = [view(db, card(db, list_id, token), held[token], True) for token in seen]
    return {"list_id": list_id, "version": batch["version"], "cards": cards,
            "recorded": recorded, "already": already,
            "received_cards": seen, "received_at": when,
            "received": [item["card"] for item in cards if item["received"]]}


def resume(db, data):
    list_id = batch_identifier(data)
    batch = require_batch(db, list_id)
    base = json.loads(batch["context"])
    as_of = data.get("as_of")
    workshops.time(as_of, "as_of")
    if as_of < base["as_of"]:
        raise ValueError("resume time cannot precede issuance")
    for name in ("visitor", "district", "topic", "channel", "beginner", "accessible", "duration_limit"):
        if name in data and data[name] != base.get(name):
            raise ValueError(f"list identity bound to a different {name}")
    if "limit" in data and workshops.integer(data["limit"], "limit", 1, MAX_LIMIT) != base["limit"]:
        raise ValueError("list identity bound to a different limit")
    latest = batch["version"]
    current = slots(db, list_id, latest)
    held = receipts(db, list_id)
    keep = []
    dropped = []
    for row in current:
        if row["card"] in held:
            keep.append(row)
            continue
        context = json.loads(row["context"])
        reason = workshops.block(workshops.get(db, row["workshop"]), as_of, context["accessible"])
        if reason:
            dropped.append({"position": row["position"], "card": row["card"],
                            "workshop": row["workshop"], "reason": reason})
        else:
            keep.append(row)
    retained = {row["card"] for row in keep if row["card"] in held}
    if not dropped:
        return presentation(db, batch, latest, created=False, retained=retained, as_of=as_of)
    pool = ranking.rank(db, {**base, "as_of": as_of, "limit": MAX_LIMIT})["cards"]
    used = {row["workshop"] for row in current}
    fills = []
    for entry in dropped:
        candidate = next((order for order in pool if order["workshop"] not in used), None)
        if candidate is not None:
            used.add(candidate["workshop"])
            fills.append((entry["position"], candidate))
    if not fills:
        return presentation(db, batch, latest, created=False, retained=retained,
                            dropped=dropped, as_of=as_of)
    version = latest + 1
    if version > MAX_VERSION:
        raise ValueError("card batch has reached its version limit")
    sequence = batch["sequence"]
    refilled = set()
    fresh = impressions.encoded({**identity(base), "as_of": as_of})
    for row in keep:
        add_slot(db, list_id, version, row["position"], row["sequence"],
                 {"workshop": row["workshop"], "title": row["title"],
                  "predicted_completion": row["score"], "features": feature_map(row["features"]),
                  "model_version": row["model_version"], "available": row["available"]},
                 row["context"], row["model_version"])
    for position, order in fills:
        sequence += 1
        if sequence > MAX_SEQUENCE:
            raise ValueError("card batch has reached its card limit")
        refilled.add(card_token(list_id, sequence))
        add_slot(db, list_id, version, position, sequence, order, fresh,
                 order.get("model_version", batch["model_version"]))
    db.execute("""
        UPDATE workshop_card_batches
        SET version=?, sequence=?, updated_at=?
        WHERE list_id=?
    """, (version, sequence, as_of, list_id))
    return presentation(db, batch_row(db, list_id), version, created=True,
                        retained=retained, refilled=refilled, dropped=dropped, as_of=as_of)


def read(db, data):
    list_id = batch_identifier(data)
    batch = require_batch(db, list_id)
    available = versions(db, list_id)
    version = workshops.integer(data.get("version", batch["version"]), "version", 1, MAX_VERSION)
    if version not in available:
        raise ValueError("unknown card batch version")
    held = receipts(db, list_id)
    as_of = data.get("as_of")
    if as_of is not None:
        workshops.time(as_of, "as_of")
    cards = [view(db, row, held.get(row["card"]), row["card"] in held, False, as_of)
             for row in slots(db, list_id, version)]
    return {
        "list_id": list_id,
        "version": version,
        "versions": available,
        "issued_at": json.loads(batch["context"])["as_of"],
        "context": json.loads(batch["context"]),
        "cards": cards,
        "slate": cards,
        "positions": {item["card"]: item["position"] for item in cards},
        "received": [item for item in cards if item["received"]],
        "received_positions": {item["card"]: item["position"] for item in cards if item["received"]},
        "latest_version": batch["version"],
    }


# Alternate spellings for the same card-batch entry points.
open_batch = issue
issue_cards = issue
issue_batch = issue
issue_card_batch = issue
record_receipt = confirm
confirm_cards = confirm
receipt_cards = confirm
receive_cards = confirm
resume_cards = resume
continue_cards = resume
resume_batch = resume
resume_card_batch = resume
read_cards = read
read_batch = read
read_card_batch = read
