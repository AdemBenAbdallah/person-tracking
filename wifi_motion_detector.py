#!/usr/bin/env python3
"""RSSI-based Wi-Fi movement detector for Linux.

This tool only reads the RSSI from the currently connected Wi-Fi link using
`iw dev <interface> link`. It does not scan networks, use monitor mode, inject
packets, deauthenticate clients, or use CSI.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import re
import shlex
import statistics
import subprocess
import sys
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Deque, Iterable


SIGNAL_RE = re.compile(r"^\s*signal:\s*(-?\d+(?:\.\d+)?)\s*dBm\s*$", re.MULTILINE)


@dataclass(frozen=True)
class WindowStats:
    mean: float
    std: float
    signal_range: float
    movement_score: float
    movement_detected: bool


def run_command(args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a command without a shell and return decoded output."""
    return subprocess.run(args, check=False, text=True, capture_output=True)


def iw_link(interface: str) -> str:
    result = run_command(["iw", "dev", interface, "link"])
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip() or "unknown iw error"
        raise RuntimeError(f"failed to read Wi-Fi link for {interface}: {message}")
    return result.stdout


def is_connected_wireless(interface: str) -> bool:
    try:
        output = iw_link(interface)
    except RuntimeError:
        return False
    return "Not connected." not in output and SIGNAL_RE.search(output) is not None


def interfaces_from_iw() -> list[str]:
    result = run_command(["iw", "dev"])
    if result.returncode != 0:
        return []

    interfaces: list[str] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith("Interface "):
            interfaces.append(line.split(None, 1)[1])
    return interfaces


def interfaces_from_sysfs() -> list[str]:
    net_dir = Path("/sys/class/net")
    if not net_dir.exists():
        return []

    interfaces: list[str] = []
    for entry in sorted(net_dir.iterdir()):
        if (entry / "wireless").exists():
            interfaces.append(entry.name)
    return interfaces


def unique_ordered(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    output: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            output.append(value)
    return output


def detect_interface(override: str | None = None) -> str:
    if override:
        sysfs_wireless = Path("/sys/class/net") / override / "wireless"
        if not sysfs_wireless.exists():
            raise RuntimeError(f"interface {override!r} does not look like a wireless interface")
        if not is_connected_wireless(override):
            raise RuntimeError(f"interface {override!r} is wireless but is not connected or has no RSSI signal")
        return override

    candidates = unique_ordered([*interfaces_from_iw(), *interfaces_from_sysfs()])
    if not candidates:
        raise RuntimeError("no wireless interfaces found via `iw dev` or /sys/class/net")

    for interface in candidates:
        if (Path("/sys/class/net") / interface / "wireless").exists() and is_connected_wireless(interface):
            return interface

    for interface in candidates:
        if is_connected_wireless(interface):
            return interface

    joined = ", ".join(candidates)
    raise RuntimeError(f"found wireless interface(s), but none are connected with readable RSSI: {joined}")


def read_signal_dbm(interface: str) -> float | None:
    output = iw_link(interface)
    if "Not connected." in output:
        return None

    match = SIGNAL_RE.search(output)
    if not match:
        raise RuntimeError(f"could not parse signal from `iw dev {interface} link` output")
    return float(match.group(1))


def calculate_stats(values: Iterable[float], threshold: float, std_threshold: float) -> WindowStats:
    samples = list(values)
    if not samples:
        return WindowStats(math.nan, math.nan, math.nan, math.nan, False)

    mean = statistics.fmean(samples)
    std = statistics.pstdev(samples) if len(samples) > 1 else 0.0
    signal_range = max(samples) - min(samples)

    # RSSI is noisy. Combining range and standard deviation makes short spikes
    # and sustained variation both contribute to the movement score.
    movement_score = signal_range + (2.0 * std)
    movement_detected = signal_range >= threshold or std >= std_threshold
    return WindowStats(mean, std, signal_range, movement_score, movement_detected)


def format_float(value: float) -> str:
    if math.isnan(value):
        return ""
    return f"{value:.2f}"


def append_csv_row(
    writer: csv.writer,
    csv_file,
    timestamp: str,
    signal_dbm: float | None,
    stats: WindowStats,
    label: str,
) -> None:
    writer.writerow(
        [
            timestamp,
            "" if signal_dbm is None else format_float(signal_dbm),
            format_float(stats.mean),
            format_float(stats.std),
            format_float(stats.signal_range),
            format_float(stats.movement_score),
            "1" if stats.movement_detected else "0",
            label,
        ]
    )
    csv_file.flush()


def open_csv(path: str):
    should_write_header = not os.path.exists(path) or os.path.getsize(path) == 0
    csv_file = open(path, "a", newline="", encoding="utf-8")
    writer = csv.writer(csv_file)
    if should_write_header:
        writer.writerow(
            [
                "timestamp",
                "signal_dbm",
                "rolling_mean",
                "rolling_std",
                "rolling_range",
                "movement_score",
                "movement_detected",
                "label",
            ]
        )
        csv_file.flush()
    return csv_file, writer


def maybe_run_alert(command: str | None) -> None:
    if not command:
        return

    try:
        # This is intentionally shell=True because the alert is a user-provided
        # shell command, e.g. notify-send 'Wi-Fi movement detected'.
        subprocess.Popen(command, shell=True)
    except OSError as exc:
        print(f"alert failed: {exc}", file=sys.stderr)


def print_sample_line(
    timestamp: str,
    signal_dbm: float | None,
    stats: WindowStats,
    status: str,
) -> None:
    signal_text = "None" if signal_dbm is None else f"{signal_dbm:.1f} dBm"
    print(
        f"{timestamp}  signal={signal_text:>9}  "
        f"range={format_float(stats.signal_range) or '':>6}  "
        f"std={format_float(stats.std) or '':>6}  "
        f"score={format_float(stats.movement_score) or '':>6}  "
        f"status={status}",
        flush=True,
    )


def sample_loop(args: argparse.Namespace) -> int:
    interface = detect_interface(args.interface)
    max_samples = max(1, int(math.ceil(args.window / args.interval)))
    samples: Deque[float] = deque(maxlen=max_samples)
    previous_status = "STABLE"
    last_alert_at = 0.0

    print(f"Using Wi-Fi interface: {interface}")
    print(f"Logging to: {args.output}")

    csv_file, writer = open_csv(args.output)
    try:
        while True:
            timestamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
            signal_dbm = read_signal_dbm(interface)

            if signal_dbm is None:
                stats = calculate_stats(samples, args.threshold, args.std_threshold)
                status = "NO_SIGNAL"
            else:
                samples.append(signal_dbm)
                stats = calculate_stats(samples, args.threshold, args.std_threshold)
                status = "MOVEMENT" if stats.movement_detected else "STABLE"

            append_csv_row(writer, csv_file, timestamp, signal_dbm, stats, args.label)
            print_sample_line(timestamp, signal_dbm, stats, status)

            now = time.monotonic()
            if (
                status == "MOVEMENT"
                and previous_status == "STABLE"
                and now - last_alert_at >= args.alert_cooldown
            ):
                maybe_run_alert(args.alert_command)
                last_alert_at = now

            previous_status = status
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped by Ctrl+C.")
        return 0
    finally:
        csv_file.close()


def calibrate(args: argparse.Namespace) -> int:
    interface = detect_interface(args.interface)
    samples: list[float] = []
    deadline = time.monotonic() + args.calibrate

    print(f"Using Wi-Fi interface: {interface}")
    print(f"Calibrating for {args.calibrate:.1f} seconds. Keep the room stable/empty.")

    try:
        while time.monotonic() < deadline:
            timestamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
            signal_dbm = read_signal_dbm(interface)
            if signal_dbm is None:
                print(f"{timestamp}  signal=None      status=NO_SIGNAL", flush=True)
            else:
                samples.append(signal_dbm)
                print(f"{timestamp}  signal={signal_dbm:.1f} dBm  status=CALIBRATING", flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nCalibration stopped by Ctrl+C.")

    if len(samples) < 2:
        print("Not enough signal samples collected to recommend thresholds.", file=sys.stderr)
        return 1

    baseline_range = max(samples) - min(samples)
    baseline_std = statistics.pstdev(samples)
    recommended_threshold = max(4.0, baseline_range * 2.0)
    recommended_std_threshold = max(1.5, baseline_std * 2.0)

    print("\nCalibration results:")
    print(f"  samples: {len(samples)}")
    print(f"  baseline mean: {statistics.fmean(samples):.2f} dBm")
    print(f"  baseline range: {baseline_range:.2f} dB")
    print(f"  baseline std: {baseline_std:.2f} dB")
    print(f"  recommended threshold: {recommended_threshold:.2f}")
    print(f"  recommended std threshold: {recommended_std_threshold:.2f}")
    print("\nExample:")
    print(
        "  python wifi_motion_detector.py "
        f"--threshold {recommended_threshold:.2f} "
        f"--std-threshold {recommended_std_threshold:.2f}"
    )
    return 0


def positive_float(value: str) -> float:
    parsed = float(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return parsed


def non_negative_float(value: str) -> float:
    parsed = float(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be greater than or equal to 0")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Detect possible movement from Wi-Fi RSSI fluctuations on the current connection."
    )
    parser.add_argument("--interface", help="Wi-Fi interface override, e.g. wlan0")
    parser.add_argument("--output", default="wifi_signal_log.csv", help="CSV output path")
    parser.add_argument("--label", default="empty", help="Label written to each CSV row")
    parser.add_argument("--threshold", type=positive_float, default=5.0, help="Rolling range threshold in dB")
    parser.add_argument("--std-threshold", type=positive_float, default=2.0, help="Rolling std threshold in dB")
    parser.add_argument("--window", type=positive_float, default=10.0, help="Rolling window size in seconds")
    parser.add_argument("--interval", type=positive_float, default=1.0, help="Sampling interval in seconds")
    parser.add_argument("--calibrate", type=positive_float, help="Run stable-room calibration for N seconds")
    parser.add_argument(
        "--alert-command",
        help="Optional user-provided shell command run on STABLE -> MOVEMENT, e.g. "
        + shlex.quote("notify-send 'Wi-Fi movement detected'"),
    )
    parser.add_argument(
        "--alert-cooldown",
        type=non_negative_float,
        default=30.0,
        help="Minimum seconds between alert command executions",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.calibrate is not None:
        return calibrate(args)
    return sample_loop(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except FileNotFoundError as exc:
        if exc.filename == "iw":
            print("Error: `iw` is not installed. On Arch Linux: sudo pacman -S iw", file=sys.stderr)
            raise SystemExit(127)
        raise
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
