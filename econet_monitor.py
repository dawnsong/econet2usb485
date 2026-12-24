#!/usr/bin/env python3
"""Read-only serial monitor for Rheem EcoNet water heaters."""

from __future__ import annotations

import argparse
import sqlite3
import struct
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import serial

from econet_storage import (
    DEFAULT_DATABASE_PATH,
    connect_database,
    create_run,
    finish_run,
    record_reading,
)

HEADER_SIZE = 14
CRC_SIZE = 2
READ_COMMAND = 0x1E
ACK_COMMAND = 0x06
NAK_COMMAND = 0x15
DEFAULT_DATAPOINTS = {
    "LOHTRTMP": "Lower tank temperature",
    "UPHTRTMP": "Upper tank temperature",
    "WHTRSETP": "Target water temperature",
    "WHTRENAB": "Water heater enabled state",
    "WHTRCNFG": "Water heater operating preset",
    "POWRWATT": "Power consumption",
    "HRSLOHTR": "Lower heating element runtime",
    "HRSUPHTR": "Upper heating element runtime",
    "HOTWATER": "Hot water availability",
    "HEATCTRL": "Heating element state",
    "WHTRMODE": "Current operating mode",
    "VACA_NET": "Vacation setting",
    "ALRMALRT": "Active alert count",
    "ALARM_01": "Active alert 1",
    "ALARM_02": "Active alert 2",
    "ALARM_03": "Active alert 3",
    "ALARM_04": "Active alert 4",
    "ALARMH01": "Alarm history entry 1",
    "ALARMH02": "Alarm history entry 2",
    "SW_VERSN": "Software version",
    "ALRMBEEP": "Beep on alarm setting",
    "SCRNLOCK": "Screen adjustment lock setting",
    "DISPUNIT": "Display temperature unit setting",
    "PRODMODN": "Product model number",
    "PRODSERN": "Product serial number",
    "AMBIENTT": "Ambient temperature",
    "EVAPTEMP": "Evaporator temperature",
    "SUCTIONT": "Suction temperature",
    "DISCTEMP": "Discharge temperature",
    "HRS_COMP": "Compressor runtime",
    "HRSLOFAN": "Fan low-speed runtime",
    "HRSHIFAN": "Fan high-speed runtime",
    "TOTALKWH": "Total energy consumption",
    "I_RMSVAL": "AC current RMS",
    "EXACTUAL": "Expansion valve position",
    "EXVSUPER": "Expansion valve superheat",
    "EXV_SHSP": "Expansion valve superheat setpoint",
    "ENGYCURR": "Stored thermal energy",
    "ENGYTOTL": "Thermal energy capacity",
    "COMP_RLY": "Compressor state",
    "DRESOVER": "Demand response override state",
    "FAN_CTRL": "Fan speed",
    "UNITTYPE": "Water heater unit type",
    "CTA_MODE": "CTA-2045 mode",
    "CTA_STAT": "CTA-2045 status",
    "SWMVERSN": "Wi-Fi software version",
}


def crc16(data: bytes | bytearray, crc: int = 0) -> int:
    """EcoNet CRC-16 (reflected polynomial 0xA001, initial value 0)."""
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


def address_bytes(address: int) -> bytes:
    if not 0 <= address <= 0xFFFFFF:
        raise ValueError("EcoNet addresses must be between 0 and 0xFFFFFF")
    return bytes((0x80, (address >> 16) & 0xFF, (address >> 8) & 0xFF, address & 0xFF, 0))


def build_read_request(datapoint: str, dst_address: int, src_address: int) -> bytes:
    name = datapoint.encode("ascii")
    if not 1 <= len(name) <= 8:
        raise ValueError("Datapoint names must be 1-8 ASCII characters")

    payload = bytes((2, 1, 0, 0)) + name.ljust(8, b"\0")
    frame = (
        address_bytes(dst_address)
        + address_bytes(src_address)
        + bytes((len(payload), 0, 0, READ_COMMAND))
        + payload
    )
    checksum = crc16(frame)
    return frame + checksum.to_bytes(2, "little")


def extract_frames(buffer: bytearray) -> list[bytes]:
    """Remove valid EcoNet frames from buffer, preserving any incomplete tail."""
    frames: list[bytes] = []
    while buffer:
        start = buffer.find(0x80)
        if start < 0:
            buffer.clear()
            break
        if start:
            del buffer[:start]
        if len(buffer) < 10:
            break
        if buffer[5] != 0x80:
            del buffer[0]
            continue
        if len(buffer) < HEADER_SIZE:
            break

        payload_length = buffer[10]
        frame_length = HEADER_SIZE + payload_length + CRC_SIZE
        if len(buffer) < frame_length:
            break

        frame = bytes(buffer[:frame_length])
        expected_crc = int.from_bytes(frame[-CRC_SIZE:], "little")
        if crc16(frame[:-CRC_SIZE]) != expected_crc:
            del buffer[0]
            continue
        frames.append(frame)
        del buffer[:frame_length]
    return frames


def decode_response(payload: bytes) -> str:
    if not payload:
        return "empty response"
    value_type = payload[0] & 0x7F

    if value_type == 0:
        if len(payload) < 7:
            return f"short FLOAT response ({payload.hex(' ')})"
        value = struct.unpack(">f", payload[3:7])[0]
        return f"{value:g}"
    if value_type == 1:
        if len(payload) < 3:
            return f"short TEXT response ({payload.hex(' ')})"
        return payload[3:].decode("ascii", errors="replace").rstrip(" \0")
    if value_type == 2:
        if len(payload) < 5:
            return f"short ENUM_TEXT response ({payload.hex(' ')})"
        text_length = payload[4]
        text = payload[5 : 5 + text_length].decode("ascii", errors="replace").rstrip(" \0")
        suffix = f" ({text})" if text else ""
        return f"{payload[3]}{suffix}"
    if value_type == 4:
        return payload.hex(" ")
    if value_type == 21:
        return "unsupported"
    return f"type {value_type}: {payload.hex(' ')}"


def decode_class2_response(payload: bytes) -> str:
    if not payload:
        return "empty response"
    item_length = payload[0]
    if item_length == 0 or item_length != len(payload) - 1:
        return f"invalid Class 2 response length ({payload.hex(' ')})"
    return decode_response(payload[1:])


def frame_address(frame: bytes, offset: int) -> int:
    return ((frame[offset] & 0x7F) << 24) | (frame[offset + 1] << 16) | (
        frame[offset + 2] << 8
    ) | frame[offset + 3]


def read_datapoint(
    port: serial.Serial,
    datapoint: str,
    dst_address: int,
    src_address: int,
    timeout: float,
) -> str | None:
    port.write(build_read_request(datapoint, dst_address, src_address))
    port.flush()

    receive_buffer = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        chunk = port.read(max(1, min(port.in_waiting or 1, 256)))
        if not chunk:
            continue
        receive_buffer.extend(chunk)
        for frame in extract_frames(receive_buffer):
            if (
                frame_address(frame, 0) != src_address
                or frame_address(frame, 5) != dst_address
            ):
                continue
            command = frame[13]
            payload = frame[HEADER_SIZE : HEADER_SIZE + frame[10]]
            if command == ACK_COMMAND:
                return decode_class2_response(payload)
            if command == NAK_COMMAND:
                return "device returned NAK"
    return None


def parse_address(value: str) -> int:
    try:
        address = int(value, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid address: {value}") from exc
    if not 0 <= address <= 0xFFFFFF:
        raise argparse.ArgumentTypeError("address must be between 0 and 0xFFFFFF")
    return address


def parse_datapoints(value: str) -> tuple[str, ...]:
    names = tuple(name.strip().upper() for name in value.split(",") if name.strip())
    if not names:
        raise argparse.ArgumentTypeError("provide at least one datapoint name")
    for name in names:
        if not name.isascii() or not 1 <= len(name) <= 8:
            raise argparse.ArgumentTypeError(f"invalid datapoint name: {name!r}")
    return names


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="USB serial port, e.g. COM3")
    parser.add_argument("--baud", type=int, default=38400, help="serial baud rate (default: 38400)")
    parser.add_argument("--dst-address", type=parse_address, default=0x1280)
    parser.add_argument("--src-address", type=parse_address, default=0x340)
    parser.add_argument("--interval", type=float, default=30.0, help="seconds between polling rounds")
    parser.add_argument("--timeout", type=float, default=1.5, help="seconds to wait per datapoint")
    parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE_PATH,
        help=f"SQLite database path (default: {DEFAULT_DATABASE_PATH})",
    )
    parser.add_argument(
        "--datapoints",
        type=parse_datapoints,
        default=tuple(DEFAULT_DATAPOINTS),
        help="comma-separated EcoNet datapoint names",
    )
    return parser


def monitor(
    port_name: str,
    baud: int,
    dst_address: int,
    src_address: int,
    interval: float,
    timeout: float,
    datapoints: Sequence[str],
    database_path: Path = DEFAULT_DATABASE_PATH,
) -> None:
    with serial.Serial(
        port=port_name,
        baudrate=baud,
        bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE,
        stopbits=serial.STOPBITS_ONE,
        timeout=0.1,
    ) as port:
        connection = connect_database(database_path, create=True)
        run_id: str | None = None
        try:
            run_id = create_run(
                connection,
                port_name,
                baud,
                dst_address,
                src_address,
                interval,
                timeout,
            )
            print(
                f"EcoNet read-only monitor on {port_name} at {baud} baud "
                f"(heater 0x{dst_address:X}, client 0x{src_address:X}); "
                f"run {run_id}; database {database_path}; Ctrl+C to stop."
            )
            while True:
                round_started = time.monotonic()
                for datapoint in datapoints:
                    value = read_datapoint(port, datapoint, dst_address, src_address, timeout)
                    result = value if value is not None else "no response"
                    description = DEFAULT_DATAPOINTS.get(datapoint, "Custom datapoint")
                    record_reading(
                        connection,
                        run_id,
                        datapoint,
                        description,
                        value,
                    )
                    print(
                        f"{time.strftime('%Y-%m-%d %H:%M:%S')} "
                        f"{datapoint}: {result} ({description})"
                    )
                    time.sleep(0.1)
                remaining = interval - (time.monotonic() - round_started)
                if remaining > 0:
                    time.sleep(remaining)
        finally:
            try:
                if run_id is not None:
                    finish_run(connection, run_id)
            finally:
                connection.close()


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.baud <= 0 or args.interval <= 0 or args.timeout <= 0:
        parser.error("--baud, --interval, and --timeout must be positive")
    try:
        monitor(
            args.port,
            args.baud,
            args.dst_address,
            args.src_address,
            args.interval,
            args.timeout,
            args.datapoints,
            args.database,
        )
    except serial.SerialException as exc:
        print(f"Serial error: {exc}", file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError) as exc:
        print(f"Database error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
