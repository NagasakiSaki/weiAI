"""Run current-version paired solo 13 matches and save a per-wave ledger."""
import argparse
import json
from pathlib import Path
from time import perf_counter

from weiai.solo import paired, summary, worker_limit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=int, default=21)
    parser.add_argument("--count", type=int, default=16)
    parser.add_argument("--workers", type=int, default=worker_limit())
    parser.add_argument("--output", type=Path, default=Path("runs/solo13.jsonl"))
    args = parser.parse_args()
    start = perf_counter()
    rows = paired(range(args.start, args.start + args.count), args.workers)
    elapsed = perf_counter() - start
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("w", encoding="utf8") as stream:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False, separators=(",", ":")), file=stream)
    print(json.dumps(dict(seconds=elapsed, workers=min(args.workers, len(rows)), **summary(rows))))


if __name__ == "__main__":
    main()
