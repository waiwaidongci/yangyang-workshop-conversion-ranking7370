"""Publish validated conversion models and rank the current eligible catalogue."""

from . import impressions, training, workshops


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS workshop_model_releases(
            revision INTEGER PRIMARY KEY,
            version INTEGER REFERENCES workshop_cvr_models(version),
            effective_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS workshop_observed_pages(
            list_id TEXT PRIMARY KEY, context TEXT NOT NULL, slate TEXT NOT NULL
        )
    """)


def publication(db, as_of):
    return db.execute("""
        SELECT * FROM workshop_model_releases WHERE effective_at<=?
        ORDER BY effective_at DESC,revision DESC LIMIT 1
    """, (as_of,)).fetchone()


def approval(model):
    metrics = model["metrics"]
    return metrics["holdout_log_loss"] <= metrics["baseline_log_loss"]


def publish(db, data):
    revision = workshops.integer(data.get("revision"), "revision")
    version = data.get("version")
    at = data.get("effective_at")
    workshops.time(at, "effective_at")
    if version is not None:
        model = training.get(db, workshops.integer(version, "version"))
        if at < model["as_of"]:
            raise ValueError("model release predates training cutoff")
        if not approval(model):
            raise ValueError("model did not meet baseline holdout log loss")
    result = {"revision": revision, "version": version, "effective_at": at}
    existing = db.execute("SELECT * FROM workshop_model_releases WHERE revision=?", (revision,)).fetchone()
    if existing:
        if dict(existing) == result:
            return {**result, "created": False}
        raise ValueError("release revision already has different values")
    latest = db.execute("SELECT * FROM workshop_model_releases ORDER BY revision DESC LIMIT 1").fetchone()
    if revision != (latest["revision"] if latest else 0) + 1:
        raise ValueError("release revisions must be consecutive")
    if latest and at <= latest["effective_at"]:
        raise ValueError("release effective_at must advance")
    db.execute("INSERT INTO workshop_model_releases VALUES(?, ?, ?)", (revision, version, at))
    return {**result, "created": True}


def live_model(db, as_of):
    release = publication(db, as_of)
    if not release or release["version"] is None:
        return release, None
    return release, training.get(db, release["version"])


def rank(db, data):
    ctx = impressions.request(data)
    limit = workshops.integer(data.get("limit", 10), "limit", 1, 50)
    release, model = live_model(db, ctx["as_of"])
    ranked = []
    for item in workshops.find(db, ctx["district"]):
        if workshops.block(item, ctx["as_of"], ctx["accessible"]):
            continue
        features = impressions.vector(item, ctx)
        if model:
            score = training.probability(model["weights"], features)
        else:
            topic, skill, time, _, _ = features
            score = (5 + 3 * topic + 2 * skill + time) / 20
        ranked.append((score, item, features))
    ranked.sort(key=lambda value: (-value[0], value[1]["deadline"], value[1]["workshop"]))
    cards = [
        {"workshop": item["workshop"], "title": item["title"], "position": position,
         "predicted_completion": round(score, 8), "available": item["capacity"] - item["reserved"],
         "features": dict(zip(impressions.FEATURES, features))}
        for position, (score, item, features) in enumerate(ranked[:limit], 1)
    ]
    return {"mode": "conversion-model" if model else "catalogue-prior",
            "model_version": model["version"] if model else None, "cards": cards,
            "eligible": len(ranked), "release_revision": release["revision"] if release else None}


def impressions_for_page(db, data):
    list_id = workshops.key(data.get("list_id"), "list_id")
    if len(list_id) > 60:
        raise ValueError("list_id is limited to 60 characters")
    ordered = rank(db, data)
    context = impressions.encoded({**impressions.request(data), "limit": data.get("limit", 10)})
    slate = impressions.encoded(ordered)
    previous = db.execute("SELECT * FROM workshop_observed_pages WHERE list_id=?", (list_id,)).fetchone()
    if previous and (previous["context"], previous["slate"]) != (context, slate):
        raise ValueError("list identity already recorded for a different context or slate")
    for card in ordered["cards"]:
        code = f"{list_id}-{card['position']}"
        record = impressions.record(db, {**data, "workshop": card["workshop"], "impression": code},
                                    model_version=ordered["model_version"])
        if not record["recorded"] and not previous:
            raise ValueError("generated impression identity is already in use")
        card["impression"] = code
    if not previous:
        db.execute("INSERT INTO workshop_observed_pages VALUES(?, ?, ?)", (list_id, context, slate))
    return ordered


def status(db, data):
    at = data.get("as_of")
    workshops.time(at, "as_of")
    release, model = live_model(db, at)
    deployments = db.execute("""
        SELECT * FROM workshop_model_releases ORDER BY revision DESC LIMIT 20
    """).fetchall()
    return {
        "as_of": at,
        "active_version": model["version"] if model else None,
        "release_revision": release["revision"] if release else None,
        "releases": [dict(item) for item in deployments],
    }


def assess(db, data):
    model = training.read(db, data)
    metrics = model["metrics"]
    return {
        "version": model["version"],
        "eligible": approval(model),
        "holdout_log_loss": metrics["holdout_log_loss"],
        "baseline_log_loss": metrics["baseline_log_loss"],
        "holdout_auc": metrics["holdout_auc"],
        "holdout_rows": metrics["test_rows"],
    }
