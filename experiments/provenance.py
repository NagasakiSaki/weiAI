"""Verify a Git worktree or an Antigravity-exported source tree."""
from pathlib import Path, PurePosixPath
import json
import re
import subprocess

from simulator import ProtocolSimulator
from simulator.runtime import (
    CLIENT_VERSION, COMMIT, CORE_SHA256, DATA_SHA256, GAME_VERSION,
    OPTIONAL_TABLES, RELEASE, file_sha256,
)

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIRS = ("agents", "environments", "evaluation", "experiments", "research", "simulator", "training", "tests")
M1_COMMIT = "7fc085218266626342f4a5bad560969ce3857e57"
VERSION_FIELDS = {
    "game_version": GAME_VERSION,
    "client_version": CLIENT_VERSION,
    "simulator_version": RELEASE,
    "simulator_commit": COMMIT,
    "data_sha256": DATA_SHA256,
}


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], encoding="utf-8").strip()


def verify_source(expected: str | None, manifest: Path | None, *, root: Path = ROOT) -> dict[str, str]:
    """Refuse stale syncs and mixed source trees before a recorded experiment."""
    if expected is not None and not re.fullmatch(r"[0-9a-f]{40}", expected):
        raise ValueError("expected a full lowercase Git commit")
    if manifest is None:
        if not (root / ".git").exists():
            raise ValueError("a source export requires --source-manifest and --expect-commit")
        actual = _git(root, "rev-parse", "HEAD")
        if expected is not None and actual != expected:
            raise ValueError(f"source commit {actual} differs from expected {expected}")
        if _git(root, "status", "--porcelain", "--untracked-files=normal", "--",
                *SOURCE_DIRS, "configs", "requirements.txt"):
            raise ValueError("commit the experiment source files before recording a run")
        if subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", M1_COMMIT, actual],
                          check=False).returncode != 0:
            raise ValueError("source commit does not descend from accepted M1")
        return {"git_commit": actual, "verification": "git"}

    if expected is None:
        raise ValueError("--source-manifest requires an independently supplied --expect-commit")
    data = json.loads(manifest.read_bytes())
    if data.get("git_commit") != expected:
        raise ValueError(f"source manifest commit {data.get('git_commit')!r} differs from expected {expected}")
    for key, version in VERSION_FIELDS.items():
        if data.get(key) != version:
            raise ValueError(f"source manifest {key} differs from pinned runtime")
    files = data.get("source_files_sha256")
    required = {"training/rollout.py", "environments/match.py", "requirements.txt"}
    if not isinstance(files, dict) or not required <= files.keys():
        raise ValueError("source manifest does not contain the M2 entry point and runtime")
    for rel, digest in files.items():
        key = PurePosixPath(rel)
        path = root / key
        if (key.is_absolute() or ".." in key.parts or "\\" in rel or ":" in rel
                or not path.resolve().is_relative_to(root.resolve()) or file_sha256(path) != digest):
            raise ValueError(f"source file failed verification: {rel}")
    for directory in SOURCE_DIRS:
        for path in (root / directory).rglob("*.py"):
            if path.relative_to(root).as_posix() not in files:
                raise ValueError(f"unlisted source file: {path}")
    return {"git_commit": expected, "verification": "source_manifest", "manifest_sha256": file_sha256(manifest)}


def runtime_identity(sim: ProtocolSimulator) -> dict:
    """Describe the concrete binaries and verified season data used by this run."""
    optional = {name: sim.data / "season" / f"{name}.json" for name in OPTIONAL_TABLES}
    return {
        **VERSION_FIELDS,
        "core_sha256": CORE_SHA256,
        "binary_sha256": file_sha256(sim.binary),
        "optional_table_hashes": {
            name: file_sha256(path) if path.is_file() else None for name, path in optional.items()
        },
    }
