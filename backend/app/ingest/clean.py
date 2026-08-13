from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

NULL_TOKENS = {"", "na", "n/a", "n.a.", "null", "none", "nan", "-", "--", "nil"}
RESERVED = {"select", "from", "where", "group", "order", "table", "column", "index", "case", "when"}
CURRENCY = re.compile(r"[$\u20ac\u00a3\u00a5\u20b9\s,_]")
PERCENT = re.compile(r"%\s*$")
DATE_FORMATS = [
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%m-%d-%Y",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%m/%d/%Y %H:%M",
]
DATE_NAME_HINT = re.compile(r"(date|time|day|month|year|_at|_on)$|^(date|time)", re.I)


@dataclass
class CoercionNote:
    column: str
    original_name: str
    action: str
    converted: int = 0
    failed: int = 0
    failure_examples: list[str] = field(default_factory=list)
    detail: str = ""


def clean_column_names(columns: list[str]) -> tuple[list[str], dict[str, str]]:
    cleaned: list[str] = []
    mapping: dict[str, str] = {}
    seen: dict[str, int] = {}
    for position, original in enumerate(columns):
        name = str(original).strip().lower()
        name = re.sub(r"[^\w]+", "_", name, flags=re.UNICODE).strip("_")
        name = re.sub(r"_+", "_", name)
        if not name:
            name = f"column_{position + 1}"
        if name[0].isdigit():
            name = f"c_{name}"
        if name in RESERVED:
            name = f"{name}_col"
        count = seen.get(name, 0)
        seen[name] = count + 1
        if count:
            name = f"{name}_{count + 1}"
        cleaned.append(name)
        mapping[name] = str(original)
    return cleaned, mapping


def _numeric_candidate(series: pd.Series) -> pd.Series:
    text = series.astype("object").where(series.notna(), None).astype(str).str.strip()
    text = text.mask(series.isna(), None)
    text = text.str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    is_percent = text.str.contains("%", na=False)
    text = text.str.replace(PERCENT, "", regex=True)
    text = text.str.replace(CURRENCY, "", regex=True)
    values = pd.to_numeric(text, errors="coerce")
    values = values.where(~is_percent, values / 100.0)
    return values


def _parse_dates(series: pd.Series, threshold: float = 0.8) -> pd.Series | None:
    non_null = series.dropna()
    if non_null.empty:
        return None
    best: pd.Series | None = None
    best_ratio = 0.0
    for fmt in DATE_FORMATS:
        parsed = pd.to_datetime(series, format=fmt, errors="coerce")
        ratio = parsed.notna().sum() / max(1, len(non_null))
        if ratio > best_ratio:
            best, best_ratio = parsed, ratio
    mixed = pd.to_datetime(series, errors="coerce", format="mixed", dayfirst=False)
    mixed_ratio = mixed.notna().sum() / max(1, len(non_null))
    if mixed_ratio > best_ratio:
        best, best_ratio = mixed, mixed_ratio
    return best if best_ratio >= threshold else None


def coerce_types(
    frame: pd.DataFrame, name_map: dict[str, str], numeric_threshold: float = 0.9
) -> tuple[pd.DataFrame, list[CoercionNote]]:
    """Convert text columns to numeric or date types, recording every value that failed."""
    notes: list[CoercionNote] = []
    output = frame.copy()

    for column in output.columns:
        series = output[column]
        if not (
            pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)
        ) or pd.api.types.is_bool_dtype(series):
            continue
        series = series.astype("object").where(series.notna(), None)
        series = series.mask(
            series.astype("object").astype(str).str.strip().str.lower().isin(NULL_TOKENS), None
        )
        non_null = series.dropna()
        if non_null.empty:
            output[column] = series
            notes.append(
                CoercionNote(column, name_map.get(column, column), "kept_text", detail="all null")
            )
            continue

        if DATE_NAME_HINT.search(column):
            # A column named like a date only has to parse mostly, not cleanly: broken values
            # are the point of the failure report.
            parsed = _parse_dates(series, threshold=0.6)
            if parsed is not None:
                failed_mask = parsed.isna() & series.notna()
                output[column] = parsed
                notes.append(
                    CoercionNote(
                        column,
                        name_map.get(column, column),
                        "date",
                        converted=int(parsed.notna().sum()),
                        failed=int(failed_mask.sum()),
                        failure_examples=_examples(series[failed_mask]),
                    )
                )
                continue

        numeric = _numeric_candidate(series)
        ratio = numeric.notna().sum() / len(non_null)
        if ratio >= numeric_threshold:
            failed_mask = numeric.isna() & series.notna()
            output[column] = numeric
            notes.append(
                CoercionNote(
                    column,
                    name_map.get(column, column),
                    "numeric",
                    converted=int(numeric.notna().sum()),
                    failed=int(failed_mask.sum()),
                    failure_examples=_examples(series[failed_mask]),
                )
            )
            continue

        parsed = _parse_dates(series)
        if parsed is not None:
            failed_mask = parsed.isna() & series.notna()
            output[column] = parsed
            notes.append(
                CoercionNote(
                    column,
                    name_map.get(column, column),
                    "date",
                    converted=int(parsed.notna().sum()),
                    failed=int(failed_mask.sum()),
                    failure_examples=_examples(series[failed_mask]),
                )
            )
            continue

        output[column] = series
        detail = ""
        if 0.2 < ratio < numeric_threshold:
            detail = f"{ratio:.0%} of values look numeric but the rest do not"
        notes.append(CoercionNote(column, name_map.get(column, column), "kept_text", detail=detail))

    return output, notes


def _examples(series: pd.Series, limit: int = 5) -> list[str]:
    return [str(v) for v in series.dropna().unique()[:limit]]
