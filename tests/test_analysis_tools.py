"""Exercise machine-facing contracts using fixture logs and independent numeric oracles."""

import csv
import json
import math
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
A, B = [ROOT / "examples" / "rpm_compare" / n for n in ("A_mid.bin", "B_wide.bin")]
CLI = ROOT / "app" / "imu_cli.py"


class AnalysisToolTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.samples = Path(tmp.name) / "samples.csv"

    def run_cli(self, *args, ok=True):
        run = subprocess.run(
            [sys.executable, CLI, *args],
            capture_output=True,
            check=False,
            encoding="utf-8",
            timeout=20,
        )
        result = json.loads(run.stdout)
        self.assertEqual((run.returncode == 0, result["ok"]), (ok, ok), result)
        return result

    def test_sensor_only_csv_and_incomplete_capture(self):
        self.samples.write_text(
            "source,point,x,y,z\naccel,3,1,2,3\naccel,3,3,2,1\n", encoding="utf-8"
        )
        info = self.run_cli("inspect", self.samples)
        self.assertFalse(info["rpm"])
        self.assertFalse(info["groups"][0]["fft_ready"])
        rms = self.run_cli("rms", self.samples, "--sensor", "accel")["groups"][0]
        self.assertEqual(rms["ac_rms"], {"x": 1, "y": 0, "z": 1})
        self.samples.write_bytes(b"VIB2bad")
        self.run_cli("inspect", self.samples, ok=False)

    def test_inspect_bin_csv_and_welch(self):
        info = self.run_cli("inspect", A)
        self.run_cli("convert", A, "-o", self.samples)
        other = self.run_cli("inspect", self.samples)
        for field in ("record_count", "groups", "rpm"):
            self.assertEqual(info[field], other[field])
        self.assertEqual(
            (info["test_outcome"], other["test_outcome"]), ("success", None)
        )
        self.assertEqual(len(info["groups"]), 8)
        self.assertTrue(
            all(g["fft_ready"] and g["sample_rate_hz"] == 400 for g in info["groups"])
        )
        self.assertEqual(info["rpm"][1]["rpm_mean"], 1600)
        band = ("band", self.samples, "--sensor", "accel", "--point", "2")
        passed = self.run_cli(*band, "--low", "4", "--high", "20")
        self.assertEqual((passed["bin_count"], passed["bin_width_hz"]), (5, 4))
        self.assertAlmostEqual(passed["band_rms"]["x"], 1.1, places=6)
        self.assertLess(
            self.run_cli(*band, "--low", "40", "--high", "80")["band_rms"]["x"], 1e-6
        )
        for lo, hi in [("1", "2"), ("0", "201"), ("nan", "12"), ("2", "1")]:
            self.run_cli(*band, "--low", lo, "--high", hi, ok=False)

    def test_timing_and_speed_edge_cases(self):
        with self.samples.open("w", newline="") as stream:
            w = csv.writer(stream)
            w.writerow(
                [
                    "source",
                    "point",
                    "timestamp_sample_us",
                    "x",
                    "y",
                    "z",
                    "rpm_mean",
                    "rpm_min",
                    "rpm_max",
                    "rpm_count",
                ]
            )
            for p, times in enumerate(
                ([0, 1, 2, 3], [0, 1, 2, 8], [0, 1, 1, 2], [0, 1], ["", 1, 2, 3])
            ):
                for i, t in enumerate(times):
                    w.writerow(["accel", p, t, i, 0, 0, "", "", "", ""])
            w.writerow(["main_rpm", 1, "", "", "", "", 0, 0, 0, 4])
            w.writerow(["main_rpm", 2, "", "", "", "", "", "", "", 0])
        rows = self.run_cli("inspect", self.samples)["groups"]
        self.assertEqual(
            [g["fft_ready"] for g in rows], [True, False, False, False, False]
        )
        self.assertTrue(all(g["rms_ready"] and g["fft_reason"] for g in rows[1:]))
        self.assertAlmostEqual(
            self.run_cli("rms", self.samples, "--sensor", "accel", "--point", "1")[
                "groups"
            ][0]["ac_rms"]["x"],
            math.sqrt(1.25),
        )
        self.run_cli("fft", self.samples, "--sensor", "accel", "--point", "1", ok=False)
        self.run_cli(
            "band",
            self.samples,
            "--sensor",
            "accel",
            "--point",
            "0",
            "--low",
            "0",
            "--high",
            "20",
            ok=False,
        )
        comp = self.run_cli(
            "compare",
            self.samples,
            A,
            "--tolerance-rpm",
            "100",
            "--sensor",
            "accel",
            "--motor",
            "main_rpm",
        )
        result = comp["comparisons"][0]
        self.assertFalse(result["matches"])
        self.assertEqual(
            {r["point"]: r["reason"] for r in result["unmatched_before"]},
            {
                1: "not_running",
                2: "no_measured_rpm",
                3: "no_measured_rpm",
                4: "no_measured_rpm",
            },
        )

    def test_measured_rpm_one_to_one_multiple_candidates_and_no_overlap(self):
        args = ("--sensor", "accel", "--motor", "main_rpm")
        both = self.run_cli("compare", A, B, A, *args, "--tolerance-rpm", "150")[
            "comparisons"
        ]
        self.assertEqual([len(r["matches"]) for r in both], [3, 4])
        pairs = both[0]["matches"]
        self.assertEqual(
            [
                (p["before"]["point"], p["after"]["point"], p["delta_rpm"])
                for p in pairs
            ],
            [(1, 2, -150), (2, 3, 100), (4, 4, 150)],
        )
        self.assertAlmostEqual(pairs[1]["delta_ac_rms"]["x"], 0.3, places=6)
        self.assertEqual([p["point"] for p in both[0]["unmatched_after"]], [1, 5])
        tight = self.run_cli("compare", A, B, *args, "--tolerance-rpm", "0")[
            "comparisons"
        ][0]
        self.assertEqual(
            (
                len(tight["matches"]),
                len(tight["unmatched_before"]),
                len(tight["unmatched_after"]),
            ),
            (0, 4, 5),
        )
        self.run_cli("compare", A, B, *args, "--tolerance-rpm", "-1", ok=False)
