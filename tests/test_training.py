from service.domain import impressions, registrations, training, workflow

from tests.test_workshops import BOOK, TOUCH, DB, history


TRAIN = {"version": 1, "as_of": "2026-12-15T00:00:00Z"}


class TrainingTest(DB):
    def test_fit_improves_chronological_holdout_and_persists_model(self):
        self.import_history()
        result = training.train(self.db, TRAIN)
        metrics = result["metrics"]
        self.assertEqual((metrics["train_rows"], metrics["test_rows"], metrics["matured_rows"]), (18, 6, 24))
        self.assertEqual(metrics["train_last_allowed"], "2026-11-22T00:00:00Z")
        self.assertLess(metrics["holdout_log_loss"], metrics["baseline_log_loss"])
        self.assertEqual(metrics["holdout_auc"], 1)
        self.assertEqual(training.read(self.db, TRAIN)["weights"], result["weights"])

    def test_prediction_math_is_stable_with_large_margins(self):
        for weights, score in (([1e6, 0], 1), ([-1e6, 0], 0), ([0, 0], .5)):
            with self.subTest(weights=weights):
                self.assertEqual(training.probability(weights, (1,)), score)
        self.assertAlmostEqual(training.cross_entropy(1, .5), .69314718056)

    def test_small_population_and_unbalanced_segments_do_not_train(self):
        with self.assertRaisesRegex(ValueError, "sixteen"):
            training.train(self.db, TRAIN)
        raw = [row for row in history() if row["type"] == "impression"]
        workflow.import_history(self.db, {"records": raw})
        self.assertEqual(training.population(self.db, TRAIN)["negative"], 24)
        with self.assertRaisesRegex(ValueError, "mixed"):
            training.train(self.db, TRAIN)
        self.assertEqual(training.model_history(self.db, {})["versions"], [])

    def test_new_version_requires_new_cutoff_and_keeps_old_snapshot(self):
        self.import_history()
        prior = training.train(self.db, TRAIN)
        self.assertFalse(training.train(self.db, TRAIN)["created"])
        for data, reason in (({**TRAIN, "version": 2}, "advance"), ({**TRAIN, "version": 3}, "consecutive"),
                             ({**TRAIN, "as_of": "2026-12-16T00:00:00Z"}, "different")):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, reason):
                training.train(self.db, data)
        second = training.train(self.db, {"version": 2, "as_of": "2026-12-16T00:00:00Z"})
        self.assertEqual([row["version"] for row in training.model_history(self.db, {})["versions"]], [2, 1])
        self.assertEqual(prior["weights"], second["weights"])

    def test_examples_reflect_cancellation_as_of_and_maturation_cutoff(self):
        impressions.record(self.db, TOUCH)
        registrations.confirm(self.db, BOOK)
        registrations.cancel(self.db, {**BOOK, "cancelled_at": "2026-12-04T04:00:00Z"})
        checks = [("2026-12-03T03:59:59Z", []), ("2026-12-03T04:00:00Z", [1]),
                  ("2026-12-04T04:00:00Z", [0])]
        for as_of, labels in checks:
            with self.subTest(as_of=as_of):
                self.assertEqual([row.label for row in training.examples(self.db, as_of)], labels)

    def test_history_import_retries_identical_rows_and_reports_bad_record(self):
        self.assertEqual(self.import_history(), {"processed": 36, "inserted_or_changed": 36})
        self.assertEqual(self.import_history(), {"processed": 36, "inserted_or_changed": 0})
        bad = {"type": "registration", "data": {**BOOK, "workshop": "missing"}}
        with self.assertRaisesRegex(ValueError, "historical record 0.*unknown"):
            workflow.import_history(self.db, {"records": [bad]})
