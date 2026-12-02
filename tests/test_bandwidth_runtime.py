import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/lib'))
sys.path.insert(0, str(ROOT / 'app/bandwidth'))
import bandwidth_test as runner
import client


class BandwidthRuntime(unittest.TestCase):
    def test_disconnect_watcher_does_not_crash_interpreter_with_stdin_open(self):
        script = ('import sys,threading,time; sys.path.insert(0,' + repr(str(ROOT / 'app/bandwidth')) + '); import client; '
                  'threading.Thread(target=client.watch_disconnect,args=(0,threading.Event(),lambda:None),daemon=True).start(); '
                  'time.sleep(0.1); print("done",flush=True)')
        with tempfile.TemporaryFile(mode='w+') as out, tempfile.TemporaryFile(mode='w+') as err:
            process = subprocess.Popen([sys.executable, '-c', script], stdin=subprocess.PIPE, stdout=out, stderr=err)
            try:
                self.assertEqual(process.wait(timeout=10), 0)
                out.seek(0); err.seek(0)
                self.assertEqual(out.read(), 'done\n')
                self.assertNotIn('Fatal Python error', err.read())
            finally:
                process.stdin.close()
                if process.poll() is None:
                    process.kill(); process.wait()

    def test_disconnect_still_kills_active_iperf_process(self):
        reader, writer = os.pipe()
        event = threading.Event()
        process = Mock(); process.poll.return_value = None
        watcher = threading.Thread(target=client.watch_disconnect, args=(reader, event, lambda: process))
        watcher.start()
        os.close(writer)
        watcher.join(timeout=2)
        os.close(reader)
        self.assertFalse(watcher.is_alive())
        self.assertTrue(event.is_set())
        process.kill.assert_called_once()

    def test_runtime_uses_current_source_without_rewriting_remote_files(self):
        source = 'print("current-runtime")'
        command = runner.client_runtime(source)
        result = subprocess.run([sys.executable, '-c', command], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, 'current-runtime\n')

    def test_transient_metric_errors_retry_but_access_denial_does_not(self):
        transient = subprocess.CompletedProcess([], 1, '', 'ServiceError: ' + json.dumps({'status': 503, 'code': 'ServiceUnavailable'}))
        success = subprocess.CompletedProcess([], 0, '{"data": []}', '')
        with patch.object(runner.subprocess, 'run', side_effect=[transient, success]) as run, patch.object(runner.time, 'sleep'):
            self.assertEqual(runner.oci_metric_read(['oci'], {}), {'data': []})
            self.assertEqual(run.call_count, 2)
        denied = subprocess.CompletedProcess([], 1, '', 'ServiceError: ' + json.dumps({'status': 404, 'code': 'NotAuthorizedOrNotFound'}))
        with patch.object(runner.subprocess, 'run', return_value=denied) as run:
            with self.assertRaisesRegex(runner.n.Stop, 'NotAuthorizedOrNotFound.*404'):
                runner.oci_metric_read(['oci'], {})
            self.assertEqual(run.call_count, 1)

    def test_failed_html_includes_escaped_diagnostic(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            runner.write_summary(path, {'status': 'FAILED', 'stages': [], 'errors': ['sampler <failed>']})
            self.assertIn('sampler &lt;failed&gt;', (path / 'report.html').read_text())


if __name__ == '__main__':
    unittest.main()
