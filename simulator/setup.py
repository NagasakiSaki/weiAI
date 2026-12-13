"""Build the pinned upstream release and install its external data locally."""

import argparse
import hashlib
import shutil
import subprocess
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from .runtime import (
    CHECKOUT, COMMIT, DATA_ARCHIVE, DATA_SHA256, DEFAULT_BINARY, DEFAULT_DATA, RELEASE, DATA_RELEASE, UPSTREAM,
)


def _git(*args: str) -> str:
    return subprocess.check_output(["git", "-C", str(CHECKOUT), *args], text=True).strip()


def _checkout() -> None:
    if not CHECKOUT.exists():
        CHECKOUT.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--depth", "1", "--branch", RELEASE, UPSTREAM + ".git", str(CHECKOUT)],
            check=True,
        )
    if not (CHECKOUT / ".git").exists() or _git("rev-parse", "HEAD") != COMMIT:
        raise ValueError(f"expected {COMMIT} at {CHECKOUT}")
    if _git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError(f"tracked upstream files have local changes: {CHECKOUT}")


def _install_data() -> None:
    archive = CHECKOUT / DATA_ARCHIVE
    with TemporaryDirectory(dir=CHECKOUT) as temp:
        scratch = Path(temp)
        if not archive.exists():
            download = scratch / DATA_ARCHIVE
            url = f"{UPSTREAM}/releases/download/{DATA_RELEASE}/{DATA_ARCHIVE}"
            with urlopen(url, timeout=30) as response, download.open("wb") as output:
                shutil.copyfileobj(response, output)
        else:
            download = archive

        with download.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest != DATA_SHA256:
            raise ValueError(f"SHA-256 mismatch for {download}: {digest}")

        with tarfile.open(download, "r:gz") as bundle:
            bundle.extractall(scratch, filter="data")
        extracted = scratch / "data"
        if not DEFAULT_DATA.exists():
            extracted.rename(DEFAULT_DATA)
        else:
            for file in extracted.rglob("*.json"):
                installed = DEFAULT_DATA / file.relative_to(extracted)
                if not installed.is_file() or installed.read_bytes() != file.read_bytes():
                    raise ValueError(f"installed release data differs at {installed}")

        if download != archive:
            download.rename(archive)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cargo", default="cargo", help="Cargo executable")
    parser.add_argument("--skip-data", action="store_true", help="build only, use a separate data directory")
    args = parser.parse_args()
    try:
        _checkout()
        subprocess.run(
            [args.cargo, "build", "--release", "--locked", "--bin", "simcore"],
            cwd=CHECKOUT, check=True,
        )
        if not args.skip_data:
            _install_data()
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as error:
        parser.exit(1, f"Simulator setup failed: {error}\n")
    print(f"simcore {RELEASE} ({COMMIT}): {DEFAULT_BINARY}")
    if not args.skip_data:
        print(f"Release data: {DEFAULT_DATA}")


if __name__ == "__main__":
    main()
