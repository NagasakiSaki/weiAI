"""Verify the upstream executable directly for the M0 audit."""

import argparse
import hashlib
import json
import subprocess
import tarfile
from collections import defaultdict
from pathlib import Path
from random import Random
from time import perf_counter
from typing import Any

GAME_VERSION = "act3autochess@V3_1_1"
ARCHIVE_SHA256 = "e7113243e76597224c7587e3523337cec132f19618bc5601987c5dadc69298a4"


def verify_data(archive: Path, data: Path) -> int:
    with archive.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != ARCHIVE_SHA256:
        raise ValueError(f"unexpected release archive SHA-256: {digest}")
    with tarfile.open(archive, "r:gz") as bundle:
        members = [member for member in bundle.getmembers() if member.isfile()]
        for member in members:
            relative = Path(member.name).relative_to("data")
            archive_file = bundle.extractfile(member)
            assert archive_file is not None
            with archive_file as source:
                if (data / relative).read_bytes() != source.read():
                    raise ValueError(f"installed data differs from archive: {relative}")
    return len(members)


def play(binary: Path, data: Path, mode: str, seats: int, seed: int) -> dict[str, object]:
    start = perf_counter()
    with subprocess.Popen(
        [str(binary.resolve()), "match", "--data", str(data.resolve())],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
    ) as process:
        assert process.stdin is not None and process.stdout is not None

        def request(**command: object) -> dict[str, Any]:
            process.stdin.write(json.dumps(command, allow_nan=False) + "\n")
            process.stdin.flush()
            line = process.stdout.readline()
            if not line:
                raise RuntimeError(f"simcore returned EOF for {command['op']}")
            return json.loads(line)

        try:
            view = request(op="reset", mode=mode, seats=seats, seed=seed)
            if "error" in view:
                raise RuntimeError(view["error"])
            session = view["session"]
            state = view["state"]
            if (state["match"]["version"], state["match"]["modeId"], state["match"]["isSolo"]) != (
                GAME_VERSION, mode, seats == 1,
            ):
                raise RuntimeError("reset did not start the requested mode and version")
            players = [player["playerId"] for player in state["players"]]
            if players != [f"p{i}" for i in range(seats)]:
                raise RuntimeError(f"unexpected players: {players}")
            if request(op="observe", session=session) != view:
                raise RuntimeError("observe did not reproduce the opening state")

            rng = Random(seed)
            acted = set()
            trace = hashlib.sha256()
            for steps in range(2_001):
                trace.update(json.dumps(view, sort_keys=True, separators=(",", ":")).encode("utf-8"))
                if view["done"]:
                    break
                if steps == 2_000:
                    raise RuntimeError(f"{mode} exceeded 2,000 decisions")
                decision = view["decision"]
                if decision["seat"] not in range(seats) or not view["legal"]:
                    raise RuntimeError(f"invalid decision: {decision}")
                acted.add(decision["seat"])
                groups = defaultdict(list)
                for action in view["legal"]:
                    groups[action[0]].append(action)
                action = rng.choice(groups[rng.choice(sorted(groups))])
                view = request(op="step", session=session, id=decision["id"], action=action)
                if "error" in view:
                    raise RuntimeError(f"legal action {action!r} was rejected: {view['error']}")
            if acted != set(range(seats)) or view["decision"] is not None or view["legal"]:
                raise RuntimeError(f"unexpected terminal state or acting seats: {acted}")
            result = view["result"]
            if type(result["victory"]) is not bool or result["roundsPassed"] <= 0:
                raise RuntimeError(f"invalid match result: {result}")
            if request(op="drop", session=session) != {"dropped": session}:
                raise RuntimeError("simcore failed to release the session")
            if request(op="observe", session=session) != {"error": "unknown session"}:
                raise RuntimeError("a released session was still accessible")
        finally:
            process.stdin.close()
            try:
                code = process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
            if code != 0:
                raise RuntimeError(f"simcore exited with code {process.returncode}")

    return {
        "mode": mode, "seats": seats, "seed": seed, "acted": sorted(acted), "steps": steps,
        "roundsPassed": result["roundsPassed"], "victory": result["victory"],
        "reason": result["reason"], "traceSha256": trace.hexdigest(),
        "wallSeconds": round(perf_counter() - start, 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()

    files = verify_data(args.archive, args.data)
    matches = []
    for mode, seats in (("mode_single_20", 1), ("mode_multi_normal", 4)):
        for seed in (1, 7, 19):
            first = play(args.binary, args.data, mode, seats, seed)
            replay = play(args.binary, args.data, mode, seats, seed)
            if first["traceSha256"] != replay["traceSha256"]:
                raise RuntimeError(f"{mode} seed {seed} changed across independent processes")
            matches.append({**first, "replaySeconds": replay["wallSeconds"], "replayMatched": True})
    print(json.dumps({
        "archiveSha256": ARCHIVE_SHA256, "verifiedDataFiles": files, "matches": matches,
    }, indent=2))


if __name__ == "__main__":
    main()
