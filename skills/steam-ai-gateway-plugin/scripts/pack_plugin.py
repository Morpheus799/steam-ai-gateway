#!/usr/bin/env python3
"""Validate and pack a Steam AI Gateway plugin source directory into a .zip archive."""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

MAX_ZIP_ENTRIES = 200
MAX_ZIP_FILE_BYTES = 4 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 20 * 1024 * 1024
MAX_ICON_BYTES = 256 * 1024


def validate_icon(src_dir: Path) -> None:
    ico = src_dir / "icon.ico"
    png = src_dir / "icon.png"
    if ico.is_file() and png.is_file():
        print(
            "[WARN] Both icon.ico and icon.png exist; PluginRegistry prioritizes icon.ico.",
            file=sys.stderr,
        )
    for icon_path, magic, label in (
        (ico, b"\x00\x00\x01\x00", "ICO"),
        (png, b"\x89PNG\r\n\x1a\n", "PNG"),
    ):
        if not icon_path.is_file():
            continue
        raw = icon_path.read_bytes()
        if not raw or len(raw) > MAX_ICON_BYTES:
            raise ValueError(f"{icon_path.name} size {len(raw)} exceeds limit {MAX_ICON_BYTES}")
        if not raw.startswith(magic):
            raise ValueError(f"{icon_path.name} does not start with a valid {label} header")
        if icon_path.name == "icon.ico" and len(raw) > 32 * 1024:
            print(
                f"[WARN] icon.ico is {len(raw)} bytes; consider replacing with a 64x64 icon.png.",
                file=sys.stderr,
            )


def pack_plugin(src_dir: Path, out_zip: Path) -> None:
    if not src_dir.is_dir():
        raise ValueError(f"Source directory does not exist: {src_dir}")
    main_py = src_dir / "main.py"
    if not main_py.is_file():
        raise ValueError(f"Missing required root entry file: {main_py}")
    if "def create_plugin" not in main_py.read_text(encoding="utf-8"):
        raise ValueError(f"main.py does not define create_plugin(): {main_py}")

    validate_icon(src_dir)

    files: list[Path] = []
    total_raw = 0
    for path in sorted(src_dir.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Symlinks are forbidden in plugin archives: {path}")
        if not path.is_file():
            continue
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        size = path.stat().st_size
        if size > MAX_ZIP_FILE_BYTES:
            raise ValueError(f"File exceeds {MAX_ZIP_FILE_BYTES} bytes: {path} ({size} bytes)")
        total_raw += size
        files.append(path)

    if len(files) > MAX_ZIP_ENTRIES:
        raise ValueError(f"Entry count {len(files)} exceeds limit {MAX_ZIP_ENTRIES}")
    if total_raw > MAX_ZIP_TOTAL_BYTES:
        raise ValueError(f"Total raw size {total_raw} exceeds limit {MAX_ZIP_TOTAL_BYTES}")

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file_path in files:
            arcname = file_path.relative_to(src_dir).as_posix()
            zf.write(file_path, arcname)

    print(
        f"Packed {out_zip} ({out_zip.stat().st_size} bytes, "
        f"{len(files)} files, raw {total_raw} bytes)"
    )
    with zipfile.ZipFile(out_zip, "r") as zf:
        for info in sorted(zf.infolist(), key=lambda i: -i.compress_size):
            print(f"  {info.filename}: raw={info.file_size}, compressed={info.compress_size}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate and pack a Steam AI Gateway zip plugin.")
    parser.add_argument("src_dir", type=Path, help="Plugin source directory (e.g. plugins/_my_src)")
    parser.add_argument("out_zip", type=Path, help="Output zip path (e.g. plugins/my_plugin.zip)")
    args = parser.parse_args()
    try:
        pack_plugin(args.src_dir, args.out_zip)
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
