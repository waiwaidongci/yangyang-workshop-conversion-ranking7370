import unittest

from service.domain import impressions, paging, registrations, workshops

from tests.test_workshops import ASK, BOOK, OFFER, SECOND, TOUCH, DB


SPARE = {**OFFER, "workshop": "paper-fold", "title": "折纸体验", "duration": 60, "capacity": 10}
THIRD = {**OFFER, "workshop": "tool-shop", "title": "工具修补", "duration": 30, "capacity": 10}
FOURTH = {**OFFER, "workshop": "weave-lab", "title": "编织练习", "topic": "weaving", "duration": 90,
          "capacity": 10, "accessible": False}


class CardBatchTest(DB):
    def setUp(self):
        super().setUp()
        workshops.publish(self.db, SPARE)
        workshops.publish(self.db, THIRD)
        workshops.publish(self.db, FOURTH)

    def issue(self, **extra):
        return paging.issue(self.db, {**ASK, "list_id": "desk", "limit": 4, **extra})

    def test_issue_does_not_record_exposure_until_receipt(self):
        state = self.issue()
        self.assertEqual(state["mode"], "catalogue-prior")
        self.assertEqual(len(state["cards"]), 4)
        self.assertEqual(impressions.visitor_history(self.db, ASK)["impressions"], [])
        received = paging.confirm(self.db, {"list_id": "desk", "cards": [{"position": 1}],
                                            "received_at": "2026-12-01T04:10:00Z"})
        self.assertEqual(received["recorded"], 1)
        touch = impressions.lookup(self.db, {"impression": received["received_cards"][0]})
        self.assertEqual(touch["offered_at"], "2026-12-01T04:10:00Z")
        self.assertEqual(touch["context"]["as_of"], ASK["as_of"])
        self.assertFalse(paging.confirm(self.db, {"list_id": "desk", "cards": [{"position": 1}]})["recorded"])
        self.assertEqual(len(impressions.visitor_history(self.db, ASK)["impressions"]), 1)

    def test_repeated_issue_returns_the_same_batch(self):
        first = self.issue()
        again = self.issue()
        self.assertFalse(again["created"])
        self.assertEqual(first["positions"], again["positions"])
        with self.assertRaisesRegex(ValueError, "different context"):
            paging.issue(self.db, {**ASK, "list_id": "desk", "limit": 2})
        with self.assertRaisesRegex(ValueError, "cannot precede"):
            paging.issue(self.db, {**ASK, "list_id": "desk", "limit": 4, "as_of": "2026-12-01T03:00:00Z"})
        later = paging.issue(self.db, {**ASK, "list_id": "desk", "limit": 4,
                                       "as_of": "2026-12-01T05:00:00Z"})
        self.assertEqual(later["version"], 1)
        self.assertIn("versions", later)

    def test_receipt_keeps_position_even_when_workshop_full(self):
        state = self.issue()
        first = state["cards"][0]["workshop"]
        paging.confirm(self.db, {"list_id": "desk", "cards": [{"position": 1}]})
        workshops.publish(self.db, {**OFFER, "workshop": first, "capacity": 1, "revision": 2})
        workshops.reserve(self.db, first, ASK["as_of"])
        resumed = paging.resume(self.db, {"list_id": "desk", "as_of": "2026-12-01T05:00:00Z"})
        self.assertEqual(resumed["version"], 1)
        card = next(item for item in resumed["cards"] if item["position"] == 1)
        self.assertTrue(card["retained"])
        self.assertEqual(card["workshop"], first)
        self.assertEqual(card["block_reason"], "full")

    def test_unacknowledged_full_card_is_refilled_at_its_position(self):
        state = self.issue()
        positions = [item["workshop"] for item in state["cards"]]
        victim = positions[2]
        workshops.set_state(self.db, {**OFFER, "workshop": victim, "state": "paused"})
        resumed = paging.resume(self.db, {"list_id": "desk", "as_of": "2026-12-01T05:00:00Z"})
        self.assertEqual(resumed["version"], 2)
        self.assertEqual([entry["position"] for entry in resumed["dropped"]], [3])
        self.assertEqual([entry["position"] for entry in resumed["refilled"]], [3])
        filled = next(item for item in resumed["cards"] if item["position"] == 3)
        self.assertNotEqual(filled["workshop"], victim)
        self.assertNotIn(filled["workshop"], positions)
        self.assertTrue(filled["refilled"])
        self.assertEqual(len(resumed["cards"]), 4)
        self.assertEqual([item["position"] for item in resumed["cards"]], [1, 2, 3, 4])

    def test_late_receipt_records_exposure_without_retaking_position(self):
        state = self.issue()
        victim = state["cards"][2]["card"]
        workshops.set_state(self.db, {**OFFER, "workshop": state["cards"][2]["workshop"], "state": "paused"})
        resumed = paging.resume(self.db, {"list_id": "desk", "as_of": "2026-12-01T05:00:00Z"})
        late = paging.confirm(self.db, {"list_id": "desk", "cards": [{"card": victim}],
                                        "received_at": "2026-12-01T06:00:00Z"})
        self.assertEqual(late["recorded"], 1)
        self.assertEqual(late["received_cards"], [victim])
        after = paging.resume(self.db, {"list_id": "desk", "as_of": "2026-12-01T07:00:00Z"})
        self.assertEqual(after["version"], 2)
        self.assertNotIn(victim, [item["card"] for item in after["cards"]])
        self.assertEqual(after["positions"][after["cards"][2]["card"]], 3)
        old = paging.read(self.db, {"list_id": "desk", "version": 1})
        self.assertIn(victim, [item["card"] for item in old["cards"]])
        self.assertIn(victim, old["positions"])

    def test_booking_attributes_only_received_cards(self):
        state = self.issue()
        card = state["cards"][0]["card"]
        touch = {**TOUCH, "workshop": state["cards"][0]["workshop"]}
        direct = registrations.confirm(self.db, {**BOOK, "booking": "direct-booking",
                                                 "workshop": "tool-shop"})
        self.assertIsNone(direct["impression"])
        paging.confirm(self.db, {"list_id": "desk", "cards": [{"card": card}],
                                 "received_at": "2026-12-01T04:30:00Z"})
        booking = registrations.confirm(self.db, {**BOOK, "booking": "card-booking",
                                                  "workshop": touch["workshop"]})
        self.assertEqual(booking["impression"], card)
        evidence = registrations.attribution_evidence(self.db, {"booking": "card-booking"})
        self.assertEqual(evidence["elapsed_seconds"], 1800)

    def test_receipt_before_resume_retains_and_nothing_else_moves(self):
        state = self.issue()
        card = state["cards"][1]["card"]
        paging.confirm(self.db, {"list_id": "desk", "cards": [{"card": card}]})
        resumed = paging.resume(self.db, {"list_id": "desk", "as_of": "2026-12-01T05:00:00Z"})
        self.assertEqual(resumed["version"], 1)
        self.assertEqual(resumed["retained"], [card])
        self.assertEqual(resumed["retained_positions"], [2])


class CardBatchConcurrency(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from service.application import Application
        from service.domain import workflow
        from tests.test_workshops import OFFER, SECOND

        spare = {**OFFER, "workshop": "paper-fold", "title": "折纸体验", "duration": 60}
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "cards.sqlite3"
        self.app = Application(self.path, workflow.configure, workflow.ACTIONS)
        for order in (OFFER, SECOND, spare):
            self.app.dispatch("publish-workshop", order)
        self.batch = self.app.dispatch("issue-cards", {**ASK, "list_id": "desk", "limit": 2})[0]
        self.victim = self.batch["cards"][1]

    def test_receipt_committed_first_keeps_the_original_card(self):
        self.app.dispatch("receive-cards", {"list_id": "desk", "cards": [{"position": 2}]})
        self.app.dispatch("set-workshop-state", {"workshop": self.victim["workshop"], "state": "paused"})
        resumed = self.app.dispatch("resume-cards", {"list_id": "desk", "as_of": "2026-12-01T05:00:00Z"})[0]
        self.assertEqual(resumed["version"], 1)
        self.assertEqual(resumed["retained_positions"], [2])

    def test_refill_committed_first_wins_even_when_receipt_is_retried(self):
        self.app.dispatch("set-workshop-state", {"workshop": self.victim["workshop"], "state": "paused"})
        resumed = self.app.dispatch("resume-cards", {"list_id": "desk", "as_of": "2026-12-01T05:00:00Z"})[0]
        self.assertEqual(resumed["version"], 2)
        late = self.app.dispatch("receive-cards", {"list_id": "desk",
                                                   "cards": [{"card": self.victim["card"]}]})[0]
        self.assertEqual(late["recorded"], 1)
        again = self.app.dispatch("receive-cards", {"list_id": "desk",
                                                    "cards": [{"card": self.victim["card"]}]})[0]
        self.assertEqual(again["already"], 1)
        latest = self.app.dispatch("card-batch", {"list_id": "desk"})[0]
        self.assertNotIn(self.victim["card"], [card["card"] for card in latest["cards"]])
