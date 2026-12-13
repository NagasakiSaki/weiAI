"""Pinned simulator and data release for M8."""

import os
import hashlib
from pathlib import Path

SOLO_DIFFICULTY = 13
def solo_mode(difficulty):
    if type(difficulty) is not int or not 1 <= difficulty <= 20:
        raise ValueError("独立规程难度应为 1–20 的整数")
    return f"mode_single_{difficulty}"


SOLO_MODE = solo_mode(SOLO_DIFFICULTY)

UPSTREAM = "https://github.com/134820134820/Arknights-Stronghold-Rust"
RELEASE = "v0.2.2"
DATA_RELEASE = "v0.2.0"
COMMIT = "b3b701de4012a761846a9f2ee6a571d3b516fc54"
GAME_VERSION = "act3autochess@V3_1_1"
CLIENT_VERSION = "2.8.01"
DATA_ARCHIVE = "act3autochess-v3_1_1-data.tar.gz"
DATA_SHA256 = "e7113243e76597224c7587e3523337cec132f19618bc5601987c5dadc69298a4"
CHECKOUT = Path(__file__).resolve().parents[1] / ".upstreams" / ("Arknights-Stronghold-Rust-" + RELEASE)
DEFAULT_BINARY = CHECKOUT / "target" / "release" / ("simcore.exe" if os.name == "nt" else "simcore")
DEFAULT_DATA = CHECKOUT / "data"
CORE_SHA256 = "d486bd05c2be03ef48465f74161e4e41619bee754a62f9432edaeea1bb284edd"
OPTIONAL_TABLES = ("attackTiming", "skillBegin", "skillLayers", "bornDelay")


def file_sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify_core(data: Path) -> None:
    tables = ("backups", "bands", "bonds", "bosses", "chess", "choices", "config", "effects",
              "enemies", "factions", "garrisons", "items", "stages", "tokens", "tuning", "waves")
    names = ["battle.json", *(f"season/{table}.json" for table in tables)]
    manifest = "".join(f"{name} {file_sha256(data / name)}\n" for name in names)
    if hashlib.sha256(manifest.encode("ascii")).hexdigest() != CORE_SHA256:
        raise ValueError("core data SHA-256 differs from pinned v0.2.0 release")
