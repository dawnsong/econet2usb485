# econet2usb485
Debug/monitor Rheem hybrid/Proterra water heater diagnostics

* copilot prompts to generate the required python codes: 

# References
* https://github.com/esphome-econet/esphome-econet
* https://www.amazon.com/dp/B0HFKLQ5DX?ref=ppx_yo2ov_dt_b_fed_asin_title

## Read-only Python monitor

`econet_monitor.py` polls common Rheem ProTerra/EcoNet diagnostic datapoints over a USB-to-RS485 serial adapter. It only sends EcoNet read requests; it does not send heater-control or configuration writes.

The defaults follow the referenced ESPHome integration: 38400 baud, heater address `0x1280`, and client address `0x340`. Install the dependency and run it from PowerShell:

```powershell
py -m pip install -r requirements.txt
py .\econet_monitor.py --port COM3
```

Replace `COM3` with the COM port shown for your adapter in Windows Device Manager. You can override addresses or the polling list, for example:

```powershell
py .\econet_monitor.py --port COM3 --datapoints UPHTRTMP,LOHTRTMP,POWRWATT
```

The script assumes a USB-RS485 adapter that presents a serial port and automatically handles RS485 transmit/receive direction. Amazon's product page was not accessible to verify this adapter's exact wiring or direction-control features. Connect the appliance's RJ11/RJ12 diagnostic pins by pin number, not wire color: pin 3 to RS485 B, pin 4 to A, and pin 5 to signal ground, as documented by the upstream project. Do not connect the appliance's 12 V pin to the USB adapter. Confirm voltage/pinout for your specific heater before wiring.

Use only one EcoNet master with the same client address on the bus. If another EcoNet communication module is connected, avoid address conflicts before polling. The script does not change settings or temperature. Replies depend on the datapoints supported by the heater firmware.

Run the protocol unit checks with:

```powershell
py -m unittest .\test_econet_monitor.py
```
