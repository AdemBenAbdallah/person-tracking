#!/usr/bin/env python3
"""Plot RSSI values from wifi_motion_detector.py CSV logs."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime
from pathlib import Path


def parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value)


def read_log(path: Path) -> tuple[list[datetime], list[float], list[bool]]:
    timestamps: list[datetime] = []
    signals: list[float] = []
    movement: list[bool] = []

    with path.open("r", newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        for row in reader:
            signal = row.get("signal_dbm", "")
            timestamp = row.get("timestamp", "")
            if not signal or not timestamp:
                continue
            timestamps.append(parse_timestamp(timestamp))
            signals.append(float(signal))
            movement.append(row.get("movement_detected", "0") in {"1", "true", "True", "yes"})

    return timestamps, signals, movement


def plot(path: Path) -> int:
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib is not installed.")
        print("On Arch Linux, install it with: sudo pacman -S python-matplotlib")
        return 1

    timestamps, signals, movement = read_log(path)
    if not timestamps:
        print(f"No plottable signal samples found in {path}")
        return 1

    fig, ax = plt.subplots(figsize=(12, 6))
    ax.plot(timestamps, signals, color="#1f77b4", linewidth=1.5, label="signal_dbm")

    movement_times = [ts for ts, is_movement in zip(timestamps, movement) if is_movement]
    movement_signals = [sig for sig, is_movement in zip(signals, movement) if is_movement]
    if movement_times:
        ax.scatter(
            movement_times,
            movement_signals,
            color="#d62728",
            s=22,
            label="movement_detected",
            zorder=3,
        )

    ax.set_title(f"Wi-Fi RSSI log: {path.name}")
    ax.set_xlabel("Time")
    ax.set_ylabel("Signal strength (dBm)")
    ax.grid(True, alpha=0.3)
    ax.legend()
    fig.autofmt_xdate()
    plt.tight_layout()
    plt.show()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Plot wifi_motion_detector.py CSV output.")
    parser.add_argument("csv_file", type=Path, help="CSV log file to plot")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return plot(args.csv_file)


if __name__ == "__main__":
    raise SystemExit(main())
