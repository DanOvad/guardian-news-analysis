import argparse
import csv
import sys
from pathlib import Path

import joblib
import spacy
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import classification_report
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline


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
TRAIN_COLUMNS = {"article_id", "headline", "sentence_index", "sentence", "label"}
ARTICLE_COLUMNS = {"article_id", "headline", "body_text"}
MODEL_VERSION = 2


def split_sentences(text: str) -> list[str]:
    if not isinstance(text, str):
        raise TypeError("Article body must be text.")
    if not text.strip():
        raise ValueError("Article body must not be empty.")

    nlp = spacy.blank("en")
    nlp.add_pipe("sentencizer")
    return [sentence.text.strip() for sentence in nlp(text).sents if sentence.text.strip()]


def _position(index: int, count: int) -> str:
    if count <= 1:
        return "single"
    fraction = index / (count - 1)
    if fraction < 0.2:
        return "opening"
    if fraction > 0.8:
        return "ending"
    return "middle"


def _feature_text(headline: str, sentences: list[str], index: int) -> str:
    previous = sentences[index - 1] if index > 0 else ""
    following = sentences[index + 1] if index + 1 < len(sentences) else ""
    return (
        f"headline {headline} "
        f"previous {previous} "
        f"current {sentences[index]} "
        f"following {following} "
        f"position {_position(index, len(sentences))}"
    )


def _read_csv(path: Path, required_columns: set[str]) -> list[dict[str, str]]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            if reader.fieldnames is None or not required_columns.issubset(reader.fieldnames):
                missing = sorted(required_columns - set(reader.fieldnames or []))
                raise ValueError(f"{path} is missing required columns: {', '.join(missing)}")
            return list(reader)
    except OSError as error:
        raise RuntimeError(f"Could not read CSV {path}: {error}") from None


def _parse_boolean(value: str, field_name: str, row_number: int) -> bool:
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    raise ValueError(
        f"Invalid {field_name} at CSV row {row_number}; use true/false, yes/no, or 1/0."
    )


def _group_training_rows(rows: list[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    articles: dict[str, list[dict[str, str]]] = {}
    for row_number, row in enumerate(rows, start=2):
        article_id = row["article_id"].strip()
        sentence = row["sentence"].strip()
        headline = row["headline"].strip()
        label = row["label"].strip()
        if not article_id or not sentence:
            raise ValueError(f"Article ID and sentence are required at CSV row {row_number}.")
        if label not in DISCOURSE_LABELS:
            raise ValueError(
                f"Unknown discourse label {label!r} at CSV row {row_number}; "
                f"expected one of: {', '.join(sorted(DISCOURSE_LABELS))}."
            )
        try:
            sentence_index = int(row["sentence_index"])
        except (TypeError, ValueError):
            raise ValueError(f"Invalid sentence_index at CSV row {row_number}.") from None
        if sentence_index < 0:
            raise ValueError(f"sentence_index must be non-negative at CSV row {row_number}.")
        articles.setdefault(article_id, []).append(
            {
                "headline": headline,
                "sentence_index": sentence_index,
                "sentence": sentence,
                "label": label,
                "is_speech": row.get("is_speech", "").strip(),
                "row_number": row_number,
            }
        )

    if not articles:
        raise ValueError("Training CSV contains no annotated sentences.")
    for article_id, article_rows in articles.items():
        article_rows.sort(key=lambda row: row["sentence_index"])
        indices = [row["sentence_index"] for row in article_rows]
        if indices != list(range(len(indices))):
            raise ValueError(
                f"Sentence indices for article {article_id!r} must be unique and start at 0."
            )
        if len({row["headline"] for row in article_rows}) != 1:
            raise ValueError(f"Article {article_id!r} has inconsistent headlines.")
    return articles


def train_model(training_csv: Path, model_path: Path) -> int:
    rows = _read_csv(training_csv, TRAIN_COLUMNS)
    articles = _group_training_rows(rows)

    features = []
    labels = []
    speech_targets = []
    has_speech_column = any("is_speech" in row for row in rows)
    all_speech_values_present = has_speech_column
    for article_rows in articles.values():
        sentences = [row["sentence"] for row in article_rows]
        for index, row in enumerate(article_rows):
            features.append(_feature_text(row["headline"], sentences, index))
            labels.append(row["label"])
            if has_speech_column:
                if not row["is_speech"]:
                    all_speech_values_present = False
                else:
                    speech_targets.append(
                        _parse_boolean(row["is_speech"], "is_speech", row["row_number"])
                    )

    if len(set(labels)) < 2:
        raise ValueError("Training requires at least two different discourse labels.")

    classifier = make_pipeline(
        TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True),
        LogisticRegression(class_weight="balanced", max_iter=1000, random_state=0),
    )
    classifier.fit(features, labels)

    speech_classifier = None
    if has_speech_column and all_speech_values_present:
        if len(speech_targets) != len(labels):
            raise ValueError("is_speech must be supplied for every training sentence.")
        if len(set(speech_targets)) < 2:
            raise ValueError("Training is_speech requires both true and false examples.")
        speech_classifier = make_pipeline(
            TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True),
            LogisticRegression(class_weight="balanced", max_iter=1000, random_state=0),
        )
        speech_classifier.fit(features, speech_targets)
    elif has_speech_column:
        raise ValueError("If is_speech is present, it must be filled for every training sentence.")

    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "version": MODEL_VERSION,
            "classifier": classifier,
            "speech_classifier": speech_classifier,
        },
        model_path,
    )
    return len(labels)


def evaluate_model(model_path: Path, labeled_csv: Path) -> str:
    model_bundle = _load_model(model_path)
    rows = _read_csv(labeled_csv, TRAIN_COLUMNS)
    articles = _group_training_rows(rows)
    features = []
    labels = []
    for article_rows in articles.values():
        sentences = [row["sentence"] for row in article_rows]
        for index, row in enumerate(article_rows):
            features.append(_feature_text(row["headline"], sentences, index))
            labels.append(row["label"])

    predictions = model_bundle["classifier"].predict(features)
    return classification_report(
        labels,
        predictions,
        labels=sorted(DISCOURSE_LABELS),
        zero_division=0,
    )


def _load_model(model_path: Path) -> dict:
    try:
        model_bundle = joblib.load(model_path)
    except (OSError, EOFError, ValueError) as error:
        raise RuntimeError(f"Could not load model {model_path}: {error}") from None
    if (
        not isinstance(model_bundle, dict)
        or model_bundle.get("version") != MODEL_VERSION
        or "classifier" not in model_bundle
    ):
        raise RuntimeError(f"Unsupported or invalid discourse model: {model_path}")
    return model_bundle


def predict_articles(model_path: Path, input_csv: Path, output_csv: Path) -> int:
    model_bundle = _load_model(model_path)
    rows = _read_csv(input_csv, ARTICLE_COLUMNS)
    output_rows = []
    classifier = model_bundle["classifier"]
    speech_classifier = model_bundle.get("speech_classifier")
    for row_number, row in enumerate(rows, start=2):
        article_id = row["article_id"].strip()
        headline = row["headline"].strip()
        if not article_id:
            raise ValueError(f"Article ID is required at CSV row {row_number}.")
        sentences = split_sentences(row["body_text"])
        features = [
            _feature_text(headline, sentences, index)
            for index in range(len(sentences))
        ]
        predictions = classifier.predict(features)
        probabilities = classifier.predict_proba(features)
        speech_predictions = (
            speech_classifier.predict(features) if speech_classifier is not None else None
        )
        for index, sentence in enumerate(sentences):
            output_rows.append(
                {
                    "article_id": article_id,
                    "headline": headline,
                    "sentence_index": index,
                    "sentence": sentence,
                    "predicted_label": predictions[index],
                    "confidence": f"{max(probabilities[index]):.6f}",
                    "predicted_is_speech": (
                        str(bool(speech_predictions[index])).lower()
                        if speech_predictions is not None
                        else ""
                    ),
                }
            )

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    try:
        with output_csv.open("w", encoding="utf-8-sig", newline="") as destination:
            columns = [
                "article_id",
                "headline",
                "sentence_index",
                "sentence",
                "predicted_label",
                "confidence",
                "predicted_is_speech",
            ]
            writer = csv.DictWriter(
                destination, fieldnames=columns, extrasaction="raise", lineterminator="\n"
            )
            writer.writeheader()
            writer.writerows(output_rows)
    except OSError as error:
        raise RuntimeError(f"Could not write predictions to {output_csv}: {error}") from None
    return len(output_rows)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Train and run a sentence-level news discourse classifier."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    train_parser = subparsers.add_parser("train", help="Train from manually labeled sentences.")
    train_parser.add_argument("--input", type=Path, required=True, help="Annotated CSV.")
    train_parser.add_argument("--model", type=Path, required=True, help="Output model file.")

    evaluate_parser = subparsers.add_parser(
        "evaluate", help="Evaluate a trained model on labeled sentences."
    )
    evaluate_parser.add_argument("--input", type=Path, required=True, help="Labeled CSV.")
    evaluate_parser.add_argument("--model", type=Path, required=True, help="Trained model file.")

    predict_parser = subparsers.add_parser("predict", help="Label sentences in article CSV.")
    predict_parser.add_argument("--input", type=Path, required=True, help="Articles CSV.")
    predict_parser.add_argument("--model", type=Path, required=True, help="Trained model file.")
    predict_parser.add_argument("--output", type=Path, required=True, help="Predictions CSV.")

    args = parser.parse_args()
    try:
        if args.command == "train":
            count = train_model(args.input, args.model)
            print(f"Trained on {count} manually labeled sentences: {args.model.resolve()}")
        elif args.command == "evaluate":
            print(evaluate_model(args.model, args.input))
        else:
            count = predict_articles(args.model, args.input, args.output)
            print(f"Labeled {count} sentences: {args.output.resolve()}")
    except (OSError, RuntimeError, TypeError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
