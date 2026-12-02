import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/lib'))
import infra


class InfrastructureGuards(unittest.TestCase):
    def test_destroy_manifest_retains_boot_disk_without_userdata_or_net_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            statepath, netpath = root / 'infra', root / 'net'
            statepath.mkdir(); netpath.mkdir()
            (statepath / 'inputs.json').write_text(json.dumps({'network': {'lab_id': 'lab'}, 'availability_domain': 'AD'}))
            (statepath / 'terraform.tfstate').write_text(json.dumps({'resources': [{
                'type': 'oci_core_instance', 'name': 'probe', 'mode': 'managed', 'instances': [{'attributes': {
                    'id': 'instance', 'boot_volume_id': 'boot', 'metadata': {'user_data': 'NEVER_EXPORT'}}}]}],
                'outputs': {'infra': {'value': {'instance_id': 'instance'}}}}))
            (netpath / 'terraform.tfstate').write_text('PRIVATE_ACTIVATION_TOKEN')
            with patch.object(infra, 'STATE', statepath), patch.object(infra.n, 'STATE', netpath):
                manifest = infra.destroy_manifest()
            self.assertEqual(manifest['boot_volume_id'], 'boot')
            self.assertNotIn('NEVER_EXPORT', json.dumps(manifest))
            self.assertNotIn('PRIVATE_ACTIVATION_TOKEN', json.dumps(manifest))

    def test_raw_http_503_is_never_an_empty_inventory(self):
        with patch.object(infra.n, 'run', return_value={'status': '503 Service Unavailable', 'data': {'code': 'Unavailable'}}) as run, \
             patch.object(infra.time, 'sleep'):
            with self.assertRaisesRegex(infra.n.Stop, 'refusing to infer'):
                infra.instance_inventory([], {}, 'https://example.invalid')
            self.assertEqual(run.call_count, 3)

    def test_pending_or_wrong_account_network_cannot_create_workloads(self):
        v = {'lab_id': 'lab', 'aws_expected_account_id': '123456789012', 'aws_region': 'us-east-1',
             'oci_tenancy_ocid': 'tenancy', 'oci_compartment_ocid': 'compartment', 'oci_region': 'us-ashburn-1'}
        net = dict(v, aws_account_id=v['aws_expected_account_id'], interconnect_ready=True)
        infra.require_ready(net, v)
        for key, value in [('interconnect_ready', False), ('aws_account_id', 'other'), ('lab_id', 'other')]:
            bad = dict(net, **{key: value})
            with self.assertRaises(infra.n.Stop):
                infra.require_ready(bad, v)

    def test_infra_never_mutates_network_or_iam_and_rejects_replacements(self):
        for kind, actions, destroy in [('aws_vpc', ['create'], False), ('aws_iam_role', ['create'], False),
                                        ('oci_core_virtual_circuit', ['delete'], True),
                                        ('oci_core_instance', ['delete', 'create'], False),
                                        ('aws_vpc_endpoint', ['create'], True)]:
            with self.assertRaises(infra.n.Stop):
                infra.review({'resource_changes': [{'mode': 'managed', 'type': kind, 'address': 'test',
                                                   'change': {'actions': actions}}]}, destroy)

    def test_lambda_payload_and_hash_match(self):
        import base64
        import hashlib
        spec = importlib.util.spec_from_file_location('echo', ROOT / 'app/lambda_echo/handler.py')
        echo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(echo)
        class Context:
            invoked_function_arn = 'function'
            aws_request_id = 'request'
        raw = b'round trip\x00\xff'
        event = {'nonce': 'unique', 'payload_b64': base64.b64encode(raw).decode()}
        result = echo.handler(event, Context())
        self.assertEqual(result['payload_b64'], event['payload_b64'])
        self.assertEqual(result['sha256'], hashlib.sha256(raw).hexdigest())
        with self.assertRaises(ValueError):
            echo.handler({'nonce': 'n', 'payload_b64': 'not base64!'}, Context())

    def test_probe_rejects_public_endpoint_or_wrong_private_ip(self):
        spec = importlib.util.spec_from_file_location('probe', ROOT / 'app/probe/probe.py')
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)
        with self.assertRaises(ValueError):
            probe.validate_endpoint('lambda.us-east-1.amazonaws.com', ['10.44.1.2'])
        host = 'vpce-123-abc.lambda.us-east-1.vpce.amazonaws.com'
        with patch.object(probe.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', ('10.44.1.99', 443))]):
            with self.assertRaises(ValueError):
                probe.validate_endpoint(host, ['10.44.1.2'])


if __name__ == '__main__':
    unittest.main()
