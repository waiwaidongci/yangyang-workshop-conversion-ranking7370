from service.domain import impressions, registrations, workshops

from tests.test_workshops import ASK, BOOK, OFFER, SECOND, TOUCH, DB


class RegistrationTest(DB):
    def test_last_touch_attribution_and_elapsed_time(self):
        impressions.record(self.db, {**TOUCH, "impression": "earlier", "as_of": "2026-12-01T01:00:00Z"})
        impressions.record(self.db, TOUCH)
        impressions.record(self.db, {**TOUCH, "impression": "future", "as_of": "2026-12-01T05:00:01Z"})
        result = registrations.confirm(self.db, BOOK)
        self.assertEqual((result["impression"], result["seats_after_booking"]), ("first-card", 59))
        evidence = registrations.attribution_evidence(self.db, BOOK)
        self.assertEqual(evidence["elapsed_seconds"], 3600)
        self.assertEqual(evidence["touch"]["workshop"], BOOK["workshop"])

    def test_old_and_cross_workshop_touches_do_not_get_credit(self):
        impressions.record(self.db, {**TOUCH, "as_of": "2026-11-29T04:59:59Z"})
        impressions.record(self.db, {**TOUCH, "impression": "other-offer", "workshop": SECOND["workshop"]})
        result = registrations.confirm(self.db, BOOK)
        self.assertEqual(result["attribution"], "direct-booking")
        self.assertIsNone(registrations.attribution_evidence(self.db, BOOK)["touch"])

    def test_boundary_attribution_is_inclusive(self):
        impressions.record(self.db, {**TOUCH, "as_of": "2026-11-29T05:00:00Z"})
        result = registrations.confirm(self.db, BOOK)
        self.assertEqual(result["impression"], TOUCH["impression"])
        self.assertEqual(registrations.attribution_evidence(self.db, BOOK)["elapsed_seconds"], 172800)

    def test_booking_retry_and_duplicate_different_booking(self):
        self.assertTrue(registrations.confirm(self.db, BOOK)["booked"])
        self.assertFalse(registrations.confirm(self.db, BOOK)["booked"])
        with self.assertRaisesRegex(ValueError, "active"):
            registrations.confirm(self.db, {**BOOK, "booking": "copy"})
        with self.assertRaisesRegex(ValueError, "conflicting"):
            registrations.confirm(self.db, {**BOOK, "accessible": True})
        self.assertEqual(workshops.show(self.db, OFFER)["reserved"], 1)

    def test_cancellation_restores_capacity_and_as_of_agenda(self):
        registrations.confirm(self.db, BOOK)
        cancelled = {**BOOK, "cancelled_at": "2026-12-01T06:00:00Z"}
        self.assertTrue(registrations.cancel(self.db, cancelled)["changed"])
        self.assertFalse(registrations.cancel(self.db, cancelled)["changed"])
        self.assertEqual(workshops.show(self.db, OFFER)["reserved"], 0)
        prior = registrations.agenda(self.db, {**ASK, "as_of": BOOK["completed_at"]})
        now = registrations.agenda(self.db, {**ASK, "as_of": cancelled["cancelled_at"]})
        self.assertEqual(prior["active"][0]["state"], "confirmed")
        self.assertEqual(now["active"], [])
        self.assertEqual(registrations.confirm(self.db, {**BOOK, "booking": "rebook"})["state"], "confirmed")

    def test_funnel_withholds_young_negative_and_excludes_cancelled_success(self):
        impressions.record(self.db, TOUCH)
        registrations.confirm(self.db, BOOK)
        self.assertEqual(registrations.funnel(self.db, {**OFFER, **ASK})["channels"], {})
        first = registrations.funnel(self.db, {**OFFER, "as_of": "2026-12-03T04:00:00Z"})
        self.assertEqual(first["channels"]["web"], {"matured": 1, "converted": 1, "rate": 1.0})
        registrations.cancel(self.db, {**BOOK, "cancelled_at": "2026-12-03T05:00:00Z"})
        next_snapshot = registrations.funnel(self.db, {**OFFER, "as_of": "2026-12-03T06:00:00Z"})
        self.assertEqual(next_snapshot["channels"]["web"]["converted"], 0)
