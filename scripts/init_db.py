"""Build a fresh SQLite seed from downloaded fixtures; never overwrite runtime."""
import json
import shutil
import tempfile
from pathlib import Path
from generate import build, seed_db

ROOT = Path(__file__).resolve().parents[1]


def main():
    data = ROOT / 'data'
    manifest = json.loads((data / 'manifest.json').read_text())
    expected = build(manifest['seed'])
    rows = {key: [json.loads(line) for line in (data / f'{key}.jsonl').read_text(encoding='utf-8').splitlines()] for key in expected}
    if rows != expected or manifest['counts'] != {k: len(v) for k,v in rows.items()}:
        raise ValueError('Invalid dataset')
    runtime = data / 'runtime.local.sqlite'
    if runtime.exists():
        raise FileExistsError('Runtime exists; back up and move it before initializing a new dataset')
    with tempfile.TemporaryDirectory(dir=data) as temp:
        path = Path(temp) / 'seed.sqlite'
        seed_db(rows, path)
        path.replace(data / 'ops_agent.sqlite')
    with runtime.open('xb') as target, (data / 'ops_agent.sqlite').open('rb') as source:
        shutil.copyfileobj(source, target)
    print('Initialized seed and runtime database')


if __name__ == '__main__':
    main()
