"""Package the local training UI and its Rust engine for Windows."""
import shutil
import subprocess
import sys
from pathlib import Path

from simulator.runtime import CHECKOUT, DEFAULT_BINARY, DEFAULT_DATA, verify_core


def main(destination=None):
    root = Path(__file__).resolve().parents[1]
    verify_core(DEFAULT_DATA)
    dest = destination or root / "dist"
    engine = dest / "engine"
    engine.mkdir(parents=True, exist_ok=True)
    from weiai.future import research_binary
    if not research_binary().exists():
        subprocess.run([sys.executable,"-m","scripts.build_scenario"],cwd=root,check=True)
    shutil.copyfile(research_binary(),engine/"scenario.exe")
    shutil.copyfile(DEFAULT_BINARY, engine / "simcore.exe")
    from weiai.engine import identity
    for name in ("attackTiming", "skillBegin", "skillLayers", "bornDelay"):
        rel = Path("season") / (name+".json")
        if (engine/"rust-data"/rel).exists() and not (DEFAULT_DATA/rel).exists():
            raise ValueError(f"stale optional table {rel}, use a clean destination")
    shutil.copytree(DEFAULT_DATA, engine / "rust-data", dirs_exist_ok=True)
    if identity(DEFAULT_BINARY,research_binary(),DEFAULT_DATA) != identity(
            engine/"simcore.exe",engine/"scenario.exe",engine/"rust-data"):
        raise ValueError("packaged engine mismatch")
    for name in ("LICENSE", "UPSTREAM-NOTICE.md", "THIRD-PARTY-NOTICES.md"):
        shutil.copyfile(CHECKOUT / name, engine / ("rust-" + name))
    evaluation = root / "reports/M65-paired.csv"
    extra = ["--add-data", f"{evaluation}:reports"] if evaluation.is_file() else []
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--onefile", "--console",
        "--name", "weiAI-Web", "--distpath", str(dest), "--paths", str(root),
        "--workpath", str(root / "runs/build-web"), "--specpath", str(root / "runs"),
        "--add-data", f"{root / 'weiai/web'}:weiai/web",
        "--add-data", f"{root / 'reports/M6-paired.csv'}:reports",
        *extra, str(root / "scripts/webui.py")
    ], cwd=root, check=True)


if __name__ == "__main__":
    main()
