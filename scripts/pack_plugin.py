import argparse
import zipfile
from pathlib import Path


def pack_plugin(source_dir: Path, output_zip: Path) -> int:
    src = source_dir.resolve()
    if not src.is_dir():
        raise ValueError(f"Plugin source directory does not exist: {src}")
    if not (src / "main.py").is_file():
        raise ValueError(f"Plugin source directory must contain 'main.py': {src}")

    output_zip.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(src.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(src)
            if "__pycache__" in rel.parts or file_path.suffix == ".pyc":
                continue
            zf.write(file_path, arcname=rel.as_posix())
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="Pack a plugin directory into a .zip archive")
    parser.add_argument("source_dir", type=Path, help="Plugin source directory containing main.py")
    parser.add_argument("output_zip", type=Path, help="Output .zip file path")
    args = parser.parse_args()
    count = pack_plugin(args.source_dir, args.output_zip)
    print(f"Packed {count} files into {args.output_zip}")


if __name__ == "__main__":
    main()
