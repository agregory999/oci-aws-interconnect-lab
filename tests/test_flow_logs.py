import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/lib'))
import flow_logs as f


class FlowEvidence(unittest.TestCase):
    def setUp(self):
        self.context = {'oci_private_ip': '10.55.1.119', 'endpoint_private_ips': ['10.44.1.153'],
                        'endpoint_eni_ids': ['eni-005a68ac8ce2474eb'], 'oci_probe_vnic_id': 'vnic-owned'}
        self.start = dt.datetime.fromtimestamp(1000, dt.timezone.utc)
        self.end = dt.datetime.fromtimestamp(1002, dt.timezone.utc)
        self.line = '2 123456789012 eni-005a68ac8ce2474eb 10.55.1.119 10.44.1.153 54321 443 6 5 1000 999 1003 ACCEPT OK'

    def test_aws_filters_old_flows_other_interfaces_and_non_https(self):
        records = f.aws_records({'events': [{'message': self.line}]}, self.context, self.start, self.end)
        self.assertEqual(len(records), 1)
        for bad in [self.line.replace('999 1003', '100 102'), self.line.replace('eni-005a68ac8ce2474eb', 'eni-foreign'),
                    self.line.replace('54321 443', '54321 22'), self.line.replace('10.44.1.153', '10.44.1.99')]:
            self.assertEqual(f.aws_records({'events': [{'message': bad}]}, self.context, self.start, self.end), [])

    def test_oci_record_normalization_and_shared_five_tuple(self):
        content = {'data': {'sourceAddress': '10.55.1.119', 'destinationAddress': '10.44.1.153',
                           'sourcePort': 54321, 'destinationPort': 443, 'protocol': 6, 'packets': 5,
                           'bytesOut': 1000, 'startTime': 999, 'endTime': 1003, 'action': 'ACCEPT', 'status': 'OK'},
                   'oracle': {'vnicocid': 'vnic-owned'}}
        response = {'data': {'results': [{'data': {'logContent': content}}]}}
        oci = f.oci_records(response, self.context, self.start, self.end)
        aws = f.aws_records({'events': [{'message': self.line}]}, self.context, self.start, self.end)
        self.assertEqual(len(f.shared_tuples({'aws': aws, 'oci': oci})), 1)
        content['oracle']['vnicocid'] = 'foreign'
        self.assertEqual(f.oci_records(response, self.context, self.start, self.end), [])

    def test_rejected_flows_and_quality_events_cannot_pass(self):
        records = f.aws_records({'events': [{'message': self.line.replace('ACCEPT', 'REJECT')}]}, self.context, self.start, self.end)
        self.assertEqual(f.accepted(records), [])
        response = {'data': {'results': [{'data': {'logContent': {'data': {'status': 'NODATA'}}}}]}}
        self.assertEqual(f.oci_records(response, self.context, self.start, self.end), [])


if __name__ == '__main__':
    unittest.main()
