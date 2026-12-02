import importlib.util
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

LIB = Path(__file__).resolve().parents[1] / 'scripts/lib'
sys.path.insert(0, str(LIB))
spec = importlib.util.spec_from_file_location('network', LIB / 'network.py')
network = importlib.util.module_from_spec(spec)
spec.loader.exec_module(network)


class NetworkGuards(unittest.TestCase):
    def test_foundation_rejects_circuits_and_iam_even_when_create_only(self):
        for kind in ('oci_core_virtual_circuit', 'awscc_interconnect_connection', 'aws_iam_role', 'aws_vpc_endpoint'):
            data = {'resource_changes': [{'mode': 'managed', 'type': kind, 'address': kind + '.x',
                                         'change': {'actions': ['create']}}]}
            with self.assertRaisesRegex(network.Stop, 'allowlist'):
                network.review_plan(data, False)

    def test_creation_cannot_silently_replace_networks(self):
        data = {'resource_changes': [{'mode': 'managed', 'type': 'aws_vpc', 'address': 'aws_vpc.lab',
                                     'change': {'actions': ['delete', 'create']}}]}
        with self.assertRaisesRegex(network.Stop, 'deletion/replacement'):
            network.review_plan(data, False)
        data['resource_changes'][0]['change']['actions'] = ['create']
        with self.assertRaisesRegex(network.Stop, 'creation/update'):
            network.review_plan(data, True)

    def test_overlap_is_allowed_only_for_state_owned_network(self):
        import ipaddress
        inventory = [{'id': 'vpc-other', 'cidrs': ['10.44.0.0/16']}]
        requested = ipaddress.ip_network('10.44.1.0/24')
        with self.assertRaisesRegex(network.Stop, 'outside this Terraform state'):
            network.assert_no_overlap(requested, inventory, {})
        network.assert_no_overlap(requested, inventory, {'vpc-other': 'aws_vpc'})

    def test_wrong_account_stops_before_any_other_cloud_read(self):
        with patch.object(network, 'run', return_value={'Account': 'wrong', 'Arn': 'user'}) as run:
            with self.assertRaisesRegex(network.Stop, 'target mismatch'):
                network.preflight({'aws_expected_account_id': '123456789012'}, {}, ['aws'], ['oci'])
        self.assertEqual(run.call_count, 1)

    def test_saved_plan_must_match_identity_content_age_and_config(self):
        with tempfile.TemporaryDirectory() as folder:
            plan = Path(folder) / 'plan'
            plan.write_bytes(b'original binary plan')
            target = {'aws_account': 'lab'}
            meta = {'created_epoch': 1000, 'target': target, 'plan': str(plan),
                    'plan_sha256': network.digest(plan), 'configuration_sha256': 'current'}
            with patch.object(network, 'configuration_hash', return_value='current'):
                self.assertEqual(network.validate_saved_plan(meta, target, now=1100), plan)
                with self.assertRaisesRegex(network.Stop, 'older than one hour'):
                    network.validate_saved_plan(meta, target, now=5000)
                with self.assertRaisesRegex(network.Stop, 'Identity or configuration changed'):
                    network.validate_saved_plan(meta, {'aws_account': 'other'}, now=1100)
                plan.write_bytes(b'modified plan')
                with self.assertRaisesRegex(network.Stop, 'missing or changed'):
                    network.validate_saved_plan(meta, target, now=1100)
            with patch.object(network, 'configuration_hash', return_value='changed'):
                with self.assertRaisesRegex(network.Stop, 'configuration changed'):
                    network.validate_saved_plan(meta, target, now=1100)

    def test_profile_credentials_and_inherited_tf_overrides_do_not_enter_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            template = (LIB.parents[1] / '.env.example').read_text()
            (root / '.env.example').write_text(template)
            values = {'AWS_PROFILE': 'lab', 'AWS_EXPECTED_ACCOUNT_ID': '123456789012',
                      'OCI_CLI_PROFILE': 'LAB', 'OCI_COMPARTMENT_OCID': 'fake-compartment',
                      'ADMIN_SOURCE_CIDR': '192.0.2.10/32'}
            lines = [line.partition('=')[0] + '=' + values[line.partition('=')[0]]
                     if line.partition('=')[0] in values else line for line in template.splitlines()]
            (root / '.env').write_text('\n'.join(lines) + '\n')
            ambient = {'PATH': os.environ['PATH'], 'TF_VAR_lab_id': 'other-lab',
                       'TF_CLI_ARGS_plan': '-destroy', 'TF_LOG': 'TRACE',
                       'OCI_PRIVATE_KEY': 'do-not-copy-secret'}
            with patch.object(network, 'ROOT', root), patch.dict(os.environ, ambient, clear=True), \
                 patch.object(network.access, 'oci_profile', return_value=(Path('~/.oci/config').expanduser(), 'fake-tenancy', 'api_key')):
                variables, env, _, _ = network.load_configuration()
            self.assertNotIn('do-not-copy-secret', json.dumps(variables))
            self.assertNotIn('TF_CLI_ARGS_plan', env)
            self.assertNotIn('TF_VAR_lab_id', env)
            self.assertNotIn('TF_LOG', env)
            self.assertNotIn('OCI_PRIVATE_KEY', env)
            self.assertEqual(env['AWS_PROFILE'], 'lab')

    def test_created_or_attempted_proposal_cannot_be_dropped_by_default(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            with patch.object(network, 'STATE', state), patch.object(network, 'state_resources', return_value={}):
                self.assertEqual(network.select_phase(), 'foundation')
                (state / 'phase.json').write_text(json.dumps({'phase': 'oci-proposal'}))
                self.assertEqual(network.select_phase(), 'oci-proposal')
                with self.assertRaisesRegex(network.Stop, 'downgrade'):
                    network.select_phase('foundation')
                self.assertEqual(network.select_phase('foundation', remove_proposal=True), 'foundation')
            with patch.object(network, 'STATE', state), patch.object(network, 'state_resources', return_value={'vc': network.PROPOSAL_TYPE}):
                (state / 'phase.json').write_text(json.dumps({'phase': 'foundation'}))
                self.assertEqual(network.select_phase(), 'oci-proposal')

    def test_proposal_plan_cannot_modify_foundation_or_accept_aws(self):
        def change(kind, actions):
            return {'mode': 'managed', 'type': kind, 'address': kind + '.x', 'change': {'actions': actions}}
        data = {'resource_changes': [change('aws_vpc', ['no-op']), change(network.PROPOSAL_TYPE, ['create'])]}
        self.assertEqual(len(network.review_plan(data, False, 'oci-proposal')), 2)
        data['resource_changes'][0] = change('aws_vpc', ['update'])
        with self.assertRaisesRegex(network.Stop, 'foundation resources unchanged'):
            network.review_plan(data, False, 'oci-proposal')
        data = {'resource_changes': [change('awscc_interconnect_connection', ['create'])]}
        with self.assertRaisesRegex(network.Stop, 'allowlist'):
            network.review_plan(data, False, 'oci-proposal')

    def test_circuit_only_cleanup_preserves_foundation(self):
        data = {'resource_changes': [{'mode': 'managed', 'type': network.PROPOSAL_TYPE,
                                     'address': 'oci_core_virtual_circuit.aws[0]', 'change': {'actions': ['delete']}}]}
        network.review_plan(data, False, 'foundation', remove_proposal=True)
        data['resource_changes'].append({'mode': 'managed', 'type': 'oci_core_vcn',
                                        'address': 'oci_core_vcn.lab', 'change': {'actions': ['delete']}})
        with self.assertRaisesRegex(network.Stop, 'cannot alter foundation'):
            network.review_plan(data, False, 'foundation', remove_proposal=True)

    def test_reports_and_error_text_redact_generated_activation_keys(self):
        payload = {'resources': [{'instances': [{'attributes': {'id': 'vc-123',
                    'provider_service_key_name': 'secret-activation-token', 'reference_comment': 'secret-reference'}}]}]}
        safe = network.redact_document(payload)
        self.assertNotIn('secret-activation-token', json.dumps(safe))
        self.assertNotIn('secret-reference', json.dumps(safe))
        self.assertIn('vc-123', json.dumps(safe))
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / 'terraform.tfstate').write_text(json.dumps(payload))
            with patch.object(network, 'STATE', state):
                text = network.redact_text('error: secret-activation-token\n  + activation_key = "new-unknown-token"\n')
        self.assertNotIn('secret-activation-token', text)
        self.assertNotIn('new-unknown-token', text)

    def test_acceptance_and_routing_changes_are_separate(self):
        def c(kind, actions):
            return {'mode': 'managed', 'type': kind, 'address': kind + '.x', 'change': {'actions': actions}}
        data = {'resource_changes': [c(network.PROPOSAL_TYPE, ['no-op']), c(network.ACCEPTANCE_TYPE, ['create'])]}
        network.review_plan(data, False, 'aws-acceptance')
        data['resource_changes'][0]['change']['actions'] = ['update']
        with self.assertRaisesRegex(network.Stop, 'dependencies unchanged'):
            network.review_plan(data, False, 'aws-acceptance')
        data = {'resource_changes': [c(network.ACCEPTANCE_TYPE, ['no-op']), c(network.ROUTING_TYPE, ['create'])]}
        network.review_plan(data, False, 'interconnect')
        data['resource_changes'][0]['change']['actions'] = ['update']
        with self.assertRaisesRegex(network.Stop, 'dependencies unchanged'):
            network.review_plan(data, False, 'interconnect')

    def test_accepted_pair_cannot_downgrade_to_proposal_or_use_oci_only_cleanup(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(network, 'STATE', Path(folder)), \
             patch.object(network, 'state_resources', return_value={'aws': network.ACCEPTANCE_TYPE, 'oci': network.PROPOSAL_TYPE}):
            self.assertEqual(network.select_phase(), 'aws-acceptance')
            with self.assertRaisesRegex(network.Stop, 'downgrade'):
                network.select_phase('oci-proposal')
            with self.assertRaisesRegex(network.Stop, 'remove-interconnect'):
                network.select_phase('foundation', remove_proposal=True)
            self.assertEqual(network.select_phase('foundation', remove_interconnect=True), 'foundation')

    def test_pending_acceptance_can_refresh_but_cannot_advance_to_routing(self):
        attrs = {'shared_connection_uuid': 'shared', 'connection_id': 'owned'}
        data = {'sharedId': 'shared', 'bandwidth': '500Mbps', 'billingTier': None, 'state': 'pending'}
        with patch.object(network, 'resource_attributes', return_value=attrs), \
             patch.object(network, 'load_activation_key', return_value=(Path('/private/key'), 'secret')), \
             patch.object(network, 'state_resources', return_value={'owned': network.ACCEPTANCE_TYPE}), \
             patch.object(network, 'read_aws_connection', return_value=data):
            self.assertEqual(network.acceptance_preflight({'aws_expected_account_id': 'lab'}, {}, [], [], 'aws-acceptance'), '/private/key')
            with self.assertRaises(network.Stop):
                network.acceptance_preflight({'aws_expected_account_id': 'lab'}, {}, [], [], 'interconnect')
            for state, tier in [('pending', 2), ('available', None), ('failed', 1)]:
                data.update(state=state, billingTier=tier)
                with self.assertRaises(network.Stop):
                    network.acceptance_preflight({'aws_expected_account_id': 'lab'}, {}, [], [], 'aws-acceptance')

    def test_activation_key_must_match_account_capacity_and_shared_circuit(self):
        payload = {'destinationAccountId': '123456789012', 'connectionSizeMbps': 500, 'sharedConnectionUuid': 'uuid'}
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            path = state / 'activation-key.txt'
            token = base64.b64encode(json.dumps(payload).encode()).decode()
            path.write_text(token)
            path.chmod(0o600)
            with patch.object(network, 'STATE', state):
                self.assertEqual(network.load_activation_key('123456789012', 'uuid'), (path, token))
                for account, shared in [('999999999999', 'uuid'), ('123456789012', 'other')]:
                    with self.assertRaisesRegex(network.Stop, 'does not match'):
                        network.load_activation_key(account, shared)
                bad = dict(payload, connectionSizeMbps=1000)
                path.write_text(base64.b64encode(json.dumps(bad).encode()).decode())
                with self.assertRaisesRegex(network.Stop, 'does not match'):
                    network.load_activation_key('123456789012', 'uuid')
                path.write_text(token)
                path.chmod(0o644)
                with self.assertRaisesRegex(network.Stop, 'owner-only'):
                    network.load_activation_key('123456789012', 'uuid')

    def test_temporary_proposal_request_is_private_and_deleted_on_error(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            def fail(command, env, **kwargs):
                file = Path(command[-1].removeprefix('file://'))
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)
                self.assertEqual(json.loads(file.read_text()), {'activationKey': 'do-not-log'})
                raise network.Stop('read failed')
            with patch.object(network, 'STATE', state), patch.object(network, 'run', side_effect=fail):
                with self.assertRaisesRegex(network.Stop, 'read failed'):
                    network.describe_proposal(['aws'], {}, 'do-not-log')
            self.assertEqual(list(state.iterdir()), [])

    def test_key_file_value_is_redacted_before_it_enters_state(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / 'activation-key.txt').write_text('private-handoff-token')
            with patch.object(network, 'STATE', state):
                self.assertNotIn('private-handoff-token', network.redact_text('API rejected private-handoff-token'))

    def test_pair_only_cleanup_never_removes_foundation(self):
        changes = [{'mode': 'managed', 'type': kind, 'address': kind + '.x', 'change': {'actions': ['delete']}}
                   for kind in (network.PROPOSAL_TYPE, network.ACCEPTANCE_TYPE, network.ROUTING_TYPE)]
        network.review_plan({'resource_changes': changes}, False, 'foundation', remove_interconnect=True)
        changes.append({'mode': 'managed', 'type': 'aws_vpc', 'address': 'aws_vpc.lab', 'change': {'actions': ['delete']}})
        with self.assertRaisesRegex(network.Stop, 'cannot alter foundation'):
            network.review_plan({'resource_changes': changes}, False, 'foundation', remove_interconnect=True)


if __name__ == '__main__':
    unittest.main()
