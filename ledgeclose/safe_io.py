"""Safe file handling at the edges: spreadsheet-safe CSV cells on the way out, and zip input on the way in."""
from __future__ import annotations

import re
import tempfile
import zipfile
from pathlib import Path

import pandas as pd

_NUM = re.compile(r"^-?\d+(\.\d+)?([eE][-+]?\d+)?$")
_RISKY = ("=", "+", "-", "@", "\t", "\r")
MAX_UNZIPPED = 2 * 1024**3  # 2 GiB


def cell(v):
    """A text cell a spreadsheet would run as a formula gets a leading apostrophe. Numbers pass unchanged."""
    if isinstance(v, str) and v.startswith(_RISKY) and not _NUM.match(v):
        return "'" + v
    return v


def frame(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in df.columns:
        if not pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c]):
            df[c] = df[c].map(cell)
    return df


def open_input(path: Path) -> Path:
    """A data folder as given, or a .zip extracted to a temp folder. Rejects entries that would land outside it
    (absolute paths, '..'), links, and archives that unpack to more than 2 GiB. A zip holding one top folder
    is read from inside that folder."""
    if path.is_dir() or path.suffix.lower() != ".zip":
        return path
    if not path.is_file():
        raise ValueError(f"{path} does not exist")
    dest = Path(tempfile.mkdtemp(prefix="ledgeclose-in-"))
    with zipfile.ZipFile(path) as z:
        infos = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/")]
        if sum(i.file_size for i in infos) > MAX_UNZIPPED:
            raise ValueError(f"{path} unpacks to more than 2 GiB")
        for i in infos:
            name = Path(i.filename)
            if name.is_absolute() or ".." in name.parts or (i.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"{path}: unsafe entry {i.filename!r}")
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as src, open(target, "wb") as dst:
                dst.write(src.read())
    tops = [p for p in dest.iterdir() if not p.name.startswith(".")]
    return tops[0] if len(tops) == 1 and tops[0].is_dir() else dest
