import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/lib'))
sys.path.insert(0, str(ROOT / 'app/bandwidth'))
import bandwidth_test as t
spec = importlib.util.spec_from_file_location('probe_latency', ROOT / 'app/bandwidth/latency.py')
probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)


class LatencyTests(unittest.TestCase):
    def test_ping_parsing_and_no_reply_is_not_zero_rtt(self):
        result = probe.parse_ping('60 packets transmitted, 59 received, 1.66667% packet loss, time 59000ms\nrtt min/avg/max/mdev = 0.8/1.1/2.0/0.2 ms\n')
        self.assertEqual(result['received'], 59)
        self.assertEqual(result['avg_ms'], 1.1)
        result = probe.parse_ping('60 packets transmitted, 0 received, 100% packet loss, time 60000ms')
        self.assertIsNone(result['avg_ms'])
        with self.assertRaises(ValueError):
            probe.parse_ping('ping: command not found')

    def test_bounded_source_bound_ping(self):
        cmd = probe.ping_command('10.44.1.50', '10.55.1.50', 60)
        self.assertIn('10.55.1.50', cmd)
        self.assertEqual(cmd[-1], '10.44.1.50')
        self.assertIn('-w', cmd)
        with self.assertRaises(ValueError):
            probe.ping_command('10.44.1.50', '10.55.1.50', 301)

    def test_measurement_locks_allow_rtt_but_exclude_mutations_and_other_bandwidth(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(t.n, 'STATE', Path(folder)), patch.object(t.b, 'STATE', Path(folder)):
            with t.measurement_lock(benchmark=True):
                with t.measurement_lock() as active:
                    self.assertTrue(active)
                with self.assertRaises(t.n.Stop):
                    with t.measurement_lock(benchmark=True):
                        pass
                with (Path(folder) / 'operation.lock').open('a') as lock:
                    with self.assertRaises(BlockingIOError):
                        t.fcntl.flock(lock, t.fcntl.LOCK_EX | t.fcntl.LOCK_NB)
            with t.measurement_lock() as active:
                self.assertFalse(active)


if __name__ == '__main__':
    unittest.main()
