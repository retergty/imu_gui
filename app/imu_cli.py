"""离线 IMU 分析：成功或运行错误均向 stdout 输出一个 JSON 对象。"""

import argparse
import csv
import json
import os
import struct
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from imu_point_stats import summarize
from imu_schema import AXES, CHANNELS, UNITS
from imu_vibration_csv import convert


@contextmanager
def new_csv(path):
    """Publish only complete files, without clobbering concurrent exports."""
    if os.path.lexists(path):
        raise FileExistsError(f"目标已存在：{path}")
    with TemporaryDirectory(dir=path.parent) as directory:
        partial = Path(directory) / "output.csv"
        with partial.open("w", encoding="utf-8", newline="") as stream:
            yield stream
        os.link(partial, path)


def convert_cmd(args):
    path = args.output or args.input.with_suffix(".csv")
    with args.input.open("rb") as src, new_csv(path) as dst:
        outcome, records = convert(src, dst)
    return {
        "samples_csv": str(path.resolve()),
        "record_count": records,
        "test_outcome": outcome,
    }


def rms_cmd(args):
    groups, _ = summarize(args.input)
    rows = [
        {
            "point": p,
            "sample_count": m.count,
            "ac_rms": dict(zip(AXES, m.metrics()["ac_rms"])),
        }
        for (p, source), m in sorted(groups.items())
        if source == args.sensor and (args.point is None or p == args.point)
    ]
    if not rows:
        raise ValueError("没有符合所选传感器和测点的采样。")
    return {"sensor": args.sensor, "unit": UNITS[args.sensor], "groups": rows}


def fft_cmd(args):
    from imu_fft import fft_spectrum, read_point_samples

    path = args.output or args.input.with_name(
        f"{args.input.stem}_{args.sensor}_p{args.point}_fft.csv"
    )
    data, fs = read_point_samples(args.input, args.point, args.sensor)
    freq, coeffs, amplitudes = fft_spectrum(data, fs)
    with new_csv(path) as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "frequency_hz",
                *(
                    f"{c}_{field}"
                    for c in CHANNELS
                    for field in ("amplitude", "real", "imag")
                ),
            ]
        )
        for hz, values, coeff in zip(freq, amplitudes, coeffs, strict=True):
            writer.writerow(
                [
                    hz,
                    *(
                        v
                        for a, z in zip(values, coeff, strict=True)
                        for v in (a, z.real, z.imag)
                    ),
                ]
            )
    peaks = {}
    for i, channel in enumerate(CHANNELS):
        if args.axis is None or args.axis == channel:
            k = 1 + amplitudes[1:, i].argmax()  # Do not report DC as a vibration peak.
            peaks[channel] = (
                {"frequency_hz": float(freq[k]), "amplitude": float(amplitudes[k, i])}
                if amplitudes[k, i] > 0
                else None
            )
    return {
        "spectrum_csv": str(path.resolve()),
        "sensor": args.sensor,
        "point": args.point,
        "unit": UNITS[args.sensor],
        "sample_count": len(data),
        "sample_rate_hz": fs,
        "bin_count": len(freq),
        "bin_width_hz": fs / len(data),
        "window": "periodic_hann",
        "detrend": "mean",
        "peaks": peaks,
    }


def inspect_cmd(args):
    from imu_analysis_tools import inspect_capture

    return inspect_capture(args.input)


def band_cmd(args):
    from imu_analysis_tools import band_rms

    return band_rms(args.input, args.sensor, args.point, args.low, args.high)


def compare_cmd(args):
    from imu_analysis_tools import compare_captures

    return compare_captures(
        args.baseline, args.candidates, args.sensor, args.motor, args.tolerance_rpm
    )


def gui_cmd(args):
    from imu_local_bridge import request_gui

    if args.command == "get-context":
        return request_gui("get_context")
    return request_gui(
        "show_analysis",
        file=str(args.input.resolve()),
        point=args.point,
        sensor=args.sensor,
        axis=args.axis,
        view=args.view,
    )


class Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
        self.exit(2)


def main():
    parser = Parser(description=__doc__)
    cmds = parser.add_subparsers(dest="command", required=True)

    def command(name, operation, description):
        cmd = cmds.add_parser(name, help=description, description=description)
        cmd.set_defaults(run=operation)
        return cmd

    convert_parser = command("convert", convert_cmd, "VIB2 转采样 CSV")
    rms = command("rms", rms_cmd, "按测点计算分轴 AC RMS")
    fft = command("fft", fft_cmd, "导出完整单边 FFT 频谱")
    inspect = command(
        "inspect", inspect_cmd, "检查 VIB2 / 采样 CSV 的测点、转速、FFT 可用性"
    )
    band = command("band", band_cmd, "从采样 CSV 计算 Welch 频段 RMS")
    compare = command("compare", compare_cmd, "按实测 RPM 配对比较 VIB2 / 采样 CSV")
    command("get-context", gui_cmd, "读取启用 AI 桥的窗口上下文")
    show = command("show-analysis", gui_cmd, "在窗口显示已载入文件的 RMS 或 FFT")
    for cmd in (convert_parser, rms, fft, inspect, band, show):
        cmd.add_argument("input", type=Path)
    for cmd in (convert_parser, fft):
        cmd.add_argument("-o", "--output", type=Path, help="新 CSV 路径（不覆盖）")
    for cmd in (rms, fft, band, compare, show):
        cmd.add_argument("--sensor", choices=UNITS, required=True)
    for cmd in (rms, fft, band, show):
        cmd.add_argument("--point", type=int, required=cmd is not rms)
    fft.add_argument("--axis", choices=CHANNELS, help="仅限制峰值摘要，不影响频谱文件")
    band.add_argument("--low", type=float, required=True, help="频段下界 Hz")
    band.add_argument("--high", type=float, required=True, help="频段上界 Hz")
    compare.add_argument("baseline", type=Path)
    compare.add_argument("candidates", type=Path, nargs="+")
    compare.add_argument("--motor", choices=("main_rpm", "tail_rpm"), required=True)
    compare.add_argument(
        "--tolerance-rpm", type=float, required=True, help="每对允许的最大实测转速差"
    )
    show.add_argument("--axis", required=True, choices=CHANNELS)
    show.add_argument("--view", required=True, choices=("rms", "fft"))
    args = parser.parse_args()
    try:
        payload = json.dumps(
            dict(ok=True, **args.run(args)), ensure_ascii=False, allow_nan=False
        )
    except (OSError, ValueError, OverflowError, csv.Error, struct.error) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(payload)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Stable JSON encoding even when piped on Windows.
    sys.exit(main())
