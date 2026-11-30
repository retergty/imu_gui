import csv
import json
import math
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'app' / 'imu_cli.py'
FIXTURE = ROOT / 'examples' / 'rpm_compare' / 'A_mid.bin'


class CliWorkflowTests(unittest.TestCase):
    def invoke(self, *args, code=0):
        run = subprocess.run([sys.executable, CLI, *args], capture_output=True, encoding='utf-8')
        self.assertEqual(run.returncode, code, (run.stdout, run.stderr))
        result = json.loads(run.stdout)
        self.assertEqual(result['ok'], code == 0)
        return result

    def test_convert_rank_sweep_and_read_full_fft(self):
        with TemporaryDirectory() as folder:
            dst = Path(folder) / 'samples.csv'
            capture = self.invoke('convert', FIXTURE, '-o', dst)
            self.assertEqual((capture['record_count'], capture['test_outcome']), (3204, 'success'))
            samples = capture['samples_csv']
            rms = self.invoke('rms', samples, '--sensor', 'accel')
            peak = max((g for g in rms['groups'] if 1 <= g['point'] <= 20), key=lambda g: g['ac_rms']['x'])
            self.assertEqual((peak['point'], peak['sample_count']), (2, 400))
            self.assertAlmostEqual(peak['ac_rms']['x'], 1.1)
            args = ('fft', samples, '--sensor', 'accel', '--point', str(peak['point']), '--axis', 'x')
            fft = self.invoke(*args)
            self.assertEqual((fft['sample_rate_hz'], fft['bin_width_hz'], fft['bin_count']), (400, 1, 201))
            self.assertEqual(set(fft['peaks']), {'x'})
            self.assertEqual(fft['peaks']['x']['frequency_hz'], 12)
            self.assertAlmostEqual(fft['peaks']['x']['amplitude'], 1.1 * math.sqrt(2))
            path = Path(fft['spectrum_csv'])
            with path.open(encoding='utf-8', newline='') as stream:
                reader = csv.DictReader(stream)
                self.assertEqual(set(reader.fieldnames), {'frequency_hz'} | {
                    f'{axis}_{kind}' for axis in ('x', 'y', 'z', 'magnitude') for kind in ('amplitude', 'real', 'imag')})
                rows = list(reader)
            self.assertEqual([float(row['frequency_hz']) for row in rows], list(range(201)))
            tone = rows[12]
            self.assertAlmostEqual(float(tone['x_amplitude']), fft['peaks']['x']['amplitude'])
            self.assertAlmostEqual(float(tone['x_real']), 0, places=6)
            self.assertAlmostEqual(float(tone['x_imag']), -100 * fft['peaks']['x']['amplitude'], places=6)
            self.assertEqual(float(tone['y_amplitude']), 0)
            original = path.read_bytes()
            self.invoke(*args, code=1)  # Never overwrite an earlier spectrum.
            self.assertEqual(path.read_bytes(), original)
