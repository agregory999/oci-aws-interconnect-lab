import io
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/lib'))
import network


class ApplyLogs(unittest.TestCase):
    def test_progress_is_visible_before_child_exits_and_matches_private_log(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ack = root / 'ack'
            log = root / 'apply.log'

            class Console(io.StringIO):
                def write(self, text):
                    result = super().write(text)
                    if 'Still destroying' in text:
                        ack.touch()
                    return result

            console = Console()
            # The child only succeeds if the parent displays progress while it is alive.
            script = '''import pathlib,sys,time
print('Still destroying...', flush=True)
deadline=time.monotonic()+3
while not pathlib.Path(sys.argv[1]).exists():
    if time.monotonic()>deadline: sys.exit(7)
    time.sleep(0.01)
print('Destroy complete!', file=sys.stderr, flush=True)
'''
            with patch('sys.stdout', console):
                network.stream_apply([sys.executable, '-c', script, str(ack)], os.environ.copy(), log, timeout=5)
            self.assertEqual(log.read_text(), 'Still destroying...\nDestroy complete!\n')
            self.assertTrue(console.getvalue().endswith(log.read_text()))
            self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)

    def test_failure_is_not_success_and_both_outputs_are_redacted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            log = root / 'apply.log'
            (root / 'activation-key.txt').write_text('secret-token')
            # Separate writes exercise a token split across pipe reads; stderr shares the pipe.
            script = "import os,sys; os.write(1,b'secret-'); os.write(1,b'token\\n'); print('failed',file=sys.stderr); sys.exit(7)"
            console = io.StringIO()
            with patch.object(network, 'STATE', root), patch('sys.stdout', console):
                with self.assertRaisesRegex(network.Stop, 'exit 7'):
                    network.stream_apply([sys.executable, '-c', script], os.environ.copy(), log, timeout=5)
            self.assertEqual(log.read_text(), '<redacted>\nfailed\n')
            self.assertNotIn('secret-token', console.getvalue())
            with patch('sys.stdout', io.StringIO()), self.assertRaises(network.Stop):
                network.stream_apply([sys.executable, '-c', 'pass'], os.environ.copy(), log)
            self.assertEqual(log.read_text(), '<redacted>\nfailed\n')

    def test_silent_child_times_out_and_preserves_log(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'apply.log'
            with patch('sys.stdout', io.StringIO()), self.assertRaisesRegex(network.Stop, 'timed out'):
                network.stream_apply([sys.executable, '-c', 'import time; time.sleep(30)'],
                                     os.environ.copy(), log, timeout=0.1)
            self.assertTrue(log.exists())


if __name__ == '__main__':
    unittest.main()
