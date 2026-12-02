import argparse
import csv
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/lib'))
sys.path.insert(0, str(ROOT / 'app/bandwidth'))
import bandwidth_test as runner
import client


class BandwidthPacing(unittest.TestCase):
    def test_target_is_aggregate_across_streams_and_pairs(self):
        self.assertEqual(runner.pacing_bps(400, 8, 1), 50_000_000)
        self.assertEqual(runner.pacing_bps(480, 8, 2), 30_000_000)
        self.assertEqual(runner.pacing_bps(600, 8, 1), 75_000_000)
        self.assertIsNone(runner.pacing_bps(None, 8, 1))
        self.assertLessEqual(runner.pacing_bps(1, 3, 4) * 3 * 4, 1_000_000)

    def test_rejects_unbounded_or_invalid_target_lists(self):
        self.assertEqual(runner.target_profile('400,480,600'), [400, 480, 600])
        for text in ('0', '-1', '1001', '400,400', '600,400', 'nan', '500M', '1,2,3,4,5,6,7,8,9'):
            with self.subTest(text=text), self.assertRaises(argparse.ArgumentTypeError):
                runner.target_profile(text)

    def test_tcp_command_paces_each_stream_and_supports_reverse(self):
        command = client.iperf_command('10.44.1.50', 8, 120, reverse=True, bitrate_bps=50_000_000)
        self.assertEqual(command[command.index('-b') + 1], '50000000')
        self.assertIn('-R', command)
        self.assertNotIn('-u', command)
        self.assertNotIn('-b', client.iperf_command('10.44.1.50', 8, 120))
        with self.assertRaises(ValueError):
            client.iperf_command('10.44.1.50', 8, 120, bitrate_bps=0)

    def test_stage_passes_per_stream_pacing_to_runtime_client(self):
        commands = []
        def remote(ssh, command, *args):
            commands.append(command)
            if '--peer' in command:
                return '{"samples": []}'
            return json.dumps({'iperf': {'end': {'sum_received': {'bits_per_second': 400_000_000,
                               'bytes': 50_000_000, 'seconds': 1}, 'sum_sent': {'retransmits': 0}}}})
        pair = {'pair': 1, 'oci_private_ip': '10.55.1.50', 'aws_private_ip': '10.44.1.50'}
        with patch.object(runner, 'ssh_commands', return_value=(['oci'], ['aws'])), patch.object(runner, 'remote', side_effect=remote):
            result = runner.sample_stage(pair, {}, {}, 8, 10, False, threading.Event(), 'print("client")', 400, 1)
        command = next(c for c in commands if '--bitrate-bps' in c)
        self.assertEqual(command[command.index('--bitrate-bps') + 1], '50000000')
        self.assertEqual(result['pacing']['target_total_mbps'], 400)
        self.assertEqual(result['summary']['receiver_mbps'], 400)

    def test_report_keeps_targets_distinct_instead_of_summing_runs(self):
        stages = [{'pair': 1, 'direction': 'forward', 'streams': 8,
                   'pacing': {'target_total_mbps': rate, 'per_stream_bps': rate * 1_000_000 // 8},
                   'summary': {'receiver_mbps': rate - 1, 'sender_retransmits': 2}} for rate in (400, 480, 600)]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runner.write_summary(root, {'status': 'COMPLETED', 'stages': stages, 'errors': []})
            with (root / 'summary.csv').open() as file:
                rows = list(csv.DictReader(file))
            self.assertEqual([r['target_total_mbps'] for r in rows], ['400', '480', '600'])
            page = (root / 'report.html').read_text()
            for rate in (400, 480, 600):
                self.assertIn(f'<td>{rate}</td><td>{rate-1:.2f}</td>', page)


if __name__ == '__main__':
    unittest.main()
