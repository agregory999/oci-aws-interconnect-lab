import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/lib'))
import bandwidth_test as runner


class BandwidthReports(unittest.TestCase):
    def test_html_sums_known_retransmits_and_preserves_unknown(self):
        stages = [{'pair': pair, 'direction': 'forward', 'streams': 8,
                   'summary': {'receiver_mbps': 200, 'sender_retransmits': count}}
                  for pair, count in ((1, 1000), (2, 2345))]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            manifest = {'status': 'COMPLETED', 'stages': stages, 'errors': []}
            runner.write_summary(root, manifest)
            page = (root / 'report.html').read_text()
            self.assertIn('Sender retransmits', page)
            self.assertIn('<td>3,345</td>', page)
            stages[1]['summary']['sender_retransmits'] = None
            runner.write_summary(root, manifest)
            self.assertIn('<td>Unknown</td>', (root / 'report.html').read_text())

    def test_render_is_local_and_does_not_rewrite_evidence_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'manifest.json'
            original = '{"status":"COMPLETED","stages":[],"errors":[]}'
            path.write_text(original)
            with patch('sys.argv', ['bandwidth', '--render-report', str(root)]), patch('sys.stdout', io.StringIO()), \
                    patch.object(runner.smoke, 'config', side_effect=AssertionError('must not read profiles')), \
                    patch.object(runner.signal, 'signal'):
                self.assertEqual(runner.main(), 0)
            self.assertEqual(path.read_text(), original)
            self.assertTrue((root / 'report.html').exists())

    def test_render_refuses_to_race_an_active_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'manifest.json').write_text(json.dumps({'status': 'RUNNING'}))
            with patch('sys.argv', ['bandwidth', '--render-report', str(root)]), patch.object(runner.signal, 'signal'):
                with self.assertRaisesRegex(runner.n.Stop, 'Wait for this run'):
                    runner.main()


if __name__ == '__main__':
    unittest.main()
