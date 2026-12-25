# econet2usb485
Debug/monitor Rheem hybrid/Proterra water heater diagnostics

* copilot prompts to generate the required python codes: 

# References
* https://github.com/esphome-econet/esphome-econet
* https://www.amazon.com/dp/B0HFKLQ5DX?ref=ppx_yo2ov_dt_b_fed_asin_title

## Read-only Python monitor

`econet_monitor.py` polls the known read-capable datapoints from the upstream Rheem heat-pump water-heater profile, including telemetry, device settings, product, alarm, and software diagnostics, over a USB-to-RS485 serial adapter. `DEFAULT_DATAPOINTS` maps each EcoNet datapoint ID to a description; the monitor polls the dictionary keys. It only sends EcoNet read requests; it does not send heater-control or configuration writes. EcoNet does not provide a datapoint-enumeration command, so the default list is a fixed heat-pump profile, not an automatically detected per-model list. Some points may not be supported by every heater or firmware.

The defaults follow the referenced ESPHome integration: 38400 baud, heater address `0x1280`, and client address `0x340`. Install the dependency and run it from PowerShell:

```powershell
py -m pip install -r requirements.txt
py .\econet_monitor.py --port COM3
```

Replace `COM3` with the COM port shown for your adapter in Windows Device Manager. You can override addresses or the polling list, for example:

```powershell
py .\econet_monitor.py --port COM3 --datapoints UPHTRTMP,LOHTRTMP,POWRWATT
```

Each successful monitor launch is recorded as a separate run in `econet_results.sqlite3` beside the scripts. Every poll is committed to SQLite, including timeouts and NAK responses. Use `--database` on either script to choose another database file.

Query the most recent run as CSV, list saved runs, or plot numeric datapoints:

```powershell
py .\econet_results.py --datapoints UPHTRTMP,LOHTRTMP
py .\econet_results.py --list-runs
py .\econet_results.py --run-id RUN_ID_FROM_LIST --datapoints UPHTRTMP,LOHTRTMP --plot .\temperatures.png
```

`--plot` saves a PNG; non-numeric values such as text labels and NAKs are omitted from charts. If `--run-id` is omitted, the query script uses the most recent launch.

For a live rolling chart of the compressor-cycle temperatures, target setpoint, and upper tank temperature, start the monitor and then run:

```powershell
py .\econet_live_temperatures.py
```

The chart follows the latest monitor run, refreshes every two seconds, shows the previous hour by default, and labels the x-axis in local time. To plot a fixed historical or future-started window, provide `--start-time` in local ISO 8601 time; `--window-minutes` sets its duration. For example:

```powershell
py .\econet_live_temperatures.py --start-time 2026-12-25T10:00:00 --window-minutes 60
```

It plots the four compressor-cycle temperatures by default; pass `--include-tank-temperatures` to add the target setpoint (`WHTRSETP`) and upper tank temperature (`UPHTRTMP`). Use `--run-id`, `--refresh-seconds`, `--window-minutes`, or `--database` to customize it.

The script assumes a USB-RS485 adapter that presents a serial port and automatically handles RS485 transmit/receive direction. Amazon's product page was not accessible to verify this adapter's exact wiring or direction-control features. Connect the appliance's RJ11/RJ12 diagnostic pins by pin number, not wire color: pin 3 to RS485 B, pin 4 to A, and pin 5 to signal ground, as documented by the upstream project. Do not connect the appliance's 12 V pin to the USB adapter. Confirm voltage/pinout for your specific heater before wiring.

Use only one EcoNet master with the same client address on the bus. If another EcoNet communication module is connected, avoid address conflicts before polling. The script does not change settings or temperature. Replies depend on the datapoints supported by the heater firmware.

Run the protocol unit checks with:

```powershell
py -m unittest .\test_econet_monitor.py
```
