#!/usr/bin/env python3
"""Query or plot readings saved by econet_monitor.py."""

from __future__ import annotations

import argparse
import csv
import math
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import TextIO

from econet_storage import DEFAULT_DATABASE_PATH, connect_database


def parse_datapoints(value: str) -> tuple[str, ...]:
    datapoints = tuple(name.strip().upper() for name in value.split(",") if name.strip())
    if not datapoints:
        raise argparse.ArgumentTypeError("provide at least one datapoint name")
    if any(not name.isascii() or not 1 <= len(name) <= 8 for name in datapoints):
        raise argparse.ArgumentTypeError("datapoint names must be 1-8 ASCII characters")
    return datapoints


def positive_int(value: str) -> int:
    try:
        limit = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("limit must be a positive integer") from exc
    if limit <= 0:
        raise argparse.ArgumentTypeError("limit must be a positive integer")
    return limit


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE_PATH,
        help=f"SQLite database path (default: {DEFAULT_DATABASE_PATH})",
    )
    parser.add_argument(
        "--run-id",
        help="monitor launch to query (default: most recent launch)",
    )
    parser.add_argument(
        "--datapoints",
        type=parse_datapoints,
        help="comma-separated datapoint IDs to include",
    )
    parser.add_argument(
        "--limit",
        type=positive_int,
        help="include only the most recent N readings",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list-runs", action="store_true", help="list recorded monitor launches")
    mode.add_argument(
        "--plot",
        type=Path,
        metavar="PNG",
        help="save a plot of numeric readings to this PNG file",
    )
    return parser


def list_runs(
    connection: sqlite3.Connection,
    output: TextIO | None = None,
) -> None:
    rows = connection.execute(
        """
        SELECT run_id, started_at, ended_at, port, baud, dst_address, src_address
        FROM monitor_runs
        ORDER BY started_at DESC, run_id DESC
        """
    )
    writer = csv.writer(output if output is not None else sys.stdout)
    writer.writerow(
        ("run_id", "started_at", "ended_at", "port", "baud", "dst_address", "src_address")
    )
    writer.writerows(tuple(row) for row in rows)


def select_run_id(connection: sqlite3.Connection, requested_run_id: str | None) -> str:
    if requested_run_id is not None:
        row = connection.execute(
            "SELECT run_id FROM monitor_runs WHERE run_id = ?",
            (requested_run_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"No monitor run found with ID {requested_run_id}")
        return str(row["run_id"])

    row = connection.execute(
        """
        SELECT run_id FROM monitor_runs
        ORDER BY started_at DESC, run_id DESC
        LIMIT 1
        """
    ).fetchone()
    if row is None:
        raise ValueError("No monitor runs have been recorded")
    return str(row["run_id"])


def query_readings(
    connection: sqlite3.Connection,
    run_id: str,
    datapoints: tuple[str, ...] | None = None,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    query = """
        SELECT run_id, timestamp, datapoint, description, value, status
        FROM readings
        WHERE run_id = ?
    """
    parameters: list[object] = [run_id]
    if datapoints:
        placeholders = ", ".join("?" for _ in datapoints)
        query += f" AND datapoint IN ({placeholders})"
        parameters.extend(datapoints)
    if limit is not None:
        query += " ORDER BY timestamp DESC, reading_id DESC LIMIT ?"
        parameters.append(limit)
        rows = list(connection.execute(query, parameters))
        rows.reverse()
        return rows
    query += " ORDER BY timestamp, reading_id"
    return list(connection.execute(query, parameters))


def print_readings(
    rows: list[sqlite3.Row],
    output: TextIO | None = None,
) -> None:
    writer = csv.writer(output if output is not None else sys.stdout)
    writer.writerow(("run_id", "timestamp", "datapoint", "description", "value", "status"))
    writer.writerows(
        (
            row["run_id"],
            row["timestamp"],
            row["datapoint"],
            row["description"],
            row["value"] if row["value"] is not None else "",
            row["status"],
        )
        for row in rows
    )


def save_plot(
    rows: list[sqlite3.Row],
    output_path: Path,
    run_id: str,
) -> int:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise RuntimeError("Plotting requires matplotlib; install dependencies from requirements.txt") from exc

    series: dict[str, list[tuple[datetime, float, str]]] = defaultdict(list)
    for row in rows:
        if row["value"] is None:
            continue
        try:
            value = float(row["value"])
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        timestamp = datetime.fromisoformat(row["timestamp"])
        series[row["datapoint"]].append((timestamp, value, row["description"]))

    if not series:
        raise ValueError("No numeric readings are available to plot for this selection")

    figure, axis = plt.subplots(figsize=(12, 6))
    for datapoint, datapoint_rows in sorted(series.items()):
        axis.plot(
            [row[0] for row in datapoint_rows],
            [row[1] for row in datapoint_rows],
            marker=".",
            linewidth=1,
            label=f"{datapoint} - {datapoint_rows[0][2]}",
        )
    axis.set_title(f"EcoNet readings for run {run_id}")
    axis.set_xlabel("Time (UTC)")
    axis.set_ylabel("Value")
    axis.grid(True, alpha=0.3)
    axis.legend()
    figure.autofmt_xdate()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(figure)
    return len(series)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        connection = connect_database(args.database)
    except (sqlite3.Error, OSError) as exc:
        print(f"Database error: {exc}", file=sys.stderr)
        return 1

    try:
        if args.list_runs:
            list_runs(connection)
            return 0

        run_id = select_run_id(connection, args.run_id)
        rows = query_readings(connection, run_id, args.datapoints, args.limit)
        if not rows:
            raise ValueError(f"No readings found for run {run_id}")
        if args.plot:
            datapoint_count = save_plot(rows, args.plot, run_id)
            print(f"Saved plot for {datapoint_count} datapoint(s) to {args.plot}")
        else:
            print_readings(rows)
        return 0
    except (sqlite3.Error, OSError, RuntimeError, ValueError) as exc:
        print(f"Query error: {exc}", file=sys.stderr)
        return 1
    finally:
        connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
