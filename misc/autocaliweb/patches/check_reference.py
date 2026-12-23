# SPDX-License-Identifier: GPL-3.0-or-later
"""Check exact ACW files before applying or reversing the pinned patch."""

import argparse
import hashlib
import json
import re
from pathlib import Path


def mismatches(root, files, state):
    if state not in ("before", "after"):
        raise ValueError("Invalid patch state")
    failures = []
    for name, pins in files.items():
        try:
            path = root / name
            if path.is_symlink() or not path.is_file():
                raise OSError("Not a regular file")
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            failures.append(name)
            continue
        if actual != pins[state + "_sha256"]:
            failures.append(name)
    return failures


def load_pin(root, project=Path(__file__).resolve().parents[1]):
    """Select only the patch for the Community installer's installed release."""
    marker = root / "ACW_RELEASE"
    if not marker.is_file() or marker.is_symlink():
        raise ValueError("ACW_RELEASE is missing or invalid; native ACW release not verified")
    release = marker.read_text().strip()
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", release):
        raise ValueError(f"Unsupported ACW release: {release}")
    directory = Path("patches/autocaliweb") / release[1:]
    lock = project / directory / "upstream.lock.json"
    patch = project / directory / "patch.diff"
    if not lock.is_file() or not patch.is_file():
        raise ValueError(f"No patch available for ACW {release}")
    pin = json.loads(lock.read_text())
    if pin.get("supported_release") != release:
        raise ValueError(f"Invalid patch pin for ACW {release}")
    pin["patch"] = str(directory / "patch.diff")
    return pin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="ACW source directory")
    parser.add_argument("--state", choices=("before", "after"), required=True)
    args = parser.parse_args()
    failures = mismatches(args.root, load_pin(args.root)["files"], args.state)
    if failures:
        parser.exit(1, "Release file mismatch: " + ", ".join(failures) + "\n")
    print("Release file hashes match (" + args.state + ").")


if __name__ == "__main__":
    main()
