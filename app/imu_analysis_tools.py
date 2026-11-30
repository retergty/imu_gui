"""Offline, GUI-independent inspection, band power and measured-speed comparisons."""

import math
from collections import defaultdict
from functools import lru_cache

import numpy as np
from imu_fft import (
    WELCH_MIN_SAMPLES,
    read_point_samples,
    sampling_grid,
    welch_density,
    welch_segment_size,
)
from imu_point_stats import WaveformSummary, collect_csv
from imu_schema import AXES, CHANNELS, MOTORS, SWEEP_POINTS, UNITS, running_sweep
from imu_vibration_csv import convert


def load_capture(path, summary):
    with path.open("rb") as stream:
        header = stream.read(4)
        if header == b"VIB2":
            result, count = convert(stream, None, summary=summary)
            return {"format": "VIB2", "test_outcome": result, "record_count": count}
    if header == b"ULog" or path.suffix.lower() != ".csv":
        raise ValueError("仅支持 VIB2 和采样 CSV。")
    collect_csv(path, summary)
    return {
        "format": "CSV",
        "test_outcome": None,
        "record_count": len(summary.speeds)
        + sum(m.count for m in summary.groups.values()),
    }


class Inspection(WaveformSummary):
    def __init__(self):
        super().__init__()
        self.times = defaultdict(list)

    def add_sample(self, point, source, values, timestamp=None):
        super().add_sample(point, source, values)
        key = point, source
        if self.times[key] is not None:
            try:
                self.times[key].append(int(timestamp))
            except (ValueError, TypeError):
                self.times[key] = None


def inspect_capture(path):
    summary = Inspection()
    meta = load_capture(path, summary)
    groups = []
    for key, m in sorted(summary.groups.items()):
        reason = fs = None
        try:
            if summary.times[key] is None:
                raise ValueError("采样时间戳缺失或不是整数。")
            _, fs = sampling_grid(summary.times[key])
        except ValueError as exc:
            reason = str(exc)
        groups.append(
            {
                "point": key[0],
                "sensor": key[1],
                "sample_count": m.count,
                "rms_ready": True,
                "fft_ready": reason is None,
                "fft_reason": reason,
                "sample_rate_hz": fs,
            }
        )
    rpm = [
        {
            "point": p,
            "motor": motor,
            "rpm_mean": mean,
            "rpm_min": lo,
            "rpm_max": hi,
            "rpm_count": n,
        }
        for (p, motor), (mean, lo, hi, n) in sorted(summary.speeds.items())
    ]
    return dict(**meta, groups=groups, rpm=rpm)


def band_rms(path, sensor, point, low, high):
    data, fs = read_point_samples(path, point, sensor)
    if not 0 <= low < high <= fs / 2:
        raise ValueError(f"频段须满足 0 ≤ low < high ≤ Nyquist ({fs / 2:g} Hz)。")
    if len(data) < WELCH_MIN_SAMPLES:
        raise ValueError(f"Welch 至少需要 {WELCH_MIN_SAMPLES} 个采样。")
    length = welch_segment_size(len(data))
    freq = np.fft.rfftfreq(length, 1 / fs)
    mask = (freq >= low) & (freq <= high)
    if not mask.any():
        raise ValueError("频段内没有 Welch 频点，请扩大范围。")
    density = welch_density(data, fs, length)
    width = fs / length
    rms = np.sqrt(density[mask].sum(axis=0) * width)
    return {
        "sensor": sensor,
        "point": point,
        "unit": UNITS[sensor],
        "band_hz": [low, high],
        "method": "welch",
        "sample_count": len(data),
        "sample_rate_hz": fs,
        "segment_size": length,
        "bin_width_hz": width,
        "bin_count": int(mask.sum()),
        "included_centers_hz": [freq[mask][0], freq[mask][-1]],
        "band_rms": dict(zip(CHANNELS, rms)),
    }


def speed_rows(path, sensor, motor):
    summary = WaveformSummary()
    meta = load_capture(path, summary)
    rows, missing = [], []
    points = {p for p, _ in summary.groups} | {p for p, _ in summary.speeds}
    for p in sorted(points.intersection(SWEEP_POINTS)):
        group = summary.groups.get((p, sensor))
        rpm = summary.speeds.get((p, motor), (None,))[0]
        if group is None or not running_sweep(p, rpm):
            reason = (
                "no_samples"
                if group is None
                else ("no_measured_rpm" if rpm is None else "not_running")
            )
            missing.append({"point": p, "rpm": rpm, "reason": reason})
        else:
            rows.append(
                {
                    "point": p,
                    "rpm": rpm,
                    "sample_count": group.count,
                    "ac_rms": dict(zip(AXES, group.metrics()["ac_rms"])),
                }
            )
    rows.sort(key=lambda r: r["rpm"])
    return dict(file=str(path.resolve()), **meta), rows, missing


def match_speeds(left, right, tolerance):
    """Sorted one-to-one: maximize covered points, then minimize total absolute RPM error."""

    @lru_cache(None)
    def best(i, j):
        if i == len(left) or j == len(right):
            return 0, 0, ()
        choices = [best(i + 1, j), best(i, j + 1)]
        diff = abs(left[i]["rpm"] - right[j]["rpm"])
        if diff <= tolerance:
            n, cost, pairs = best(i + 1, j + 1)
            choices.append((n - 1, cost + diff, ((i, j), *pairs)))
        return min(choices)

    return best(0, 0)[2]


def compare_captures(base, others, sensor, motor, tolerance):
    if motor not in MOTORS or not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("RPM 容差必须是非负有限数，且必须指定有效电机。")
    baseline, left, missing = speed_rows(base, sensor, motor)
    comparisons = []
    for path in others:
        other, right, missing_right = speed_rows(path, sensor, motor)
        pairs = match_speeds(left, right, tolerance)
        matches = []
        for i, j in pairs:
            a, b = left[i], right[j]
            matches.append(
                {
                    "before": a,
                    "after": b,
                    "delta_rpm": b["rpm"] - a["rpm"],
                    "delta_ac_rms": {k: b["ac_rms"][k] - a["ac_rms"][k] for k in AXES},
                }
            )

        def unpaired(rows, used):
            return [
                {
                    "point": r["point"],
                    "rpm": r["rpm"],
                    "reason": "no_one_to_one_match_within_tolerance",
                }
                for i, r in enumerate(rows)
                if i not in used
            ]

        comparisons.append(
            {
                "candidate": other,
                "matches": matches,
                "unmatched_before": missing + unpaired(left, {i for i, _ in pairs}),
                "unmatched_after": missing_right
                + unpaired(right, {j for _, j in pairs}),
            }
        )
    return {
        "baseline": baseline,
        "comparisons": comparisons,
        "tolerance_rpm": tolerance,
        "sensor": sensor,
        "motor": motor,
        "unit": UNITS[sensor],
    }
