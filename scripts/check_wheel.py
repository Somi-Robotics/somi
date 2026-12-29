"""Compare a built wheel with the package tree without importing any plugins."""

import sys
from pathlib import Path
from zipfile import ZipFile


def check(wheel: Path) -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    expected = {
        p.relative_to(src).as_posix()
        for p in (src / "somi").rglob("*")
        if p.is_file()
        and (
            p.suffix in {".py", ".yaml", ".xml", ".json", ".css", ".html", ".js", ".typed"}
            or ("templates" in p.parts and (p.name == ".gitkeep" or p.suffix == ".md"))
        )
    }
    with ZipFile(wheel) as package:
        files = set(package.namelist())
        extra = {
            name
            for name in files - expected
            if name.startswith("somi/") and name.endswith((".py", ".yaml", ".xml", ".js"))
        }
        if extra:
            raise SystemExit("Stale package files: " + ", ".join(sorted(extra)))
        missing = expected - files
        if missing:
            raise SystemExit("Missing package files: " + ", ".join(sorted(missing)))
        if any(
            {"vendor", "menagerie", "internal", "_resources", ".env"} & set(Path(name).parts)
            for name in files
        ):
            raise SystemExit("Unexpected private, cached or duplicated resources")
        for name in expected:
            if package.read(name) != (src / name).read_bytes():
                raise SystemExit(f"Out-of-date package file: {name}")
    print(f"Verified {len(expected)} package files")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
