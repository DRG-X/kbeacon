"""Export bounded, half-open slices of recorded numeric fields."""

import csv
import os
from collections.abc import Callable, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import duckdb
from lens_core.models import Contract

from lens_bags.fields import numeric_fields, read_numeric_rows
from lens_bags.index import IndexCancelled, IndexedBag, _connect
from lens_bags.reader import BagError

SliceFormat = Literal["csv", "parquet"]


class SliceExport(Contract):
    path: str
    format: SliceFormat
    start_ns: int
    end_ns: int
    rows: int
    field_counts: dict[str, int]


def _write_parquet(csv_file: Path, output: Path, fields: Sequence[str]) -> None:
    options = {
        "threads": "1",
        "memory_limit": "128MB",
        "autoinstall_known_extensions": "false",
        "autoload_known_extensions": "false",
    }
    with duckdb.connect(config=options) as db:
        db.execute("SET allowed_directories = ?", [[str(csv_file.parent.resolve())]])
        db.execute("SET enable_external_access = false")
        columns = {"timestamp_ns": "BIGINT", "topic": "VARCHAR"}
        columns.update(dict.fromkeys(fields, "DOUBLE"))
        db.read_csv(
            str(csv_file), columns=columns, header=True, auto_detect=False
        ).write_parquet(str(output), compression="zstd", row_group_size=8_192)


def export_slice(
    bag: IndexedBag,
    destination: str | Path,
    *,
    fields: Sequence[str],
    start_ns: int | None = None,
    end_ns: int | None = None,
    format: SliceFormat | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    maximum_rows: int | None = None,
) -> SliceExport:
    """Stream numeric fields to a new CSV or Parquet file without altering the bag.

    Timestamps retain exact nanoseconds. Numeric fields use binary64, missing
    and nonfinite cells are empty, and row order follows the source reader.
    """
    selections = numeric_fields(fields)
    destination = Path(destination)
    chosen = format or destination.suffix.removeprefix(".").lower()
    if chosen not in ("csv", "parquet"):
        raise BagError("Specify CSV or Parquet for the numeric slice")
    if os.path.lexists(destination):
        raise FileExistsError(f"Export destination already exists: {destination}")

    def check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise IndexCancelled("Bag slice export cancelled")

    check_cancelled()
    bag._check_source()
    with _connect(bag.index_path, read_only=True) as db:
        start, end = bag._range(db, start_ns, end_ns)
    labels = [item.selector for item in selections]
    field_counts = dict.fromkeys(labels, 0)
    rows = 0
    with TemporaryDirectory(
        prefix=".roslens-export-", dir=destination.parent
    ) as temporary:
        csv_file = Path(temporary).resolve() / "slice.csv"
        with csv_file.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["timestamp_ns", "topic", *labels])
            for timestamp, topic, values in read_numeric_rows(
                bag.source,
                selections,
                start,
                end,
                bag.ros_distro,
                bag.workspace,
                check_cancelled=check_cancelled,
            ):
                if maximum_rows is not None and rows >= maximum_rows:
                    raise BagError(
                        f"Export exceeds the {maximum_rows:,}-row limit. Select a narrower time range."
                    )
                writer.writerow([timestamp, topic, *values])
                rows += 1
                for label, value in zip(labels, values):
                    field_counts[label] += value is not None
        check_cancelled()
        output = csv_file
        if chosen == "parquet":
            output = csv_file.with_suffix(".parquet")
            _write_parquet(csv_file, output, labels)
        check_cancelled()
        bag._check_source()
        # Stage on the destination filesystem and publish without replacing another file.
        os.link(output, destination)
    return SliceExport(
        path=str(destination),
        format=chosen,
        start_ns=start,
        end_ns=end,
        rows=rows,
        field_counts=field_counts,
    )
