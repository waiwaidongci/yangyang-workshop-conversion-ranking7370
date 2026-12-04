from service.domain import impressions, workshops

from tests.test_workshops import ASK, OFFER, SECOND, TOUCH, DB


class ImpressionTest(DB):
    def test_context_weight_uses_live_first_capture_then_immutable_snapshot(self):
        start = impressions.record(self.db, TOUCH)
        self.assertEqual(start["features"], dict(zip(impressions.FEATURES, (1, 1, 1, 0, 0))))
        workshops.publish(self.db, {**OFFER, "revision": 2, "topic": "tools", "capacity": 3})
        replay = impressions.record(self.db, TOUCH)
        self.assertEqual(replay["features"], start["features"])
        self.assertFalse(replay["recorded"])
        new = impressions.record(self.db, {**TOUCH, "impression": "after-update"})
        self.assertEqual((new["features"]["same_topic"], new["features"]["few_seats"]), (0, 1))

    def test_identity_conflict_in_any_context_attribute(self):
        impressions.record(self.db, TOUCH)
        for extra in ({"channel": "desk"}, {"visitor": "guest-2"}, {"workshop": SECOND["workshop"]},
                      {"as_of": "2026-12-01T04:01:00Z"}, {"beginner": False}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "conflicting"):
                impressions.record(self.db, {**TOUCH, **extra})

    def test_rejects_invalid_or_unavailable_new_impressions(self):
        for extra, reason in (({"district": "outside"}, "district"), ({"as_of": OFFER["deadline"]}, "closed"),
                              ({"channel": "fax"}, "channel"),
                              ({"workshop": SECOND["workshop"], "accessible": True}, "accessibility")):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, reason):
                impressions.record(self.db, {**TOUCH, **extra})
        self.assertEqual(impressions.visitor_history(self.db, ASK)["impressions"], [])

    def test_touch_ties_have_stable_id_order_and_time_filter(self):
        for code in ("a-card", "z-card", "m-card"):
            impressions.record(self.db, {**TOUCH, "impression": code})
        hit = impressions.eligible_touch(self.db, ASK["visitor"], OFFER["workshop"], ASK["as_of"], ASK["as_of"])
        self.assertEqual(hit["impression"], "z-card")
        self.assertIsNone(impressions.eligible_touch(self.db, ASK["visitor"], OFFER["workshop"],
                                                    "2026-12-01T04:00:01Z", OFFER["deadline"]))

    def test_drift_groups_inclusive_range_by_channel(self):
        impressions.record(self.db, TOUCH)
        impressions.record(self.db, {**TOUCH, "impression": "mobile-card", "channel": "mobile", "topic": "music"})
        output = impressions.feature_shift(self.db, {"from": ASK["as_of"], "through": ASK["as_of"]})
        self.assertEqual(output["total_impressions"], 2)
        rates = {k: v["feature_rates"]["same_topic"] for k, v in output["channels"].items()}
        self.assertEqual(rates, {"web": 1.0, "mobile": 0.0})

    def test_visitor_history_limits_latest_distinct_impressions(self):
        impressions.record(self.db, TOUCH)
        impressions.record(self.db, {**TOUCH, "impression": "later", "as_of": "2026-12-02T05:00:00Z"})
        rows = impressions.visitor_history(self.db, {**ASK, "limit": 1})["impressions"]
        self.assertEqual([item["impression"] for item in rows], ["later"])
