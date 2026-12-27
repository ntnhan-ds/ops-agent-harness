"""Download public incident objectives and prepare deterministic local tool fixtures."""
import argparse
import hashlib
import json
from pathlib import Path

import httpx
from generate import build, write_jsonl
from fetch_public_data import DATASET, ENDPOINT, select_rows

ROOT = Path(__file__).resolve().parents[1]


def fetch(client):
    rows = []
    total = None
    while total is None or len(rows) < total:
        response = client.get(ENDPOINT, params={"dataset": DATASET, "config": "default",
            "split": "train", "offset": len(rows), "length": 100})
        response.raise_for_status()
        body = response.json()
        if total is None:
            total = body["num_rows_total"]
        if total != body["num_rows_total"] or not 0 < total <= 10000:
            raise ValueError("Unexpected dataset size")
        page = body["rows"]
        if not page or any(item["row_idx"] != len(rows) + i for i, item in enumerate(page)):
            raise ValueError("Incomplete or unordered dataset page")
        rows.extend(page)
    if len(rows) != total:
        raise ValueError("Unexpected row count")
    selected = select_rows(rows)
    if not selected or len({row['id'] for row in selected}) != len(selected):
        raise ValueError("Missing or duplicate incident tasks")
    for row in selected:
        if not isinstance(row['prompt'], str) or not row['prompt'].strip():
            raise ValueError("Invalid objective")
    return rows, selected


def prepare(output, client):
    rows, selected = fetch(client)
    output.mkdir(parents=True, exist_ok=True)
    external = output / 'external'
    external.mkdir(exist_ok=True)
    raw = external / 'smoltrace_raw.jsonl'
    write_jsonl(raw, rows)
    write_jsonl(external / 'smoltrace_create_incident.jsonl', selected)
    fixtures = build(42)
    for name, records in fixtures.items():
        write_jsonl(output / f'{name}.jsonl', records)
    manifest = {'seed': 42, 'synthetic': True, 'counts': {k: len(v) for k,v in fixtures.items()},
                'public_source': DATASET, 'public_rows': len(rows), 'selected_rows': len(selected),
                'public_sha256': hashlib.sha256(raw.read_bytes()).hexdigest()}
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'data')
    args = parser.parse_args()
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        print(json.dumps(prepare(args.output, client), indent=2))
