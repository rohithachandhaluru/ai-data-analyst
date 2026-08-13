from __future__ import annotations

import asyncio
import re
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from app.db.mongo import Repository
from app.ingest.clean import clean_column_names, coerce_types
from app.ingest.reader import IngestError, read_any
from app.profiling.profiler import profile_table
from app.sql.executor import connection, run_raw

MAX_TABLE_NAME = 60


def table_name_for(dataset_id: str, filename: str) -> str:
    stem = Path(filename).stem.lower()
    stem = re.sub(r"[^\w]+", "_", stem).strip("_") or "dataset"
    stem = stem[:MAX_TABLE_NAME]
    if stem[0].isdigit():
        stem = f"t_{stem}"
    return f"{stem}_{dataset_id[:8]}"


def load_dataframe(frame: pd.DataFrame, table: str) -> None:
    conn = connection()
    conn.register("_incoming", frame)
    try:
        conn.execute(f'CREATE OR REPLACE TABLE "{table}" AS SELECT * FROM _incoming')
    finally:
        conn.unregister("_incoming")


def ingest_file(path: Path, table: str, sheet: str | None = None) -> dict:
    """Synchronous ingestion: file on disk in, DuckDB table plus a profile out."""
    read = read_any(path, sheet)
    frame = read.frame
    if frame.empty:
        raise IngestError("The file parsed to zero rows.")

    cleaned_names, name_map = clean_column_names(list(frame.columns))
    frame.columns = cleaned_names
    frame, notes = coerce_types(frame, name_map)

    load_dataframe(frame, table)
    profile = profile_table(table, name_map)

    return {
        "table": table,
        "encoding": read.encoding,
        "delimiter": read.delimiter,
        "header_detected": read.header_detected,
        "sheet": read.sheet,
        "sheets": read.sheets,
        "column_map": name_map,
        "coercions": [asdict(note) for note in notes],
        "profile": profile,
    }


async def process_dataset(repo: Repository, dataset_id: str, path: str, table: str, sheet: str | None):
    await repo.update_dataset(dataset_id, {"status": "processing"})
    try:
        outcome = await asyncio.to_thread(ingest_file, Path(path), table, sheet)
    except Exception as err:
        await repo.update_dataset(
            dataset_id,
            {
                "status": "failed",
                "error": str(err),
                "finished_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        return

    profile = outcome.pop("profile")
    await repo.save_profile(
        {
            "dataset_id": dataset_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            **profile,
        }
    )
    await repo.update_dataset(
        dataset_id,
        {
            "status": "ready",
            "table": table,
            "row_count": profile["row_count"],
            "column_count": profile["column_count"],
            "ingestion": outcome,
            "finished_at": datetime.now(timezone.utc).isoformat(),
        },
    )


def drop_table(table: str) -> None:
    run_raw(f'DROP TABLE IF EXISTS "{table}"')
