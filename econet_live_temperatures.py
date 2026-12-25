#!/usr/bin/env python3
"""Live-plot EcoNet water-heater temperatures from the monitor SQLite database."""

from __future__ import annotations

import argparse
import math
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from econet_monitor import DEFAULT_DATAPOINTS
from econet_storage import DEFAULT_DATABASE_PATH, connect_database

TEMPERATURE_DATAPOINTS = (
    "AMBIENTT",
    "EVAPTEMP",
    "SUCTIONT",
    "DISCTEMP",
)
TANK_TEMPERATURE_DATAPOINTS = ("WHTRSETP", "UPHTRTMP")


def selected_datapoints(include_tank_temperatures: bool) -> tuple[str, ...]:
    if include_tank_temperatures:
        return TEMPERATURE_DATAPOINTS + TANK_TEMPERATURE_DATAPOINTS
    return TEMPERATURE_DATAPOINTS


def positive_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("value must be a positive number") from exc
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("value must be a positive number")
    return number


def parse_start_time(value: str) -> datetime:
    try:
        start_time = datetime.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "start time must be ISO 8601, e.g. 2026-12-25T10:00:00"
        ) from exc
    return start_time.astimezone()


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
        help="monitor run to plot (default: follow the most recent run)",
    )
    parser.add_argument(
        "--window-minutes",
        type=positive_float,
        default=60.0,
        help="time window duration (default: 60 minutes)",
    )
    parser.add_argument(
        "--start-time",
        type=parse_start_time,
        help="fixed window start in local time (ISO 8601; default: rolling window)",
    )
    parser.add_argument(
        "--refresh-seconds",
        type=positive_float,
        default=2.0,
        help="seconds between database refreshes (default: 2)",
    )
    parser.add_argument(
        "--include-tank-temperatures",
        action="store_true",
        help="also plot WHTRSETP (target) and UPHTRTMP (upper tank)",
    )
    return parser


def latest_run_id(connection: sqlite3.Connection) -> str | None:
    row = connection.execute(
        """
        SELECT run_id
        FROM monitor_runs
        ORDER BY started_at DESC, run_id DESC
        LIMIT 1
        """
    ).fetchone()
    return None if row is None else str(row["run_id"])


def load_temperature_series(
    connection: sqlite3.Connection,
    run_id: str,
    start_time: datetime,
    include_tank_temperatures: bool = False,
    end_time: datetime | None = None,
) -> dict[str, list[tuple[datetime, float]]]:
    datapoints = selected_datapoints(include_tank_temperatures)
    series = {datapoint: [] for datapoint in datapoints}
    placeholders = ", ".join("?" for _ in datapoints)
    query = f"""
        SELECT timestamp, datapoint, value
        FROM readings
        WHERE run_id = ?
          AND timestamp >= ?
          AND status = 'ok'
          AND datapoint IN ({placeholders})
    """
    parameters: list[object] = [
        run_id,
        start_time.astimezone(timezone.utc).isoformat(timespec="microseconds"),
        *datapoints,
    ]
    if end_time is not None:
        query += " AND timestamp < ?"
        parameters.append(end_time.astimezone(timezone.utc).isoformat(timespec="microseconds"))
    query += " ORDER BY timestamp, reading_id"
    rows = connection.execute(query, parameters)
    for row in rows:
        try:
            value = float(row["value"])
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            series[row["datapoint"]].append(
                (datetime.fromisoformat(row["timestamp"]), value)
            )
    return series


def run_live_plot(
    connection: sqlite3.Connection,
    run_id: str | None,
    window_minutes: float,
    refresh_seconds: float,
    include_tank_temperatures: bool = False,
    start_time: datetime | None = None,
) -> None:
    try:
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
        from matplotlib.animation import FuncAnimation
    except ImportError as exc:
        raise RuntimeError(
            "Live plotting requires matplotlib; install dependencies from requirements.txt"
        ) from exc

    datapoints = selected_datapoints(include_tank_temperatures)
    figure, axis = plt.subplots(figsize=(12, 6))
    local_timezone = datetime.now().astimezone().tzinfo
    lines = {
        datapoint: axis.plot(
            [],
            [],
            marker=".",
            linewidth=1.5,
            label=f"{datapoint} - {DEFAULT_DATAPOINTS[datapoint]}",
        )[0]
        for datapoint in datapoints
    }
    axis.set_xlabel("Time (local)")
    axis.set_ylabel("Temperature (deg F)")
    axis.xaxis.set_major_formatter(
        mdates.DateFormatter("%H:%M:%S", tz=local_timezone)
    )
    axis.grid(True, alpha=0.3)
    axis.legend()

    def update(_frame: int) -> tuple:
        now = datetime.now(timezone.utc)
        if start_time is None:
            window_start = now - timedelta(minutes=window_minutes)
            window_end = now
        else:
            window_start = start_time
            window_end = start_time + timedelta(minutes=window_minutes)
        selected_run_id = run_id or latest_run_id(connection)
        if selected_run_id is None:
            axis.set_title("Waiting for a monitor run...")
            for line in lines.values():
                line.set_data([], [])
            axis.set_xlim(window_start, now)
            return tuple(lines.values())

        series = load_temperature_series(
            connection,
            selected_run_id,
            window_start,
            include_tank_temperatures,
            window_end if start_time is not None else None,
        )
        values: list[float] = []
        for datapoint, line in lines.items():
            readings = series[datapoint]
            line.set_data(
                [reading[0] for reading in readings],
                [reading[1] for reading in readings],
            )
            values.extend(reading[1] for reading in readings)

        axis.set_title(f"Water-heater temperatures - run {selected_run_id}")
        axis.set_xlim(window_start, window_end)
        if values:
            lower, upper = min(values), max(values)
            padding = max((upper - lower) * 0.1, 0.5)
            axis.set_ylim(lower - padding, upper + padding)
        else:
            axis.set_ylim(0, 1)
        return tuple(lines.values())

    animation = FuncAnimation(
        figure,
        update,
        interval=max(100, round(refresh_seconds * 1000)),
        blit=False,
        cache_frame_data=False,
    )
    update(0)
    plt.show()


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        connection = connect_database(args.database, create=True)
    except (sqlite3.Error, OSError) as exc:
        print(f"Database error: {exc}", file=sys.stderr)
        return 1

    try:
        if args.run_id is not None:
            exists = connection.execute(
                "SELECT 1 FROM monitor_runs WHERE run_id = ?",
                (args.run_id,),
            ).fetchone()
            if exists is None:
                raise ValueError(f"No monitor run found with ID {args.run_id}")
        datapoints = selected_datapoints(args.include_tank_temperatures)
        print(f"Plotting {', '.join(datapoints)}. Close the chart window to stop.")
        run_live_plot(
            connection,
            args.run_id,
            args.window_minutes,
            args.refresh_seconds,
            args.include_tank_temperatures,
            args.start_time,
        )
        return 0
    except (sqlite3.Error, OSError, RuntimeError, ValueError) as exc:
        print(f"Live plot error: {exc}", file=sys.stderr)
        return 1
    finally:
        connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
