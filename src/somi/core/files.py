from pathlib import Path
from tempfile import NamedTemporaryFile


def atomic_write(path: Path, text: str) -> None:
    with NamedTemporaryFile(
        mode="w", newline="\n", dir=path.parent, encoding="utf-8", delete=False
    ) as f:
        f.write(text)
    Path(f.name).replace(path)
