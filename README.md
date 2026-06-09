# Wi-Fi RSSI Movement Detector Prototype

First-version Linux/Arch Linux prototype for detecting possible movement from Wi-Fi RSSI signal strength changes.

This reads only the signal strength of your laptop's current Wi-Fi connection using:

```bash
iw dev <interface> link
```

It does not use CSI, monitor mode, packet injection, deauth, or network scanning.

## What It Can And Cannot Do

This tool can:

- Log your current Wi-Fi connection RSSI over time.
- Detect possible movement when RSSI changes unusually.
- Help compare empty-room and walking test logs.
- Run locally with no extra hardware.

This tool cannot:

- Identify people.
- Accurately track location.
- See through walls reliably.
- Detect movement if movement does not noticeably affect signal strength.
- Provide CSI-level sensing detail.

RSSI is noisy and low-resolution. Treat detection as a rough signal-fluctuation experiment, not as a security or occupancy system.

## Privacy

Use this only in your own space or with consent. This prototype is intended for home/lab testing with your own Wi-Fi connection.

## Arch Linux Install

```bash
sudo pacman -S iw python python-matplotlib
```

`python-matplotlib` is only needed for plotting logs. The detector itself uses only Python standard library plus the `iw` command.

## Files

- `wifi_motion_detector.py`: reads RSSI, logs CSV rows, detects possible movement.
- `plot_wifi_log.py`: plots CSV logs if matplotlib is installed.

## Run

Calibrate for an empty/stable room:

```bash
python wifi_motion_detector.py --calibrate 60
```

Record a labeled log:

```bash
python wifi_motion_detector.py --label walking --output walking.csv
```

Plot a log:

```bash
python plot_wifi_log.py walking.csv
```

Override the Wi-Fi interface if auto-detection picks the wrong one:

```bash
python wifi_motion_detector.py --interface wlan0
```

Tune detection thresholds:

```bash
python wifi_motion_detector.py --threshold 5 --std-threshold 2 --window 10 --interval 1
```

Optional desktop notification alert:

```bash
python wifi_motion_detector.py --alert-command "notify-send 'Wi-Fi movement detected'" --alert-cooldown 30
```

The alert command is user-provided and intentionally executed through a shell so normal shell commands work. Do not pass untrusted input to `--alert-command`.

## CSV Columns

- `timestamp`: local ISO timestamp.
- `signal_dbm`: current RSSI in dBm.
- `rolling_mean`: rolling mean over the recent window.
- `rolling_std`: rolling population standard deviation.
- `rolling_range`: rolling max minus min.
- `movement_score`: `rolling_range + 2 * rolling_std`.
- `movement_detected`: `1` when movement threshold is exceeded, otherwise `0`.
- `label`: user-provided label such as `empty` or `walking`.

## Detection Logic

The detector keeps a rolling window of recent RSSI values. Defaults:

- Window: `10` seconds.
- Interval: `1` second.
- Range threshold: `5` dB.
- Standard deviation threshold: `2` dB.

Movement is detected when:

```text
rolling_range >= threshold OR rolling_std >= std_threshold
```

The movement score is:

```text
rolling_range + 2 * rolling_std
```

## Testing Procedure

1. Place laptop still.
2. Record empty room for 2 minutes:

```bash
python wifi_motion_detector.py --label empty --output empty.csv
```

3. Record walking between router and laptop for 2 minutes:

```bash
python wifi_motion_detector.py --label walking --output walking.csv
```

4. Compare logs:

```bash
python plot_wifi_log.py empty.csv
python plot_wifi_log.py walking.csv
```

Use calibration output to set thresholds that are above your normal empty-room RSSI noise.
