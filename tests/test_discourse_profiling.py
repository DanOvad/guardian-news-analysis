import csv
import tempfile
import unittest
from pathlib import Path

from scripts.discourse.discourse_profiling import (
    DISCOURSE_LABELS,
    evaluate_model,
    predict_articles,
    split_sentences,
    train_model,
)


class DiscourseProfilingTests(unittest.TestCase):
    def test_splits_sentences_and_rejects_empty_text(self) -> None:
        self.assertEqual(
            split_sentences("The council voted today. The measure takes effect Monday."),
            ["The council voted today.", "The measure takes effect Monday."],
        )
        with self.assertRaises(ValueError):
            split_sentences("  ")

    def test_training_and_prediction_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            training_path = directory / "training.csv"
            model_path = directory / "model.joblib"
            articles_path = directory / "articles.csv"
            output_path = directory / "predictions.csv"

            with training_path.open("w", encoding="utf-8", newline="") as file:
                writer = csv.DictWriter(
                    file,
                    fieldnames=[
                        "article_id",
                        "headline",
                        "sentence_index",
                        "sentence",
                        "label",
                        "is_speech",
                    ],
                )
                writer.writeheader()
                writer.writerows(
                    [
                        {
                            "article_id": "a",
                            "headline": "Council approves plan",
                            "sentence_index": 0,
                            "sentence": "The council approved the plan today.",
                            "label": "Main",
                            "is_speech": "false",
                        },
                        {
                            "article_id": "a",
                            "headline": "Council approves plan",
                            "sentence_index": 1,
                            "sentence": "The plan will take effect next week.",
                            "label": "Main_Consequence",
                            "is_speech": "false",
                        },
                        {
                            "article_id": "b",
                            "headline": "Mayor announces plan",
                            "sentence_index": 0,
                            "sentence": "The mayor announced the plan today.",
                            "label": "Main",
                            "is_speech": "true",
                        },
                        {
                            "article_id": "b",
                            "headline": "Mayor announces plan",
                            "sentence_index": 1,
                            "sentence": "The mayor said the plan starts Monday.",
                            "label": "Main_Consequence",
                            "is_speech": "true",
                        },
                    ]
                )
            with articles_path.open("w", encoding="utf-8", newline="") as file:
                writer = csv.DictWriter(
                    file, fieldnames=["article_id", "headline", "body_text"]
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "article_id": "c",
                        "headline": "Council approves plan",
                        "body_text": "The council approved the plan today. It starts next week.",
                    }
                )

            self.assertEqual(train_model(training_path, model_path), 4)
            self.assertEqual(predict_articles(model_path, articles_path, output_path), 2)
            self.assertIn("macro avg", evaluate_model(model_path, training_path))

            with output_path.open("r", encoding="utf-8-sig", newline="") as file:
                predictions = list(csv.DictReader(file))
            self.assertEqual([row["sentence_index"] for row in predictions], ["0", "1"])
            self.assertTrue(
                all(row["predicted_label"] in DISCOURSE_LABELS for row in predictions)
            )
            self.assertTrue(
                all(row["predicted_is_speech"] in {"true", "false"} for row in predictions)
            )

    def test_training_rejects_unknown_labels(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            training_path = Path(temporary_directory) / "training.csv"
            with training_path.open("w", encoding="utf-8", newline="") as file:
                writer = csv.DictWriter(
                    file,
                    fieldnames=[
                        "article_id",
                        "headline",
                        "sentence_index",
                        "sentence",
                        "label",
                    ],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "article_id": "a",
                        "headline": "News",
                        "sentence_index": 0,
                        "sentence": "A sentence.",
                        "label": "made_up",
                    }
                )

            with self.assertRaisesRegex(ValueError, "Unknown discourse label"):
                train_model(training_path, Path(temporary_directory) / "model.joblib")


if __name__ == "__main__":
    unittest.main()
