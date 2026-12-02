import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/lib'))
import connectivity as c


class ConnectivityGuards(unittest.TestCase):
    def test_session_material_uses_stdin_and_never_argv(self):
        credentials = {'AccessKeyId': 'TEMP_KEY', 'SecretAccessKey': 'TEMP_SECRET', 'SessionToken': 'TEMP_TOKEN'}
        with patch.object(c.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '{"status":"ECHO_VERIFIED"}', '')) as run:
            c.invoke_remote(['ssh', 'opc@192.0.2.1'], ['python', '/opt/probe.py'], credentials, {}, 30)
        args, kwargs = run.call_args
        self.assertEqual(json.loads(kwargs['input']), credentials)
        for value in credentials.values():
            self.assertNotIn(value, str(args))

    def test_remote_credential_output_is_withheld(self):
        credentials = {'AccessKeyId': 'TEMP_KEY', 'SecretAccessKey': 'TEMP_SECRET', 'SessionToken': 'TEMP_TOKEN'}
        for stdout, stderr in [('TEMP_KEY', ''), ('', 'debug TEMP_SECRET')]:
            with patch.object(c.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, stdout, stderr)):
                with self.assertRaisesRegex(c.infra.n.Stop, 'withheld') as caught:
                    c.invoke_remote(['ssh'], ['probe'], credentials, {}, 30)
                self.assertNotIn('TEMP_', str(caught.exception))

    def test_safe_probe_category_is_reported_but_arbitrary_remote_text_is_not(self):
        credentials = {'AccessKeyId': 'TEMP_KEY', 'SecretAccessKey': 'TEMP_SECRET', 'SessionToken': 'TEMP_TOKEN'}
        for diagnostic, expected in [({'status': 'FAILED', 'category': 'ConnectTimeoutError'}, 'ConnectTimeoutError'),
                                      ({'status': 'FAILED', 'category': 'untrusted-detail'}, 'UNCLASSIFIED_REMOTE_FAILURE')]:
            with patch.object(c.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', json.dumps(diagnostic))):
                with self.assertRaisesRegex(c.infra.n.Stop, expected) as caught:
                    c.invoke_remote(['ssh'], ['probe'], credentials, {}, 30)
                self.assertNotIn('untrusted-detail', str(caught.exception))
        with patch.object(c.subprocess, 'run', return_value=subprocess.CompletedProcess([], 255, '', 'raw private error')):
            with self.assertRaisesRegex(c.infra.n.Stop, 'SSH_TRANSPORT_ERROR') as caught:
                c.invoke_remote(['ssh'], ['probe'], credentials, {}, 30)
            self.assertNotIn('raw private error', str(caught.exception))

    def test_automated_ssh_requires_saved_identity_and_disables_forwarding(self):
        with tempfile.TemporaryDirectory() as folder:
            key = Path(folder) / 'private'
            key.write_text('test placeholder'); key.chmod(0o600)
            command = c.ssh_command({'SSH_PRIVATE_KEY_PATH': str(key)}, {'management_ip': '192.0.2.1'})
            self.assertIn('StrictHostKeyChecking=yes', command)
            self.assertIn('ForwardAgent=no', command)
            self.assertIn('BatchMode=yes', command)
            self.assertIn('/dev/null', command)
            with self.assertRaises(ValueError):
                c.ssh_command({'SSH_PRIVATE_KEY_PATH': str(key)}, {'management_ip': '$(bad)'})
            key.chmod(0o644)
            with self.assertRaises(c.infra.n.Stop):
                c.ssh_command({'SSH_PRIVATE_KEY_PATH': str(key)}, {'management_ip': '192.0.2.1'})


if __name__ == '__main__':
    unittest.main()
