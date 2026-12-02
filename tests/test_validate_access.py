import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1] / 'scripts/lib/validate_access.py'
spec = importlib.util.spec_from_file_location('validator', MODULE)
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)


class ValidationTests(unittest.TestCase):
    def test_dotenv_is_data_and_blank_is_blank(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / '.env'
            path.write_text('A="value with spaces" # comment\nB=\n')
            self.assertEqual(validator.dotenv(path, {'A', 'B'}),
                             {'A': 'value with spaces', 'B': ''})
            for text in ('A=$(touch /tmp/validator-must-not-run)', 'A=`id`',
                         'UNKNOWN=secret', 'A=one\nA=two', 'A="unclosed'):
                path.write_text(text)
                with self.assertRaises(ValueError):
                    validator.dotenv(path, {'A', 'B'})

    def test_cli_errors_are_sanitized(self):
        for error, status in [('AccessDenied secret-token', 'DENIED'),
                              ('ExpiredToken secret-token', 'UNVERIFIED')]:
            result = subprocess.CompletedProcess([], 1, '', error)
            with patch.object(validator.subprocess, 'run', return_value=result):
                data, actual, detail = validator.cloud_read(['aws'], {})
            self.assertIsNone(data)
            self.assertEqual(actual, status)
            self.assertNotIn('secret-token', detail)

    def run_main(self, local=False, identity=None, extra='', profile_fixture=False):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'docs').mkdir()
            if profile_fixture:
                (root / 'key.pem').touch()
                (root / 'oci-config').write_text(
                    f'[DEFAULT]\nuser=fake-user\nfingerprint=fake-fingerprint\nkey_file={root / "key.pem"}\n'
                    'tenancy=fake-tenancy\n[LAB]\nregion=us-ashburn-1\n')
                extra += f'OCI_CLI_CONFIG_FILE={root / "oci-config"}\n'
            (root / '.env.example').write_text((validator.ROOT / '.env.example').read_text())
            (root / 'docs/access-matrix.csv').write_text(
                (validator.ROOT / 'docs/access-matrix.csv').read_text())
            (root / '.env').write_text(
                'AWS_PROFILE=lab\nAWS_REGION=us-east-1\nAWS_EXPECTED_ACCOUNT_ID=123456789012\n' + extra)
            output = io.StringIO()
            with patch.object(validator, 'ROOT', root), patch.dict(os.environ, {}, clear=True), \
                 patch.object(validator.sys, 'argv', ['validate'] + (['--local-only'] if local else [])), \
                 patch.object(validator.shutil, 'which', return_value='/fake/tool'), \
                 patch.object(validator, 'cloud_read', return_value=(identity, 'VERIFIED', 'ok')) as read, \
                 contextlib.redirect_stdout(output):
                code = validator.main()
                self.last_calls = read.call_args_list
            report = next((root / 'artifacts').glob('*/validation.json'))
            data = json.loads(report.read_text())
            self.assertEqual(report.stat().st_mode & 0o777, 0o600)
            return code, data, read.call_count, output.getvalue()

    def test_local_only_never_calls_cloud(self):
        code, data, calls, _ = self.run_main(local=True)
        self.assertEqual(code, 2)
        self.assertEqual(calls, 0)
        self.assertTrue(data['starter'])
        self.assertTrue(any(r['check'] == 'Provisioning readiness' and
                            r['status'] == 'UNVERIFIED' for r in data['checks']))

    def test_account_mismatch_and_root_are_never_passed(self):
        for identity in ({'Account': '999999999999', 'Arn': 'arn:aws:iam::999999999999:user/lab'},
                         {'Account': '123456789012', 'Arn': 'arn:aws:iam::123456789012:root'}):
            _, data, calls, _ = self.run_main(identity=identity)
            self.assertEqual(calls, 1)
            self.assertTrue(any(r['status'] == 'TARGET_MISMATCH' for r in data['checks']))

    def test_auth_conflict_blocks_reads_and_redacts_values(self):
        _, _, calls, output = self.run_main(extra='AWS_ACCESS_KEY_ID=secret-key\nAWS_SECRET_ACCESS_KEY=secret-value\n')
        self.assertEqual(calls, 0)
        self.assertNotIn('secret-key', output)
        self.assertNotIn('secret-value', output)

    def test_matching_identity_does_not_verify_permissions(self):
        _, data, _, _ = self.run_main(identity={
            'Account': '123456789012', 'Arn': 'arn:aws:iam::123456789012:user/lab'})
        self.assertTrue(any(r['check'] == 'AWS sts:GetCallerIdentity' and
                            r['status'] == 'VERIFIED' for r in data['checks']))
        self.assertFalse(any(r['status'] == 'SIMULATED_ALLOW' for r in data['checks']))


    def test_profile_inheritance_and_credential_isolation(self):
        extra = ('OCI_CLI_PROFILE=LAB\nOCI_REGION=us-ashburn-1\n'
                 'OCI_EXPECTED_TENANCY_OCID=fake-tenancy\nOCI_COMPARTMENT_OCID=fake-compartment\n'
                 'OCI_CLI_TENANCY=wrong-ambient-tenancy\nOCI_CLI_USER=ambient-user\n')
        _, data, calls, output = self.run_main(extra=extra, profile_fixture=True)
        self.assertEqual(calls, 2)
        command, env = self.last_calls[-1].args
        self.assertEqual(command[:3], ['oci', '--profile', 'LAB'])
        self.assertNotIn('OCI_CLI_TENANCY', env)
        self.assertNotIn('OCI_CLI_USER', env)
        self.assertNotIn('fake-fingerprint', output)
        self.assertFalse(any(r['check'] in ('config:OCI_CLI_USER', 'config:OCI_CLI_KEY_FILE',
                                            'config:OCI_CLI_FINGERPRINT', 'config:OCI_CLI_TENANCY')
                             and r['status'] == 'MISSING' for r in data['checks']))

    def test_unknown_profile_and_tenancy_mismatch_skip_oci(self):
        base = ('OCI_REGION=us-ashburn-1\nOCI_EXPECTED_TENANCY_OCID=wrong-tenancy\n'
                'OCI_COMPARTMENT_OCID=fake-compartment\n')
        for name, status in [('LAB', 'TARGET_MISMATCH'), ('UNKNOWN', 'MISSING')]:
            _, data, calls, _ = self.run_main(extra=base + f'OCI_CLI_PROFILE={name}\n', profile_fixture=True)
            self.assertEqual(calls, 1)
            self.assertTrue(any(r['check'].startswith('OCI') and r['status'] == status
                                for r in data['checks']))

    def test_profile_tenancy_needs_no_duplicate_expected_value(self):
        extra = ('OCI_CLI_PROFILE=LAB\nOCI_REGION=us-ashburn-1\n'
                 'OCI_COMPARTMENT_OCID=fake-compartment\n')
        _, data, calls, _ = self.run_main(extra=extra, profile_fixture=True)
        self.assertEqual(calls, 2)
        self.assertFalse(any(r['check'] == 'config:OCI_EXPECTED_TENANCY_OCID' and
                             r['status'] == 'MISSING' for r in data['checks']))
        self.assertTrue(any(r['check'] == 'OCI VCN list in configured compartment' and
                            r['status'] == 'VERIFIED' for r in data['checks']))

    def test_default_and_session_profiles(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            key, token, config = root / 'key', root / 'token', root / 'config'
            key.touch()
            token.touch()
            config.write_text(f'[DEFAULT]\ntenancy=fake-tenancy\nuser=fake-user\n'
                              f'fingerprint=fake-fingerprint\nkey_file={key}\n'
                              f'[SESSION]\nsecurity_token_file={token}\n')
            values = {'OCI_CLI_CONFIG_FILE': str(config), 'OCI_CLI_PROFILE': 'DEFAULT'}
            self.assertEqual(validator.oci_profile(values)[1:], ('fake-tenancy', 'api_key'))
            values.update(OCI_CLI_PROFILE='SESSION', OCI_CLI_AUTH='security_token')
            self.assertEqual(validator.oci_profile(values)[2], 'security_token')
            token.unlink()
            with self.assertRaisesRegex(ValueError, 'missing key or session-token'):
                validator.oci_profile(values)


if __name__ == '__main__':
    unittest.main()
