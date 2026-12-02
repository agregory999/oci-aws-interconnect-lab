import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('probe_performance', Path(__file__).resolve().parents[1] / 'app/probe/probe.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class ProbePerformance(unittest.TestCase):
    def test_latency_and_payload_goodput_include_both_directions(self):
        report = probe.performance_summary([{'round_trip_ms': 300}, {'round_trip_ms': 100}], 1000)
        self.assertEqual(report['all_calls']['median_ms'], 200)
        self.assertEqual(report['all_calls']['p95_ms'], 300)
        self.assertAlmostEqual(report['all_calls']['echo_payload_goodput_mbps'], 0.08)
        self.assertEqual(report['after_first_call']['count'], 1)
        self.assertAlmostEqual(report['after_first_call']['echo_payload_goodput_mbps'], 0.16)

    def test_single_call_and_invalid_timing(self):
        report = probe.performance_summary([{'round_trip_ms': 10}], 1024)
        self.assertNotIn('after_first_call', report)
        for value in (0, -1, float('nan'), float('inf')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                probe.performance_summary([{'round_trip_ms': value}], 1024)


if __name__ == '__main__':
    unittest.main()
