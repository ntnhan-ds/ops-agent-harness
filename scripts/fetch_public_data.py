"""Fetch only supported create_incident tasks from a public MIT dataset."""

import argparse
import json
from pathlib import Path

import httpx

DATASET = "MCP-1st-Birthday/smoltrace-incident-management-tasks"
ENDPOINT = "https://datasets-server.huggingface.co/rows"
ROOT = Path(__file__).resolve().parents[1]


def select_rows(rows):
    return [
        {**item["row"], "source_dataset": DATASET, "source_row_index": item["row_idx"]}
        for item in rows
        if item["row"]["expected_tool"] == "create_incident"
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=ROOT / "data/external/smoltrace_create_incident.jsonl"
    )
    args = parser.parse_args()
    rows = []
    with httpx.Client(timeout=45) as client:
        offset = 0
        while True:
            response = client.get(
                ENDPOINT,
                params={
                    "dataset": DATASET,
                    "config": "default",
                    "split": "train",
                    "offset": offset,
                    "length": 100,
                },
            )
            response.raise_for_status()
            body = response.json()
            page = body["rows"]
            if not page and offset < body["num_rows_total"]:
                raise RuntimeError("Incomplete dataset response")
            rows.extend(page)
            offset += len(page)
            if offset >= body["num_rows_total"]:
                break
    selected = select_rows(rows)
    if not selected:
        raise RuntimeError("No supported tasks")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in selected), encoding="utf-8"
    )
    print(f"Fetched {len(rows)} source rows, retained {len(selected)} create_incident tasks.")


if __name__ == "__main__":
    main()
