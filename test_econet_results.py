import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from econet_monitor import monitor
from econet_results import main as results_main
from econet_results import query_readings, save_plot
from econet_storage import (
    connect_database,
    create_run,
    finish_run,
    record_reading,
)


class EcoNetResultsTests(unittest.TestCase):
    def test_monitor_saves_each_poll_and_closes_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "readings.sqlite3"
            serial_context = MagicMock()
            serial_context.__enter__.return_value = MagicMock()
            output = io.StringIO()
            with (
                patch("econet_monitor.serial.Serial", return_value=serial_context),
                patch("econet_monitor.read_datapoint", return_value="122.5"),
                patch("econet_monitor.time.sleep", side_effect=[None, KeyboardInterrupt]),
                redirect_stdout(output),
                self.assertRaises(KeyboardInterrupt),
            ):
                monitor(
                    "COM3",
                    38400,
                    0x1280,
                    0x340,
                    3600,
                    1.5,
                    ("UPHTRTMP",),
                    database_path,
                )

            self.assertIn("UPHTRTMP: 122.5 (Upper tank temperature)", output.getvalue())
            connection = connect_database(database_path)
            try:
                run = connection.execute("SELECT run_id, ended_at FROM monitor_runs").fetchone()
                rows = query_readings(connection, run["run_id"])
                self.assertIsNotNone(run["ended_at"])
                self.assertEqual([(row["datapoint"], row["value"]) for row in rows], [
                    ("UPHTRTMP", "122.5")
                ])
            finally:
                connection.close()

    def test_monitor_readings_persist_with_status_and_can_be_queried(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "readings.sqlite3"
            connection = connect_database(database_path, create=True)
            run_id = create_run(connection, "COM3", 38400, 0x1280, 0x340, 30, 1.5)
            record_reading(connection, run_id, "UPHTRTMP", "Upper temperature", "122.5")
            record_reading(connection, run_id, "UPHTRTMP", "Upper temperature", None)
            record_reading(connection, run_id, "CUSTOM", "Custom datapoint", "device returned NAK")
            finish_run(connection, run_id)
            connection.close()

            connection = connect_database(database_path)
            try:
                rows = query_readings(connection, run_id)
                self.assertEqual([row["status"] for row in rows], ["ok", "no_response", "nak"])
                self.assertEqual(
                    [row["datapoint"] for row in query_readings(
                        connection, run_id, ("UPHTRTMP",), limit=1
                    )],
                    ["UPHTRTMP"],
                )
            finally:
                connection.close()

    def test_plot_saves_numeric_readings_to_png(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "readings.sqlite3"
            output_path = Path(temporary_directory) / "plot.png"
            connection = connect_database(database_path, create=True)
            try:
                run_id = create_run(connection, "COM3", 38400, 0x1280, 0x340, 30, 1.5)
                record_reading(connection, run_id, "UPHTRTMP", "Upper temperature", "122.5")
                rows = query_readings(connection, run_id)
                self.assertEqual(save_plot(rows, output_path, run_id), 1)
                self.assertEqual(output_path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            finally:
                connection.close()

    def test_results_cli_queries_database_as_csv(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "readings.sqlite3"
            connection = connect_database(database_path, create=True)
            try:
                run_id = create_run(connection, "COM3", 38400, 0x1280, 0x340, 30, 1.5)
                record_reading(connection, run_id, "UPHTRTMP", "Upper temperature", "122.5")
            finally:
                connection.close()

            output = io.StringIO()
            with (
                patch(
                    "sys.argv",
                    ["econet_results.py", "--database", str(database_path), "--datapoints", "UPHTRTMP"],
                ),
                redirect_stdout(output),
            ):
                self.assertEqual(results_main(), 0)
            self.assertIn("UPHTRTMP", output.getvalue())
            self.assertIn("122.5", output.getvalue())


if __name__ == "__main__":
    unittest.main()
