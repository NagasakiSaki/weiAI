"""Read-only inventory for migrating the M7 simulator. No downloads or training."""
import csv
import json
import subprocess
from pathlib import Path
from simulator import runtime as rt

ROOT = Path(__file__).resolve().parents[1]


def identity(path):
    return rt.file_sha256(path) if path.is_file() else None


def data(path):
    try:
        rt.verify_core(path)
        verified = True
    except (OSError, ValueError):
        verified = False
    return dict(core_verified=verified, optional={
        k: identity(path / "season" / (k + ".json"))
        for k in ("attackTiming", "skillBegin", "skillLayers", "bornDelay")})


def panel(name, field):
    with (ROOT / "reports" / name).open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    result = {int(r["种子"]): (r["地图"], int(r[field])) for r in rows}
    if len(result) != len(rows):
        raise ValueError("重复种子 " + name)
    return result


def main():
    a = panel("M65-paired.csv", "新版通关")
    b = panel("M7-paired-1024.csv", "M65通关")
    overlap = a.keys() & b.keys()
    dist = ROOT / "dist" / "engine"
    files = [rt.DEFAULT_BINARY, dist / "simcore.exe",
             ROOT / "runs" / ("scenario-engine-"+rt.RELEASE) / "target/release/simcore.exe", dist / "scenario.exe",
             ROOT / "simulator/scenario.rs", ROOT / "scripts/build_scenario.py",
             ROOT / "reports/M7-paired-1024.csv", ROOT / "reports/M65-paired.csv"]
    state = dict(pin=rt.RELEASE, expected=rt.COMMIT, game=rt.GAME_VERSION,
                 head=subprocess.check_output(["git","rev-parse","HEAD"], cwd=rt.CHECKOUT,text=True).strip(),
                 core=rt.CORE_SHA256, source=data(rt.DEFAULT_DATA), packaged=data(dist / "rust-data"),
                 sha256={p.relative_to(ROOT).as_posix(): identity(p) for p in files},
                 panels=dict(m65=len(a), m7=len(b), overlap=len(overlap),
                             baseline_map_or_win_differences=sum(a[s]!=b[s] for s in overlap)))
    print(json.dumps(state,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
