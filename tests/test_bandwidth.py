import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/lib'))
import bandwidth_infra as b
import bandwidth_test as t
import network as n

spec = importlib.util.spec_from_file_location('bandwidth_sampler', ROOT / 'app/bandwidth/sample.py')
sampler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sampler)


class BandwidthGuards(unittest.TestCase):
    def test_matching_ips_and_reserved_or_overflow_rejected(self):
        net = {'aws_endpoint_subnet_cidr': '10.44.1.0/24', 'oci_probe_subnet_cidr': '10.55.1.0/24'}
        pairs = b.pair_addresses(net, 2, 50)
        self.assertEqual(pairs[0], {'aws_ip': '10.44.1.50', 'oci_ip': '10.55.1.50'})
        self.assertEqual(pairs[1]['oci_ip'], '10.55.1.51')
        for count, first in ((0, 50), (5, 50), (1, 3), (2, 254)):
            with self.assertRaises(n.Stop):
                b.pair_addresses(net, count, first)

    def test_no_network_iam_or_replacement_in_bandwidth(self):
        for kind, actions, destroy in [('aws_vpc', ['create'], False), ('aws_iam_role', ['create'], False),
                                       ('oci_core_virtual_circuit', ['delete'], True), ('aws_instance', ['delete', 'create'], False),
                                       ('aws_instance', ['create'], True)]:
            with self.assertRaises(n.Stop):
                b.review({'resource_changes': [{'mode': 'managed', 'type': kind, 'address': 'test', 'change': {'actions': actions}}]}, destroy)
        self.assertEqual(len(b.review({'resource_changes': [{'mode': 'managed', 'type': 'aws_instance', 'address': 'test', 'change': {'actions': ['create']}}]})), 1)

    def test_replacement_error_identifies_resource_and_forcing_path(self):
        plan = {'resource_changes': [{'mode': 'managed', 'type': 'oci_core_instance',
                'address': 'oci_core_instance.client[0]',
                'change': {'actions': ['delete', 'create'], 'replace_paths': [['metadata']]}}]}
        with self.assertRaises(n.Stop) as caught:
            b.review(plan)
        self.assertIn('oci_core_instance.client[0]', str(caught.exception))
        self.assertIn('metadata', str(caught.exception))
        self.assertIn('No apply allowed', str(caught.exception))

    def test_net_deletion_guard_covers_each_independent_stack(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(n, 'ROOT', Path(folder)):
            n.require_test_stacks_absent()
            for name in ('infra', 'bandwidth'):
                path = Path(folder) / 'state' / name / 'terraform.tfstate'
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({'resources': [{'mode': 'managed', 'instances': [{'attributes': {'id': 'vm'}}]}]}))
                with self.assertRaisesRegex(n.Stop, name):
                    n.require_test_stacks_absent()
                path.write_text('{"resources": []}')
            n.require_test_stacks_absent()

    def test_ramps_are_bounded_and_increasing(self):
        self.assertEqual(t.stream_profile('1,2,4,8,16'), [1, 2, 4, 8, 16])
        for value in ('0', '1,17', '1,1', '2,1', '1,2,3,4,5,6', 'bad'):
            with self.assertRaises(argparse.ArgumentTypeError):
                t.stream_profile(value)

    def test_receiver_throughput_not_sender_and_missing_retransmits_not_zero(self):
        result = {'iperf': {'end': {'sum_received': {'bits_per_second': 480000000, 'bytes': 60000000, 'seconds': 1},
                                    'sum_sent': {'bits_per_second': 500000000}}}}
        summary = t.summarize_stage(result)
        self.assertEqual(summary['receiver_mbps'], 480)
        self.assertIsNone(summary['sender_retransmits'])
        result['iperf']['error'] = 'receiver unavailable'
        with self.assertRaises(n.Stop):
            t.summarize_stage(result)

    def test_proxy_has_strict_keys_and_no_forwarding(self):
        with tempfile.TemporaryDirectory() as folder:
            key = Path(folder) / 'key'; key.write_text('placeholder'); key.chmod(0o600)
            oci, aws = t.ssh_commands({'SSH_PRIVATE_KEY_PATH': str(key)}, {'oci_management_ip': '192.0.2.50', 'aws_private_ip': '10.44.1.50'})
            self.assertIn('StrictHostKeyChecking=yes', oci)
            self.assertIn('ForwardAgent=no', aws)
            self.assertIn('BatchMode=yes', aws)
            self.assertIn('ProxyCommand=', ' '.join(aws))
            self.assertIn('-W %h:%p', ' '.join(aws))

    def test_remote_process_is_bounded_and_can_be_cancelled(self):
        cancel = threading.Event(); cancel.set()
        with self.assertRaises(n.Stop):
            t.remote([sys.executable, '-c', 'import time; time.sleep(30)'], ['ignored'], os.environ.copy(), 5, cancel)
        text = t.remote([sys.executable, '-c', 'print("ok")'], ['ignored'], os.environ.copy(), 5)
        self.assertEqual(text, 'ok\n')

    def test_cpu_usage_and_private_route_validation(self):
        result = sampler.cpu_usage({'cpu0': [10, 0, 10, 80, 0, 0, 0, 0]}, {'cpu0': [30, 0, 20, 150, 0, 0, 0, 0]})
        self.assertEqual(result['cpu0'], 30)
        with self.assertRaises(ValueError):
            sampler.route('8.8.8.8', '10.55.1.50')
        with patch.object(sampler.subprocess, 'check_output', return_value='[{"dev":"eth0","prefsrc":"10.55.1.99"}]'):
            with self.assertRaises(ValueError):
                sampler.route('10.44.1.50', '10.55.1.50')



if __name__ == '__main__':
    unittest.main()
