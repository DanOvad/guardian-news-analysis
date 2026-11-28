import argparse
import csv
import re
import sys
import warnings
import zipfile
from pathlib import Path, PurePosixPath


DISCOURSE_LABELS = {
    "NA",
    "Main",
    "Main_Consequence",
    "Cause_Specific",
    "Cause_General",
    "Distant_Historical",
    "Distant_Anecdotal",
    "Distant_Evaluation",
    "Distant_Expectations_Consequences",
}
SPLITS = ("train", "validation", "test")
CSV_COLUMNS = [
    "article_id",
    "headline",
    "sentence_index",
    "sentence",
    "label",
    "is_speech",
]


def _parse_article(text: str, annotations: str, article_id: str) -> list[dict]:
    headline = ""
    sentences = {}
    for line in text.splitlines():
        fields = line.strip().split(maxsplit=1)
        if not fields:
            continue
        sentence_id = fields[0]
        content = fields[1].strip() if len(fields) > 1 else ""
        if sentence_id == "H":
            headline = content
        elif re.fullmatch(r"S\d+", sentence_id):
            if not content:
                raise ValueError(f"Empty sentence {sentence_id} in article {article_id}.")
            sentences[sentence_id] = content

    if not sentences:
        raise ValueError(f"No sentence records found in article {article_id}.")

    labels = {}
    speech_sentences = set()
    for line_number, line in enumerate(annotations.splitlines(), start=1):
        fields = line.split("\t")
        if len(fields) != 3:
            continue
        label = fields[1].split(maxsplit=1)[0]
        sentence_id = fields[2].strip()
        if label == "Speech":
            speech_sentences.add(sentence_id)
            continue
        if label not in DISCOURSE_LABELS:
            raise ValueError(
                f"Unknown annotation label {label!r} in {article_id}.ann:{line_number}."
            )
        if sentence_id in labels and labels[sentence_id] != label:
            raise ValueError(
                f"Conflicting discourse labels for {sentence_id} "
                f"in {article_id}.ann:{line_number}."
            )
        labels[sentence_id] = label

    sentence_ids = set(sentences)
    if sentence_ids != set(labels):
        missing = sorted(sentence_ids - set(labels))
        extra = sorted(set(labels) - sentence_ids)
        raise ValueError(
            f"Annotation coverage mismatch in {article_id}: "
            f"missing labels={missing}, unknown sentence IDs={extra}."
        )
    unknown_speech_ids = sorted(speech_sentences - sentence_ids)
    if unknown_speech_ids:
        warnings.warn(
            f"Ignoring speech annotations with unknown sentence IDs in "
            f"{article_id}: {unknown_speech_ids}",
            stacklevel=2,
        )

    ordered_ids = sorted(sentences, key=lambda value: int(value[1:]))
    return [
        {
            "article_id": article_id,
            "headline": headline,
            "sentence_index": index,
            "sentence": sentences[sentence_id],
            "label": labels[sentence_id],
            "is_speech": str(sentence_id in speech_sentences).lower(),
        }
        for index, sentence_id in enumerate(ordered_ids)
    ]


def convert_split(archive_path: Path) -> list[dict]:
    try:
        archive = zipfile.ZipFile(archive_path)
    except (OSError, zipfile.BadZipFile) as error:
        raise RuntimeError(f"Could not open dataset archive {archive_path}: {error}") from None

    with archive:
        entries = {
            entry.filename: entry
            for entry in archive.infolist()
            if not entry.is_dir() and not entry.filename.startswith("__MACOSX/")
        }
        text_names = sorted(name for name in entries if name.endswith(".txt"))
        annotation_names = {name for name in entries if name.endswith(".ann")}
        if not text_names:
            raise RuntimeError(f"No article text files found in {archive_path}.")

        rows = []
        seen_annotations = set()
        for text_name in text_names:
            text_path = PurePosixPath(text_name)
            annotation_name = str(text_path.with_suffix(".ann"))
            if annotation_name not in entries:
                raise RuntimeError(f"Missing annotation file for {text_name} in {archive_path}.")
            seen_annotations.add(annotation_name)
            article_id = str(text_path.with_suffix(""))
            try:
                text = archive.read(entries[text_name]).decode("utf-8-sig")
                annotations = archive.read(entries[annotation_name]).decode("utf-8-sig")
            except UnicodeDecodeError as error:
                raise RuntimeError(f"Invalid UTF-8 data in {archive_path}: {error}") from None
            rows.extend(_parse_article(text, annotations, article_id))

        if seen_annotations != annotation_names:
            raise RuntimeError(f"Unpaired annotation files found in {archive_path}.")
    return rows


def convert_dataset(data_directory: Path, output_directory: Path) -> dict[str, int]:
    converted_counts = {}
    for split in SPLITS:
        archive_path = data_directory / f"{split}.zip"
        if not archive_path.is_file():
            raise RuntimeError(f"Dataset split not found: {archive_path}")
        rows = convert_split(archive_path)
        output_path = output_directory / f"{split}.csv"
        output_directory.mkdir(parents=True, exist_ok=True)
        temporary_path = output_path.with_suffix(".csv.tmp")
        try:
            with temporary_path.open("w", encoding="utf-8-sig", newline="") as destination:
                writer = csv.DictWriter(
                    destination,
                    fieldnames=CSV_COLUMNS,
                    extrasaction="raise",
                    lineterminator="\n",
                )
                writer.writeheader()
                writer.writerows(rows)
            temporary_path.replace(output_path)
        except OSError as error:
            raise RuntimeError(f"Could not write converted split {output_path}: {error}") from None
        converted_counts[split] = len(rows)
    return converted_counts


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert the discourse-profiling dataset archives to sentence CSVs."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data") / "discourse-profiling",
        help="Directory containing train.zip, validation.zip, and test.zip.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data") / "discourse-profiling" / "csv",
        help="Directory for converted split CSVs.",
    )
    args = parser.parse_args()
    try:
        counts = convert_dataset(args.data_dir, args.output_dir)
    except (OSError, RuntimeError, TypeError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    for split, count in counts.items():
        print(f"Converted {count} sentences for {split}: {args.output_dir / (split + '.csv')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
