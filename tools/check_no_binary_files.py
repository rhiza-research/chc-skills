# /// script
# requires-python = ">=3.11"
# ///
"""Static check: no binary files under skills/.

Skill installers (skillkit) scan every file of a skill as text before installing it. A binary
file such as a GeoTIFF produces thousands of findings, fails the scan, and aborts the whole
catalog install. Data a skill needs goes on a public bucket and is read at run time (see
cropland-fetch and landscan-population-fetch, which read Cloud-Optimized GeoTIFFs from
gs://africa-forecasting-data).

A file counts as binary when it has a NUL byte or is not valid UTF-8. Only files git tracks are
checked, so local caches (__pycache__, .pytest_cache) don't trip it.

Usage:
    uv run --script tools/check_no_binary_files.py skills/
"""

import subprocess
import sys
from pathlib import Path


def is_binary(path: Path) -> bool:
    data = path.read_bytes()
    if b"\0" in data:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def main(roots: list[str]) -> int:
    files = subprocess.run(
        ["git", "ls-files", "-z", "--", *roots], capture_output=True, check=True
    ).stdout.split(b"\0")
    bad = [f.decode() for f in files if f and is_binary(Path(f.decode()))]
    for f in bad:
        print(f"{f}: binary file in a skill; host it on a public bucket and read it at run time")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["skills"]))
