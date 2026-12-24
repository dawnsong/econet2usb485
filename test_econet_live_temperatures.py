import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from econet_live_temperatures import (
    TANK_TEMPERATURE_DATAPOINTS,
    TEMPERATURE_DATAPOINTS,
    build_parser,
    latest_run_id,
    load_temperature_series,
    selected_datapoints,
)
from econet_storage import connect_database, create_run, record_reading


class EcoNetLiveTemperatureTests(unittest.TestCase):
    def test_tank_temperature_series_are_opt_in(self) -> None:
        args = build_parser().parse_args([])
        self.assertFalse(args.include_tank_temperatures)
        self.assertEqual(selected_datapoints(args.include_tank_temperatures), TEMPERATURE_DATAPOINTS)

        args = build_parser().parse_args(["--include-tank-temperatures"])
        self.assertTrue(args.include_tank_temperatures)
        self.assertEqual(
            selected_datapoints(args.include_tank_temperatures),
            TEMPERATURE_DATAPOINTS + TANK_TEMPERATURE_DATAPOINTS,
        )

    def test_plot_defaults_to_one_hour(self) -> None:
        self.assertEqual(build_parser().parse_args([]).window_minutes, 60.0)

    def test_loads_default_and_optional_temperature_series_for_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "readings.sqlite3"
            connection = connect_database(database_path, create=True)
            try:
                run_id = create_run(connection, "COM3", 38400, 0x1280, 0x340, 30, 1.5)
                self.assertEqual(latest_run_id(connection), run_id)
                all_datapoints = TEMPERATURE_DATAPOINTS + TANK_TEMPERATURE_DATAPOINTS
                for index, datapoint in enumerate(all_datapoints):
                    record_reading(
                        connection,
                        run_id,
                        datapoint,
                        datapoint,
                        str(70.0 + index),
                    )
                record_reading(connection, run_id, "FAN_CTRL", "Fan speed", "High")

                series = load_temperature_series(
                    connection,
                    run_id,
                    datetime.now(timezone.utc) - timedelta(minutes=1),
                )
                self.assertEqual(set(series), set(TEMPERATURE_DATAPOINTS))
                self.assertEqual(
                    {datapoint: values[0][1] for datapoint, values in series.items()},
                    {
                        "AMBIENTT": 70.0,
                        "EVAPTEMP": 71.0,
                        "SUCTIONT": 72.0,
                        "DISCTEMP": 73.0,
                    },
                )

                expanded_series = load_temperature_series(
                    connection,
                    run_id,
                    datetime.now(timezone.utc) - timedelta(minutes=1),
                    include_tank_temperatures=True,
                )
                self.assertEqual(set(expanded_series), set(all_datapoints))
                self.assertEqual(
                    {datapoint: values[0][1] for datapoint, values in expanded_series.items()},
                    {
                        "AMBIENTT": 70.0,
                        "EVAPTEMP": 71.0,
                        "SUCTIONT": 72.0,
                        "DISCTEMP": 73.0,
                        "WHTRSETP": 74.0,
                        "UPHTRTMP": 75.0,
                    },
                )
            finally:
                connection.close()


if __name__ == "__main__":
    unittest.main()
