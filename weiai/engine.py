"""Identity of the local solo runtime, including optional rules and compiled patches."""
import hashlib
import json
import os
from pathlib import Path

from simulator.runtime import (solo_mode, SOLO_DIFFICULTY, COMMIT, CORE_SHA256, GAME_VERSION, OPTIONAL_TABLES,
                               RELEASE, file_sha256, verify_core)

SETTINGS = ("BOX_JITTER", "BOX_PROFILE", "COMBAT_TIME_SCALE", "DEFAULT_CULTIVATE",
            "DEFAULT_POTENTIAL", "SOLO_SCALE", "SOLO_SCALE_SHIFT")


def identity(binary: Path, research: Path, data: Path, difficulty=SOLO_DIFFICULTY):
    verify_core(data)
    tables = {}
    for name in OPTIONAL_TABLES:
        path = data / "season" / (name + ".json")
        tables[name] = file_sha256(path) if path.is_file() else None
    settings = {}
    for key in SETTINGS:
        value = os.environ.get("SIMCORE_" + key)
        if value is not None:
            # Profiles may contain local player-specific information.
            if key == "BOX_PROFILE" and value.strip() not in ("", "0", "off", "none"):
                if value.strip() in ("auto","1"):
                    raise ValueError("请为 SIMCORE_BOX_PROFILE 指定明确的配置文件路径")
                settings[key] = file_sha256(Path(value.strip()))
            else:
                settings[key] = hashlib.sha256(value.encode()).hexdigest()
    profile = "shipped" if os.environ.get("SIMCORE_SOLO_SCALE")=="shipped" else "fitted"
    record = dict(mode=solo_mode(difficulty), difficulty=difficulty, profile=profile, release=RELEASE, commit=COMMIT, game=GAME_VERSION, core=CORE_SHA256,
                  binary=file_sha256(binary), research=file_sha256(research) if research.is_file() else None,
                  tables=tables, settings=settings)
    digest = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
    return dict(record, digest=digest, missing=[k for k,v in tables.items() if v is None])


def bind_database(db, engine):
    """Reject legacy and incompatible DBs before recovering interrupted jobs."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "runtime" in tables:
        row = db.execute("SELECT digest FROM runtime WHERE id=1").fetchone()
        if row and row[0] == engine["digest"]:
            return
        raise ValueError("训练库与当前引擎或参数不匹配，请用 --db 指定新库")
    if tables:
        raise ValueError("旧版训练库没有 M8 引擎指纹，请保留原库并使用新库")
    with db:
        db.execute("CREATE TABLE runtime(id INTEGER PRIMARY KEY, digest TEXT, manifest TEXT)")
        db.execute("INSERT INTO runtime VALUES(1,?,?)",(engine["digest"],json.dumps(engine)))
