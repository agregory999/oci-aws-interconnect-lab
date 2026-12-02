from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/lib'))
import verify_deleted_infra as verifier


class InventoryPagination(unittest.TestCase):
    def test_complete_inventory_includes_later_pages_without_mutating_query(self):
        replies = [{'status': '200 OK', 'data': [{'id': 'first'}], 'headers': {'opc-next-page': 'next/page'}},
                   {'status': '200 OK', 'data': [{'id': 'later'}], 'headers': {}}]
        query = {'compartmentId': 'test', 'scope': 'AVAILABILITY_DOMAIN'}
        with patch.object(verifier.infra.n, 'run', side_effect=replies) as run:
            result = verifier.raw_list(['oci'], {}, 'publicIps', query)
        self.assertEqual([x['id'] for x in result], ['first', 'later'])
        second = run.call_args_list[1].args[0][-1]
        self.assertEqual(parse_qs(urlparse(second).query)['page'], ['next/page'])
        self.assertNotIn('page', query)

    def test_failed_later_page_cannot_be_treated_as_absence(self):
        replies = [{'status': '200 OK', 'data': [], 'headers': {'opc-next-page': 'next'}},
                   {'status': '503 Service Unavailable', 'data': None, 'headers': {}}]
        with patch.object(verifier.infra.n, 'run', side_effect=replies):
            with self.assertRaises(verifier.infra.n.Stop):
                verifier.raw_list(['oci'], {}, 'publicIps', {})

    def test_repeated_page_token_is_rejected(self):
        reply = {'status': '200 OK', 'data': [], 'headers': {'opc-next-page': 'same'}}
        with patch.object(verifier.infra.n, 'run', return_value=reply) as run:
            with self.assertRaisesRegex(verifier.infra.n.Stop, 'repeated'):
                verifier.raw_list(['oci'], {}, 'publicIps', {})
        self.assertEqual(run.call_count, 2)


if __name__ == '__main__':
    unittest.main()
