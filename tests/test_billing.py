import datetime as dt
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/lib'))
import billing


def bucket(amount, estimated=True):
    return {'TimePeriod': {'Start': '2026-12-01T22:00:00Z', 'End': '2026-12-01T23:00:00Z'},
            'Estimated': estimated, 'Groups': [{'Keys': ['VPC'], 'Metrics': {
                'UnblendedCost': {'Amount': amount, 'Unit': 'USD'}}}]}


class BillingTests(unittest.TestCase):
    def test_complete_hour_window_crosses_utc_day_and_daily_expands(self):
        now = dt.datetime(2026, 12, 2, 0, 20, tzinfo=billing.UTC)
        self.assertEqual(billing.window(now, 1, 'HOURLY'), ('2026-12-01T23:00:00Z', '2026-12-02T00:00:00Z'))
        self.assertEqual(billing.window(now, 1, 'DAILY'), ('2026-12-01', '2026-12-03'))

    def test_decimal_credits_and_currency_totals(self):
        self.assertEqual(billing.summarize([bucket('0.1'), bucket('0.2'), bucket('-0.05')], ['SERVICE']),
                         [{'SERVICE': 'VPC', 'amount': '0.25', 'currency': 'USD'}])

    def test_pagination_account_filter_and_zero_is_not_final_bill(self):
        for amount, expected, status in [('0.12', 0, 'REPORTED_COST'), ('0', 9, 'NO_REPORTED_CHARGE_YET')]:
            with self.subTest(amount=amount), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / '.env.example').write_text('AWS_PROFILE=lab\nAWS_EXPECTED_ACCOUNT_ID=123456789012\nAWS_BILLING_PROFILE=\n')
                replies = [{'Account': '999999999999'}, {'ResultsByTime': [bucket(amount)], 'NextPageToken': 'page2'},
                           {'ResultsByTime': [bucket(amount)]}]
                with patch.object(billing, 'ROOT', root), patch.object(billing, 'query', side_effect=replies) as query, \
                        patch('sys.argv', ['billing', '--hours', '1', '--profile', 'payer']), patch('sys.stdout', io.StringIO()):
                    self.assertEqual(billing.main(), expected)
                report = json.loads(next((root / 'artifacts').glob('*.json')).read_text())
                self.assertEqual(report['status'], status)
                self.assertFalse(report['final_bill_verified'])
                self.assertEqual(report['api_pages'], 2)
                command = query.call_args_list[-1].args[0]
                self.assertIn('page2', command)
                self.assertIn('--no-paginate', command)
                self.assertEqual(json.loads(command[command.index('--filter') + 1])['Dimensions']['Values'], ['123456789012'])

    def test_denied_and_hourly_unavailable_are_not_zero(self):
        for error, status in [('AccessDeniedException: not authorized', 'ACCESS_DENIED'),
                              ('Hourly granularity is not enabled', 'HOURLY_UNAVAILABLE'),
                              ('DataUnavailableException', 'PENDING_DATA')]:
            result = type('Result', (), {'returncode': 1, 'stderr': error})()
            with patch.object(billing.subprocess, 'run', return_value=result):
                with self.assertRaises(billing.BillingError) as raised:
                    billing.query(['aws'], {})
            self.assertEqual(raised.exception.status, status)


if __name__ == '__main__':
    unittest.main()
