"""Real CLI clients against a Qt window; verify the selected cell and drawn lines, not just JSON."""

import json
import os
import sys
import unittest
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop, QProcess, QSettings, QTimer
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from imu_gui import Window
from imu_local_bridge import AnalysisBridge


class BridgeTests(unittest.TestCase):
    def run_client(self, *args, ok=True):
        proc = QProcess()
        loop = QEventLoop()
        proc.finished.connect(loop.quit)
        proc.start(sys.executable, list(map(str, args)))
        QTimer.singleShot(15000, loop, loop.quit)
        loop.exec()
        self.assertEqual(proc.state(), QProcess.ProcessState.NotRunning)
        self.assertEqual(proc.exitCode() == 0, ok, bytes(proc.readAllStandardError()))
        return bytes(proc.readAllStandardOutput())

    def cli(self, *args, ok=True):
        return json.loads(self.run_client(ROOT / "app/imu_cli.py", *args, ok=ok))

    def wait_task(self, panel):
        if panel.task is not None:
            loop = QEventLoop()
            panel.task.finished.connect(loop.quit)
            QTimer.singleShot(30000, loop, loop.quit)
            loop.exec()
            self.app.processEvents()
        self.assertIsNone(panel.task)

    def test_context_and_show_in_real_window(self):
        self.app = QApplication.instance() or QApplication([])
        with (
            TemporaryDirectory() as folder,
            patch.dict(os.environ, IMU_AI_SESSION=uuid.uuid4().hex),
        ):
            settings = QSettings(
                str(Path(folder) / "config.ini"), QSettings.Format.IniFormat
            )
            window = Window(settings)
            panel = window.analysis
            try:
                self.assertEqual(
                    self.cli("get-context", ok=False)["error"], "APP_NOT_RUNNING"
                )
                bridge = AnalysisBridge(window)
                window.show()
                self.assertIsNone(self.cli("get-context")["file"])
                a, b = [
                    ROOT / "examples" / "rpm_compare" / n
                    for n in ("A_mid.bin", "B_wide.bin")
                ]
                panel.append_files([a, b])
                self.wait_task(panel)
                self.assertEqual(self.cli("get-context")["files"], [str(a), str(b)])
                sel = ("--sensor", "accel", "--point", "3", "--axis", "x")
                state = self.cli("show-analysis", b, "--view", "rms", *sel)
                self.assertEqual(
                    (state["view"], state["file"], state["point"], state["axis"]),
                    ("rms", str(b), 3, "x"),
                )
                self.assertAlmostEqual(
                    float(panel.views.currentWidget().currentItem().text()),
                    1.4,
                    places=6,
                )
                self.cli("show-analysis", b, "--view", "fft", *sel)
                self.wait_task(panel)
                state = self.cli("get-context")
                self.assertTrue(state["rendered"])
                self.assertEqual(
                    (
                        state["view"],
                        state["file"],
                        state["sensor"],
                        state["point"],
                        state["axis"],
                    ),
                    ("fft", str(b), "accel", 3, "x"),
                )
                for ax in panel.fft.preview.figure.axes:
                    self.assertEqual(
                        [l.get_label() for l in ax.lines if l.get_visible()], ["X"]
                    )
                self.assertEqual(
                    self.cli(
                        "show-analysis",
                        Path(folder) / "unloaded.bin",
                        "--view",
                        "rms",
                        *sel,
                        ok=False,
                    )["error"],
                    "FILE_NOT_LOADED",
                )
                reject = (
                    f"import sys; sys.path.insert(0,{str(ROOT / 'app')!r}); "
                    'from imu_local_bridge import request_gui;\ntry: request_gui("device")\n'
                    "except ValueError as e: print(e)"
                )
                self.assertIn("不支持", self.run_client("-c", reject).decode("utf-8"))
                self.assertIsNone(window.link)
                bridge.close()
            finally:
                self.wait_task(panel)
                window.close()
