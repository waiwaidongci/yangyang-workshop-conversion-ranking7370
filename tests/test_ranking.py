from service.domain import impressions, ranking, training, workshops

from tests.test_training import TRAIN
from tests.test_workshops import ASK, OFFER, SECOND, TOUCH, DB


RELEASE = {"revision": 1, "version": 1, "effective_at": "2026-12-15T03:00:00Z"}
FUTURE = {**ASK, "as_of": "2026-12-15T05:00:00Z"}


class RankTest(DB):
    def activate(self):
        self.import_history()
        training.train(self.db, TRAIN)
        return ranking.publish(self.db, RELEASE)

    def test_prior_is_deterministic_and_region_scoped(self):
        output = ranking.rank(self.db, ASK)
        self.assertEqual(output["mode"], "catalogue-prior")
        self.assertEqual([item["workshop"] for item in output["cards"]], [OFFER["workshop"], SECOND["workshop"]])
        self.assertEqual(ranking.rank(self.db, {**ASK, "district": "other"})["cards"], [])

    def test_activation_as_of_and_fallback_revision(self):
        self.activate()
        self.assertIsNone(ranking.rank(self.db, ASK)["model_version"])
        live = ranking.rank(self.db, FUTURE)
        self.assertEqual((live["model_version"], live["mode"]), (1, "conversion-model"))
        self.assertGreater(live["cards"][0]["predicted_completion"], live["cards"][1]["predicted_completion"])
        rollback = {"revision": 2, "version": None, "effective_at": "2026-12-16T00:00:00Z"}
        ranking.publish(self.db, rollback)
        self.assertIsNone(ranking.status(self.db, {"as_of": rollback["effective_at"]})["active_version"])
        self.assertEqual(ranking.rank(self.db, FUTURE)["model_version"], 1)

    def test_model_publication_requires_gate_and_consecutive_release(self):
        self.import_history()
        training.train(self.db, TRAIN)
        self.assertTrue(ranking.assess(self.db, TRAIN)["eligible"])
        with self.assertRaisesRegex(ValueError, "predates"):
            ranking.publish(self.db, {**RELEASE, "effective_at": ASK["as_of"]})
        with self.assertRaisesRegex(ValueError, "consecutive"):
            ranking.publish(self.db, {**RELEASE, "revision": 2})
        self.assertTrue(ranking.publish(self.db, RELEASE)["created"])
        self.assertFalse(ranking.publish(self.db, RELEASE)["created"])
        with self.assertRaisesRegex(ValueError, "advance"):
            ranking.publish(self.db, {**RELEASE, "revision": 2})

    def test_availability_beats_probability(self):
        self.activate()
        workshops.set_state(self.db, {**OFFER, "state": "paused"})
        standard = ranking.rank(self.db, FUTURE)
        accessible = ranking.rank(self.db, {**FUTURE, "accessible": True})
        self.assertEqual([row["workshop"] for row in standard["cards"]], [SECOND["workshop"]])
        self.assertEqual(accessible["eligible"], 0)

    def test_rank_and_log_persists_model_version_and_second_call_is_identical(self):
        self.activate()
        request = {**FUTURE, "list_id": "frontdesk", "limit": 1}
        result = ranking.impressions_for_page(self.db, request)
        self.assertEqual(result["cards"][0]["impression"], "frontdesk-1")
        self.assertEqual(ranking.impressions_for_page(self.db, request), result)
        captured = impressions.lookup(self.db, {"impression": "frontdesk-1"})
        self.assertEqual(captured["model_version"], 1)
        self.assertEqual(captured["features"], result["cards"][0]["features"])
        with self.assertRaisesRegex(ValueError, "different context or slate"):
            ranking.impressions_for_page(self.db, {**request, "limit": 2})

    def test_page_rejects_preexisting_impressions_and_long_ids(self):
        impressions.record(self.db, {**TOUCH, "impression": "assigned-1"})
        for code, reason in (("assigned", "already in use"), ("x" * 61, "limited")):
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, reason):
                ranking.impressions_for_page(self.db, {**ASK, "list_id": code})
