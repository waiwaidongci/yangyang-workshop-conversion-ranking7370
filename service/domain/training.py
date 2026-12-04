"""Train a logistic conversion model with a chronological holdout and label embargo."""

from dataclasses import dataclass
from math import exp, log
import json

from . import impressions, registrations, workshops


@dataclass(frozen=True)
class Example:
    impression: str
    offered_at: str
    features: tuple[int, ...]
    label: int


def probability(weights, features):
    value = weights[0] + sum(w * x for w, x in zip(weights[1:], features))
    if value >= 0:
        return 1 / (1 + exp(-value))
    odds = exp(value)
    return odds / (1 + odds)


def cross_entropy(label, probability):
    p = min(1 - 1e-12, max(1e-12, probability))
    return -log(p if label else 1 - p)


def fit(examples):
    weights = [0.] * (1 + len(impressions.FEATURES))
    for _ in range(320):
        gradient = [0.] * len(weights)
        for item in examples:
            error = probability(weights, item.features) - item.label
            for index, feature in enumerate((1, *item.features)):
                gradient[index] += error * feature
        weights = [
            weight - .45 * (change / len(examples) + (.015 * weight if index else 0))
            for index, (weight, change) in enumerate(zip(weights, gradient))
        ]
    return weights


def examples(db, as_of):
    cutoff = registrations.shift(as_of, -registrations.WINDOW)
    outcomes = registrations.outcome_index(db, as_of)
    return [
        Example(row["impression"], row["offered_at"], tuple(json.loads(row["features"])),
                int(row["impression"] in outcomes))
        for row in impressions.window(db, cutoff)
    ]


def has_classes(rows):
    return {item.label for item in rows} == {0, 1}


def evaluate(db, as_of):
    mature = examples(db, as_of)
    if len(mature) < 16:
        raise ValueError("at least sixteen matured impressions are required")
    pivot = mature[len(mature) * 3 // 4].offered_at
    earliest_holdout = registrations.shift(pivot, -registrations.WINDOW)
    training = [item for item in examples(db, pivot) if item.offered_at <= earliest_holdout]
    holdout = [item for item in mature if item.offered_at >= pivot]
    if len(training) < 8 or len(holdout) < 4 or not has_classes(training) or not has_classes(holdout):
        raise ValueError("chronological segments need mixed outcomes and a 48-hour label embargo")
    weights = fit(training)
    baseline = sum(row.label for row in training) / len(training)
    predictions = [probability(weights, item.features) for item in holdout]
    positive_scores = [score for score, row in zip(predictions, holdout) if row.label]
    negative_scores = [score for score, row in zip(predictions, holdout) if not row.label]
    auc_sum = sum((positive > negative) + .5 * (positive == negative)
                  for positive in positive_scores for negative in negative_scores)
    metrics = {
        "train_rows": len(training),
        "test_rows": len(holdout),
        "matured_rows": len(mature),
        "positive_training": sum(row.label for row in training),
        "positive_holdout": sum(row.label for row in holdout),
        "baseline_log_loss": round(sum(cross_entropy(row.label, baseline) for row in holdout) / len(holdout), 8),
        "holdout_log_loss": round(sum(
            cross_entropy(row.label, score) for row, score in zip(holdout, predictions)
        ) / len(holdout), 8),
        "holdout_auc": round(auc_sum / (len(positive_scores) * len(negative_scores)), 8),
        "holdout_start": pivot,
        "train_last_allowed": earliest_holdout,
        "train_last_impression_at": training[-1].offered_at,
    }
    return {"weights": [round(w, 12) for w in weights], "features": list(impressions.FEATURES),
            "metrics": metrics, "as_of": as_of}


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS workshop_cvr_models(
            version INTEGER PRIMARY KEY, as_of TEXT NOT NULL, payload TEXT NOT NULL
        )
    """)


def get(db, version):
    row = db.execute("SELECT payload FROM workshop_cvr_models WHERE version=?", (version,)).fetchone()
    if not row:
        raise ValueError("unknown conversion model")
    return json.loads(row["payload"])


def read(db, data):
    return get(db, workshops.integer(data.get("version"), "version"))


def train(db, data):
    revision = workshops.integer(data.get("version"), "version")
    at = data.get("as_of")
    workshops.time(at, "as_of")
    row = db.execute("SELECT MAX(version) AS latest FROM workshop_cvr_models").fetchone()
    latest = row["latest"] or 0
    if revision <= latest:
        before = get(db, revision)
        if before["as_of"] == at:
            return {**before, "created": False}
        raise ValueError("model version already trained at a different cutoff")
    if revision != latest + 1:
        raise ValueError("model versions must be consecutive")
    if latest and at <= get(db, latest)["as_of"]:
        raise ValueError("training cutoff must advance")
    result = {"version": revision, **evaluate(db, at)}
    db.execute("INSERT INTO workshop_cvr_models VALUES(?, ?, ?)", (revision, at, impressions.encoded(result)))
    return {**result, "created": True}


def model_history(db, data):
    limit = workshops.integer(data.get("limit", 10), "limit", 1, 100)
    rows = db.execute("SELECT payload FROM workshop_cvr_models ORDER BY version DESC LIMIT ?", (limit,))
    return {"versions": [{"version": item["version"], "as_of": item["as_of"], "metrics": item["metrics"]}
                         for item in (json.loads(row["payload"]) for row in rows)]}


def population(db, data):
    at = data.get("as_of")
    workshops.time(at, "as_of")
    mature = examples(db, at)
    successes = sum(row.label for row in mature)
    return {"as_of": at, "matured": len(mature), "confirmed": successes,
            "negative": len(mature) - successes,
            "positive_share": round(successes / len(mature), 8) if mature else None}
