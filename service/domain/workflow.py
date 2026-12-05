"""Public actions for the conversion service."""

from . import impressions, paging, ranking, registrations, training, workshops


def configure(db):
    for unit in (workshops, impressions, paging, registrations, training, ranking):
        unit.configure(db)


def import_history(db, data):
    records = data.get("records")
    if not isinstance(records, list) or not 1 <= len(records) <= 500:
        raise ValueError("records must contain 1–500 historical actions")
    entries = {"impression": impressions.record, "registration": registrations.confirm,
               "cancellation": registrations.cancel}
    accepted = []
    for position, entry in enumerate(records):
        if not isinstance(entry, dict) or not isinstance(entry.get("data"), dict):
            raise ValueError(f"invalid historical record at {position}")
        action = entries.get(entry.get("type"))
        if action is None:
            raise ValueError(f"unknown historical record type at {position}")
        try:
            result = action(db, entry["data"])
        except ValueError as exc:
            raise ValueError(f"historical record {position}: {exc}") from exc
        accepted.append(result.get("recorded") or result.get("booked") or result.get("changed") or False)
    return {"processed": len(records), "inserted_or_changed": sum(accepted)}


ACTIONS = {
    "publish-workshop": workshops.publish,
    "workshop": workshops.show,
    "set-workshop-state": workshops.set_state,
    "workshop-availability": workshops.availability,
    "record-impression": impressions.record,
    "impression": impressions.lookup,
    "visitor-impressions": impressions.visitor_history,
    "impression-features": impressions.feature_shift,
    "confirm-registration": registrations.confirm,
    "registration": registrations.read,
    "cancel-registration": registrations.cancel,
    "registration-agenda": registrations.agenda,
    "attribution-evidence": registrations.attribution_evidence,
    "conversion-funnel": registrations.funnel,
    "train-cvr": training.train,
    "training-population": training.population,
    "model-history": training.model_history,
    "conversion-model": training.read,
    "assess-model": ranking.assess,
    "release-model": ranking.publish,
    "model-status": ranking.status,
    "rank-workshops": ranking.rank,
    "rank-and-log": ranking.impressions_for_page,
    "issue-cards": paging.issue,
    "open-card-batch": paging.issue,
    "receive-cards": paging.confirm,
    "card-receipt": paging.confirm,
    "acknowledge-cards": paging.confirm,
    "resume-cards": paging.resume,
    "next-card-batch": paging.resume,
    "card-batch": paging.read,
    "read-card-batch": paging.read,
    "import-history": import_history,
}
