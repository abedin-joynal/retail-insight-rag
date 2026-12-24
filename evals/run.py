"""Score the real pipeline against reference answers.

    python evals/run.py --split heldout

Data answers pass when the rows equal those of a hand-written reference query. Extra columns are
allowed; missing, extra or wrongly paired rows are not. Row order is ignored.
"""

import argparse
import itertools
import json
import statistics
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import yaml
from psycopg_pool import ConnectionPool

from insight.config import Settings
from insight.database import run_query
from insight.documents_index import DocumentIndex, build_embeddings
from insight.llm import ModelError, build_assistant
from insight.service import InsightService

HERE = Path(__file__).parent
DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def cell(value):
    if isinstance(value, (int, float, Decimal)):
        return round(float(value), 1)
    if isinstance(value, (date, datetime)):
        return value.isoformat()[:10]
    if isinstance(value, str) and value[10:11] == "T":
        return value[:10]
    return value


def same_rows(expected, actual):
    if len(expected) != len(actual):
        return False
    if not expected:
        return True
    want = sorted(repr([cell(v) for v in row]) for row in expected)
    for columns in itertools.permutations(range(len(actual[0])), len(expected[0])):
        if want == sorted(repr([cell(row[c]) for c in columns]) for row in actual):
            return True
    return False


def score(case, answer, reader, settings):
    if answer.kind != case["expect"]:
        return False, f"kind was {answer.kind}"
    if answer.kind == "data":
        reference = run_query(
            reader, case["tenant"], case["reference_sql"],
            timezone=settings.timezone, timeout_ms=5000, max_rows=1000,
        )  # fmt: skip
        ok = same_rows(reference.rows, answer.rows)
        return ok, "" if ok else f"wrong rows from: {answer.sql}"
    if answer.kind == "documents":
        if case["source"] not in [s.id for s in answer.sources]:
            return False, f"cited {[s.id for s in answer.sources]}"
        text = answer.text.translate(DIGITS).lower()
        missing = [m for m in case["must_contain"] if m not in text]
        return not missing, f"missing {missing} in: {answer.text}" if missing else ""
    return True, ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "heldout", "dates"], required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    settings = Settings()
    cases = yaml.safe_load((HERE / "questions.yaml").read_text(encoding="utf-8"))
    cases = [c for c in cases if c["split"] == args.split]
    results = []
    with ConnectionPool(settings.reader_database_url.get_secret_value(), open=True) as reader:
        index = DocumentIndex(settings.chroma_dir, build_embeddings(settings))
        service = InsightService(settings, reader, index, build_assistant(settings))
        for case in cases:
            row = {
                "id": case["id"],
                "group": case.get("group"),
                "expect": case["expect"],
                "language": "bn"
                if any("\u0980" <= c <= "\u09ff" for c in case["question"])
                else "en",
            }
            try:
                answer = service.ask(case["tenant"], case["question"])
                row["passed"], row["reason"] = score(case, answer, reader, settings)
                row |= answer.metrics.model_dump()
            except ModelError as e:
                row |= {"passed": False, "reason": str(e)}
            results.append(row)
            print(
                "PASS" if row["passed"] else "FAIL",
                case["id"],
                case["question"],
                row["reason"],
                flush=True,
            )

    def rate(rows):
        return {"passed": sum(r["passed"] for r in rows), "total": len(rows)}

    timed = sorted(r["latency_ms"] for r in results if "latency_ms" in r)
    summary = {
        "model": settings.llm_model,
        "split": args.split,
        "date": date.today().isoformat(),
        "overall": rate(results),
        "by_kind": {
            k: rate([r for r in results if r["expect"] == k])
            for k in ("data", "documents", "no_answer")
        },
        "by_group": {
            k: rate([r for r in results if r["group"] == k])
            for k in ("date", "convention", "no_date")
            if args.split == "dates"
        },
        "by_language": {k: rate([r for r in results if r["language"] == k]) for k in ("en", "bn")},
        "bangla_date_hints": settings.bangla_date_hints,
        "median_latency_ms": round(statistics.median(timed)) if timed else None,
        "max_latency_ms": timed[-1] if timed else None,
        "repaired": sum(r.get("repaired", False) for r in results),
    }
    print(json.dumps(summary, indent=2))
    if args.output:
        args.output.write_text(
            json.dumps({"summary": summary, "results": results}, indent=2, ensure_ascii=False)
        )


if __name__ == "__main__":
    main()
