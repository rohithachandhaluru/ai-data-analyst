from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path

import chardet
import pandas as pd

SAMPLE_BYTES = 200_000
CANDIDATE_DELIMITERS = [",", ";", "\t", "|"]


class IngestError(Exception):
    pass


@dataclass
class ReadResult:
    frame: pd.DataFrame
    encoding: str | None = None
    delimiter: str | None = None
    header_detected: bool = True
    sheet: str | None = None
    sheets: list[str] = field(default_factory=list)


def detect_encoding(path: Path) -> str:
    raw = path.read_bytes()[:SAMPLE_BYTES]
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    try:
        raw.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    guess = chardet.detect(raw)
    encoding = (guess.get("encoding") or "latin-1").lower()
    confidence = guess.get("confidence") or 0
    return encoding if confidence >= 0.5 else "latin-1"


def detect_delimiter(sample: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters="".join(CANDIDATE_DELIMITERS))
        return dialect.delimiter
    except csv.Error:
        pass
    lines = [line for line in sample.splitlines() if line.strip()][:20]
    if not lines:
        return ","
    best, best_score = ",", -1.0
    for delimiter in CANDIDATE_DELIMITERS:
        counts = [line.count(delimiter) for line in lines]
        if min(counts) == 0:
            continue
        spread = max(counts) - min(counts)
        score = sum(counts) / len(counts) - spread
        if score > best_score:
            best, best_score = delimiter, score
    return best


def _looks_like_header(row: list[str], following: pd.DataFrame) -> bool:
    """A header row is text where at least one later row of the same column is not."""
    if any(cell is None or str(cell).strip() == "" for cell in row):
        return False
    if len(set(str(c).strip().lower() for c in row)) != len(row):
        return False
    text_cells = sum(1 for cell in row if not _is_number(cell))
    if text_cells < max(1, len(row) // 2):
        return False
    if following.empty:
        return True
    numeric_below = 0
    for index, cell in enumerate(row):
        if _is_number(cell):
            continue
        column = following.iloc[:, index].dropna().head(20)
        if len(column) and all(_is_number(v) for v in column):
            numeric_below += 1
    return numeric_below > 0 or text_cells == len(row)


def _is_number(value) -> bool:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return True
    try:
        float(str(value).replace(",", "").strip())
        return True
    except (TypeError, ValueError):
        return False


def read_csv(path: Path) -> ReadResult:
    encoding = detect_encoding(path)
    with path.open("r", encoding=encoding, errors="replace", newline="") as handle:
        sample = handle.read(SAMPLE_BYTES)
    if not sample.strip():
        raise IngestError("The file is empty.")
    delimiter = detect_delimiter(sample)

    probe = pd.read_csv(
        io.StringIO(sample),
        sep=delimiter,
        header=None,
        nrows=25,
        dtype=str,
        engine="python",
        on_bad_lines="skip",
    )
    if probe.empty:
        raise IngestError("No rows could be parsed from the file.")

    first_row = [None if pd.isna(v) else v for v in probe.iloc[0].tolist()]
    header_detected = _looks_like_header(first_row, probe.iloc[1:])

    frame = pd.read_csv(
        path,
        sep=delimiter,
        encoding=encoding,
        header=0 if header_detected else None,
        dtype=str,
        engine="python",
        on_bad_lines="skip",
        skip_blank_lines=True,
    )
    if not header_detected:
        frame.columns = [f"column_{i + 1}" for i in range(frame.shape[1])]
    return ReadResult(
        frame=frame,
        encoding=encoding,
        delimiter=delimiter,
        header_detected=header_detected,
    )


def excel_sheets(path: Path) -> list[str]:
    engine = "xlrd" if path.suffix.lower() == ".xls" else "openpyxl"
    with pd.ExcelFile(path, engine=engine) as book:
        return list(book.sheet_names)


def read_excel(path: Path, sheet: str | None = None) -> ReadResult:
    engine = "xlrd" if path.suffix.lower() == ".xls" else "openpyxl"
    with pd.ExcelFile(path, engine=engine) as book:
        sheets = list(book.sheet_names)
        if sheet is not None and sheet not in sheets:
            raise IngestError(f"Sheet '{sheet}' is not in this workbook. Found: {', '.join(sheets)}")
        chosen = sheet or _widest_sheet(book, sheets)
        probe = pd.read_excel(book, sheet_name=chosen, header=None, nrows=25, dtype=str)
        if probe.empty:
            raise IngestError(f"Sheet '{chosen}' has no rows.")
        first_row = [None if pd.isna(v) else v for v in probe.iloc[0].tolist()]
        header_detected = _looks_like_header(first_row, probe.iloc[1:])
        frame = pd.read_excel(
            book, sheet_name=chosen, header=0 if header_detected else None, dtype=str
        )
    if not header_detected:
        frame.columns = [f"column_{i + 1}" for i in range(frame.shape[1])]
    return ReadResult(frame=frame, sheet=chosen, sheets=sheets, header_detected=header_detected)


def _widest_sheet(book: pd.ExcelFile, sheets: list[str]) -> str:
    best, best_cells = sheets[0], -1
    for name in sheets:
        probe = pd.read_excel(book, sheet_name=name, header=None, nrows=50, dtype=str)
        cells = int(probe.notna().sum().sum())
        if cells > best_cells:
            best, best_cells = name, cells
    return best


def read_any(path: Path, sheet: str | None = None) -> ReadResult:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return read_csv(path)
    if suffix in {".xls", ".xlsx"}:
        return read_excel(path, sheet)
    raise IngestError(f"Unsupported file type: {suffix or 'unknown'}. Use CSV, XLS or XLSX.")
