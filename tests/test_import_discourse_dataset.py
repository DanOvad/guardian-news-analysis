import csv
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.discourse.import_discourse_dataset import convert_split


class ImportDiscourseDatasetTests(unittest.TestCase):
    def test_converts_sentence_ids_and_separate_speech_annotations(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            archive_path = Path(temporary_directory) / "train.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(
                    "train/article.txt",
                    "H Example headline\n\nS2 Second sentence.\n\nS1 First sentence.\n",
                )
                archive.writestr(
                    "train/article.ann",
                    "T1\tMain_Consequence 0 16\tS2\n"
                    "T2\tMain 0 15\tS1\n"
                    "T3\tSpeech 0 15\tS1\n"
                    "R1\tSomeRelation Arg1:T1 Arg2:T2\n",
                )

            rows = convert_split(archive_path)

            self.assertEqual(
                [(row["sentence_index"], row["sentence"], row["label"]) for row in rows],
                [
                    (0, "First sentence.", "Main"),
                    (1, "Second sentence.", "Main_Consequence"),
                ],
            )
            self.assertEqual([row["is_speech"] for row in rows], ["true", "false"])
            self.assertEqual(rows[0]["headline"], "Example headline")

    def test_rejects_missing_sentence_labels(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            archive_path = Path(temporary_directory) / "train.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("article.txt", "H Headline\nS1 First sentence.\nS2 Second sentence.\n")
                archive.writestr("article.ann", "T1\tMain 0 15\tS1\n")

            with self.assertRaisesRegex(ValueError, "Annotation coverage mismatch"):
                convert_split(archive_path)


if __name__ == "__main__":
    unittest.main()
