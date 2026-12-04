from datetime import datetime, timedelta
import sqlite3
import unittest

from service.domain import workshops, workflow


OFFER = {"workshop": "book-mending", "title": "旧书修补", "district": "canal", "topic": "paper",
         "beginner": True, "accessible": True, "duration": 45, "capacity": 60, "revision": 1,
         "deadline": "2026-12-20T00:00:00Z"}
SECOND = {**OFFER, "workshop": "loom-demo", "title": "织机体验", "topic": "weaving", "duration": 120,
          "accessible": False}
ASK = {"visitor": "guest-1", "topic": "paper", "district": "canal", "beginner": True,
       "as_of": "2026-12-01T04:00:00Z"}
TOUCH = {**ASK, "impression": "first-card", "workshop": OFFER["workshop"]}
BOOK = {"booking": "first-booking", "visitor": ASK["visitor"], "workshop": OFFER["workshop"],
        "completed_at": "2026-12-01T05:00:00Z"}


def stamp(dt):
    return dt.isoformat(timespec="seconds") + "Z"


def history():
    records = []
    for index in range(24):
        at = datetime(2026, 10, 1) + timedelta(days=3 * index)
        visitor = f"trainee-{index}"
        records.append({
            "type": "impression", "data": {
                **TOUCH, "visitor": visitor, "impression": f"touch-{index}", "as_of": stamp(at),
                "topic": "paper" if index % 2 == 0 else "music",
                "channel": "mobile" if index % 4 < 2 else "web",
            },
        })
        if index % 2 == 0:
            records.append({
                "type": "registration", "data": {
                    **BOOK, "booking": f"booking-{index}", "visitor": visitor,
                    "completed_at": stamp(at + timedelta(hours=2)),
                },
            })
    return records


class DB(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        workflow.configure(self.db)
        workshops.publish(self.db, OFFER)
        workshops.publish(self.db, SECOND)

    def import_history(self):
        return workflow.import_history(self.db, {"records": history()})


class WorkshopTest(DB):
    def test_publish_normalizes_title_and_requires_identical_retry(self):
        result = workshops.publish(self.db, {**OFFER, "title": "   旧书修补  "})
        self.assertEqual(result["title"], OFFER["title"])
        with self.assertRaisesRegex(ValueError, "different"):
            workshops.publish(self.db, {**OFFER, "title": "另一个名称"})

    def test_pause_and_revision_keep_seats_and_operational_status(self):
        workshops.reserve(self.db, OFFER["workshop"], ASK["as_of"])
        workshops.set_state(self.db, {**OFFER, "state": "paused"})
        updated = workshops.publish(self.db, {**OFFER, "revision": 2, "duration": 50})
        self.assertEqual((updated["reserved"], updated["state"], updated["duration"]), (1, "paused", 50))
        with self.assertRaisesRegex(ValueError, "consecutive"):
            workshops.publish(self.db, {**OFFER, "revision": 4})

    def test_capacity_cannot_be_revised_below_bookings(self):
        for _ in range(2):
            workshops.reserve(self.db, OFFER["workshop"], ASK["as_of"])
        with self.assertRaisesRegex(ValueError, "reserved"):
            workshops.publish(self.db, {**OFFER, "revision": 2, "capacity": 1})
        self.assertEqual(workshops.show(self.db, OFFER)["available"], 58)

    def test_cutoff_and_inaccessible_offering_are_excluded(self):
        report = workshops.availability(self.db, {**ASK, "accessible": True})
        self.assertEqual(report["open_count"], 1)
        self.assertEqual(report["workshops"][1]["block_reason"], "accessibility-required")
        closed = workshops.availability(self.db, {**ASK, "as_of": OFFER["deadline"]})
        self.assertTrue(all(row["block_reason"] == "registration-closed" for row in closed["workshops"]))

    def test_full_workshop_refuses_capacity_and_release_reopens(self):
        workshops.publish(self.db, {**OFFER, "revision": 2, "capacity": 1})
        self.assertEqual(workshops.reserve(self.db, OFFER["workshop"], ASK["as_of"]), 0)
        with self.assertRaisesRegex(ValueError, "full"):
            workshops.reserve(self.db, OFFER["workshop"], ASK["as_of"])
        self.assertEqual(workshops.release(self.db, OFFER["workshop"]), 1)
        with self.assertRaisesRegex(ValueError, "no reserved"):
            workshops.release(self.db, OFFER["workshop"])

    def test_schema_rejects_wrong_types_and_noncanonical_time(self):
        bad_values = {"capacity": True, "title": "  ", "district": "Canal", "duration": 14,
                      "beginner": 1, "deadline": "2026-12-2T00:00:00Z"}
        for name, value in bad_values.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                workshops.normalized({**OFFER, name: value})
