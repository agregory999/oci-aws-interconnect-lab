import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/lib'))
import monitoring as m
import network as n
import flow_logs as f


class MonitoringTests(unittest.TestCase):
    def test_monitoring_rejects_network_iam_and_replacements(self):
        for kind, actions, destroy in [('aws_vpc', ['create'], False), ('aws_iam_role', ['create'], False),
                ('oci_logging_log', ['delete', 'create'], False), ('aws_flow_log', ['create'], True)]:
            with self.assertRaises(n.Stop):
                m.review({'resource_changes': [{'mode': 'managed', 'address': 'test', 'type': kind,
                           'change': {'actions': actions}}]}, destroy)
        self.assertEqual(len(m.review({'resource_changes': [{'mode': 'managed', 'address': 'test', 'type': 'aws_flow_log',
                                                       'change': {'actions': ['create']}}]})), 1)

    def test_partial_apply_can_retain_owned_ids_without_root_outputs(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(m, 'STATE', Path(folder)), patch.object(m, 'state_digests', return_value={'net': 'unchanged'}):
            (Path(folder) / 'terraform.tfstate').write_text(json.dumps({'resources': [
                {'mode': 'managed', 'type': 'aws_flow_log', 'instances': [{'attributes': {'id': 'fl-partial'}}]}]}))
            baseline = m.snapshot({'lab_id': 'test'})
            self.assertEqual(baseline['resource_ids'], {'fl-partial': 'aws_flow_log'})
            self.assertEqual(baseline['outputs'], {})
            self.assertEqual(baseline['other_state_digests'], {'net': 'unchanged'})
            self.assertEqual(baseline['target'], {'lab_id': 'test'})

    def test_missing_or_foreign_monitoring_contract_cannot_provision_tests(self):
        with patch.object(m, 'owned', return_value={}):
            with self.assertRaises(n.Stop):
                m.require_contract({})
        with patch.object(m, 'owned', return_value={'flow': 'aws_flow_log'}), patch.object(m, 'outputs', return_value={'contract_version': 1, 'aws_vpc_id': 'foreign'}):
            with self.assertRaises(n.Stop):
                m.require_contract({'aws_vpc_id': 'expected'})

    def test_monitoring_teardown_waits_for_both_workload_states(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(m, 'ROOT', Path(folder)):
            m.require_tests_absent()
            for stack in ('infra', 'bandwidth'):
                p = Path(folder) / 'state' / stack / 'terraform.tfstate'
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps({'resources': [{'mode': 'managed', 'type': 'aws_instance', 'instances': [{}]}]}))
                with self.assertRaises(n.Stop):
                    m.require_tests_absent()
                p.write_text('{"resources": []}')

    def test_mon_blocks_net_destroy(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(n, 'ROOT', Path(folder)):
            p = Path(folder) / 'state/mon/terraform.tfstate'; p.parent.mkdir(parents=True)
            p.write_text(json.dumps({'resources': [{'mode': 'managed', 'instances': [{}]}]}))
            with self.assertRaisesRegex(n.Stop, 'mon'):
                n.require_test_stacks_absent()

    def test_legacy_resources_cannot_be_silently_adopted(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(m, 'ROOT', Path(folder)):
            p = Path(folder) / 'state/infra/terraform.tfstate'; p.parent.mkdir(parents=True)
            p.write_text(json.dumps({'resources': [{'mode': 'managed', 'type': 'oci_logging_log', 'instances': [{}]}]}))
            with self.assertRaisesRegex(n.Stop, 'Legacy monitoring'):
                m.require_legacy_absent()

    def test_bandwidth_port_match_is_separate_from_smoke(self):
        import datetime as dt
        context = {'oci_private_ip': '10.55.1.50', 'endpoint_private_ips': ['10.44.1.50'],
                   'endpoint_eni_ids': ['eni-1234'], 'port': 5201}
        start = dt.datetime.fromtimestamp(1000, dt.timezone.utc)
        end = dt.datetime.fromtimestamp(1200, dt.timezone.utc)
        line = '2 123456789012 eni-1234 10.55.1.50 10.44.1.50 54321 5201 6 5 1000 999 1203 ACCEPT OK'
        self.assertEqual(len(f.aws_records({'events': [{'message': line}]}, context, start, end)), 1)
        context.pop('port')
        self.assertEqual(f.aws_records({'events': [{'message': line}]}, context, start, end), [])


if __name__ == '__main__':
    unittest.main()
