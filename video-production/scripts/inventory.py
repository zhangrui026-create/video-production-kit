"""Check a delivery directory or ZIP against an independent file manifest."""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
from pathlib import Path
import re
import stat
import sys
from typing import BinaryIO, Iterator
import unicodedata
import zipfile
import zlib


CHUNK_BYTES = 1024 * 1024
DEVICE = re.compile(r"(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])", re.I)
INVALID = re.compile(r'[\\:*?"<>|\x00-\x1f\x7f\ud800-\udfff]')


def _unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


class _Paths:
    """Reject aliases, including a file used as another file's directory."""

    def __init__(self) -> None:
        self.explicit: set[str] = set()
        self.components: dict[tuple[int, str], tuple[str, bool, int]] = {}

    def add(self, name: str, directory: bool = False) -> None:
        if not isinstance(name, str) or INVALID.search(name):
            raise ValueError(f"Unsafe path: {name!r}")
        if name in self.explicit:
            raise ValueError(f"Duplicate path: {name!r}")
        self.explicit.add(name)
        parent = 0
        parts = name.split("/")
        for i, part in enumerate(parts):
            if (not part.strip() or part.endswith((" ", ".")) or
                    DEVICE.fullmatch(part.split(".")[0].rstrip())):
                raise ValueError(f"Unsafe path: {name!r}")
            # Store each component once even for deeply nested ZIP entries.
            key = (parent, unicodedata.normalize("NFC", part.casefold()))
            is_dir = directory or i < len(parts) - 1
            original, previous_dir, parent = self.components.setdefault(
                key, (part, is_dir, len(self.components) + 1))
            if original != part or previous_dir != is_dir:
                raise ValueError(f"Ambiguous path component {original!r} in {name!r}")


def _contract(manifest: dict) -> dict[str, dict]:
    if not isinstance(manifest, dict) or set(manifest) != {"files"}:
        raise ValueError("Expected a manifest containing only files")
    rows = manifest["files"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("files must be a non-empty list")
    paths = _Paths()
    expected = {}
    for i, row in enumerate(rows):
        if (not isinstance(row, dict) or not {"path", "is_film"} <= set(row)
                or set(row) - {"path", "is_film", "sha256"}
                or not isinstance(row["is_film"], bool)):
            raise ValueError(f"Invalid files[{i}]: require path and boolean is_film")
        paths.add(row["path"])
        if "sha256" in row and (not isinstance(row["sha256"], str) or
                                not re.fullmatch(r"[0-9a-fA-F]{64}", row["sha256"])):
            raise ValueError(f"Invalid sha256: {row['path']!r}")
        expected[row["path"]] = row
    return expected


def load_manifest(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object)
    _contract(data)
    return data


def _mode(path: Path) -> int:
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f"Link not allowed: {path!r}")
    return info.st_mode


def _directory(root: Path) -> Iterator[tuple[str, int, BinaryIO]]:
    paths = _Paths()
    pending = [root]
    while pending:
        parent = pending.pop()
        for path in sorted(parent.iterdir()):
            name = path.relative_to(root).as_posix()
            mode = _mode(path)
            paths.add(name, stat.S_ISDIR(mode))
            if stat.S_ISDIR(mode):
                pending.append(path)
            elif stat.S_ISREG(mode):
                size = path.stat().st_size
                with path.open("rb") as stream:
                    yield name, size, stream
            else:
                raise ValueError(f"Not a regular file: {name!r}")


def _archive(target: Path) -> Iterator[tuple[str, int, BinaryIO]]:
    paths = _Paths()
    with zipfile.ZipFile(target) as archive:
        for item in archive.infolist():
            # orig_filename retains NULs and backslashes lost by ZIP name handling.
            name = item.orig_filename
            if name != item.filename:
                raise ValueError(f"Unsafe ZIP filename: {name!r}")
            directory = item.is_dir()
            paths.add(name[:-1] if directory else name, directory)
            kind = stat.S_IFMT(item.external_attr >> 16)
            if (kind not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
                    or (not directory and item.external_attr & 0x10)
                    or (directory and item.file_size)):
                raise ValueError(f"Link or invalid ZIP entry: {name!r}")
            if directory:
                continue
            with archive.open(item) as stream:
                yield name, item.file_size, stream


def _digest(stream: BinaryIO, size: int) -> str:
    digest = hashlib.sha256()
    count = 0
    while block := stream.read(CHUNK_BYTES):
        count += len(block)
        digest.update(block)
    if count != size:
        raise ValueError(f"Size changed or incomplete read: expected {size}, got {count}")
    return digest.hexdigest()


def audit(manifest: dict, target: Path) -> dict:
    result = {"status": "NOT_CHECKED", "files": {}, "missing": [], "extra": [],
              "errors": [], "duplicate_content": [], "scope": "file inventory only"}
    try:
        expected = _contract(manifest)
    except ValueError as exc:
        result["errors"].append(str(exc))
        return result

    groups: dict[str, list[str]] = {}
    files = result["files"]
    try:
        mode = _mode(target)
        if not stat.S_ISREG(mode) and not stat.S_ISDIR(mode):
            raise ValueError(f"Unsupported delivery target: {target!r}")
        entries = _directory(target) if stat.S_ISDIR(mode) else _archive(target)
        for name, size, stream in entries:
            sha = _digest(stream, size)
            row = expected.get(name, {})
            files[name] = {"sha256": sha, "size": size, "is_film": row.get("is_film", False)}
            if not size:
                result["errors"].append(f"Empty file: {name!r}")
            elif "sha256" in row and sha != row["sha256"].lower():
                result["errors"].append(f"SHA-256 mismatch: {name!r}")
            groups.setdefault(sha, []).append(name)
    except (ValueError, EOFError, zipfile.BadZipFile, zlib.error, lzma.LZMAError) as exc:
        result["status"] = "FAIL"
        result["errors"].append(str(exc))
        return result
    except (OSError, RuntimeError) as exc:
        if result["errors"]:
            result["status"] = "FAIL"
        result["errors"].append(str(exc))
        return result

    result["duplicate_content"] = sorted(sorted(g) for g in groups.values() if len(g) > 1)
    result["missing"] = sorted(expected.keys() - files.keys())
    result["extra"] = sorted(files.keys() - expected.keys())
    failed = result["errors"] or result["missing"] or result["extra"]
    result["status"] = "FAIL" if failed else "PASS"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    try:
        manifest = load_manifest(args.manifest)
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "NOT_CHECKED", "errors": [str(exc)]}))
        return 2
    result = audit(manifest, args.target)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return {"PASS": 0, "FAIL": 1, "NOT_CHECKED": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
