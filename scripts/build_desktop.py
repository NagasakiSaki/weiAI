"""Create a local Windows executable and copy only the tables the planner reads."""
from pathlib import Path
import shutil
import subprocess
import sys

from weiai.packs import TABLES, default_root, discover
from simulator.runtime import CHECKOUT, DEFAULT_BINARY, DEFAULT_DATA, verify_core


def bundle_engines(root, target):
    source = root / ".upstreams/Stronghold-Protocol"
    node = shutil.which("node")
    if not node or not (source / "server/sim/Battle.js").exists():
        raise SystemExit("多版本战斗需要 Node.js 及 Stronghold-Protocol 的 server、shared 目录")
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(node, target / "node.exe")
    for directory in ("server/sim", "shared"):
        shutil.copytree(source / directory, target / directory, dirs_exist_ok=True)
    for name in ("package.json", "server/data.js", "LICENSE", "NOTICE.md", "THIRD-PARTY-NOTICES.md"):
        shutil.copyfile(source / name, target / name)
    if DEFAULT_BINARY.exists() and DEFAULT_DATA.exists():
        verify_core(DEFAULT_DATA)
        shutil.copyfile(DEFAULT_BINARY, target / "simcore.exe")
        shutil.copytree(DEFAULT_DATA, target / "rust-data", dirs_exist_ok=True)
        for name in ("LICENSE", "UPSTREAM-NOTICE.md", "THIRD-PARTY-NOTICES.md"):
            shutil.copyfile(CHECKOUT / name, target / ("rust-" + name))


def main():
    root = Path(__file__).resolve().parents[1]
    source = default_root()
    packs, errors = discover(source)
    if errors:
        raise SystemExit("\n".join(errors))
    target = root / "dist"
    bundle_engines(root, target / "engine")
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--windowed", "--onefile",
        "--name", "weiAI", "--distpath", str(target), "--paths", str(root),
        "--workpath", str(root / "runs/build"), "--specpath", str(root / "runs"),
        "--add-data", f"{root / 'weiai/battle.mjs'}:weiai",
        str(root / "weiai/desktop.py")
    ], cwd=root, check=True)
    for config in [source / "config.json", *sorted((source / "versions").glob("*/config.json"))]:
        if not config.is_file():
            continue
        folder = target / "packs" / config.parent.relative_to(source)
        folder.mkdir(parents=True, exist_ok=True)
        for name in TABLES:
            source_file = config.parent / f"{name}.json"
            if source_file.is_file():
                shutil.copyfile(source_file, folder / source_file.name)
    installed, errors = discover(target / "packs")
    expected = {(p.version, p.digest) for p in packs}
    if errors or {(p.version, p.digest) for p in installed} != expected:
        raise SystemExit(f"打包后的数据与源目录不一致，请检查 dist/packs。{errors}")
    print(f"Built {target} with {len(packs)} packs")


if __name__ == "__main__":
    main()
