"""Shared VPC/VCN monitoring lifecycle. Infrastructure writes only through Terraform."""
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

import infra
import network as n
from verify_deleted_infra import raw_list

ROOT = n.ROOT
STACK = ROOT / 'terraform/mon'
STATE = ROOT / 'state/mon'
ALLOWED = {'aws_cloudwatch_log_group', 'aws_flow_log', 'aws_cloudwatch_dashboard',
           'oci_logging_log_group', 'oci_core_capture_filter', 'oci_logging_log'}


def owned():
    path = STATE / 'terraform.tfstate'
    data = json.loads(path.read_text()) if path.exists() else {}
    return {i['attributes']['id']: r['type'] for r in data.get('resources', []) if r.get('mode') == 'managed'
            for i in r.get('instances', []) if i.get('attributes', {}).get('id')}


def outputs():
    return json.loads((STATE / 'terraform.tfstate').read_text())['outputs']['monitoring']['value']


def snapshot(target):
    """Retain ownership after a partial apply even if root outputs are absent."""
    path = STATE / 'terraform.tfstate'
    prior = json.loads(path.read_text()) if path.exists() else {}
    return {'target': target, 'resource_ids': owned(),
            'outputs': prior.get('outputs', {}).get('monitoring', {}).get('value', {}),
            'other_state_digests': state_digests()}


def require_contract(net):
    if not owned():
        raise n.Stop('Provision shared monitoring with 15_provision_mon.sh before a test stack.')
    out = outputs()
    if out.get('contract_version') != 1 or any(out.get(k) != net.get(k) for k in
            ('lab_id', 'aws_vpc_id', 'oci_vcn_id', 'aws_interconnect_id', 'oci_virtual_circuit_id')):
        raise n.Stop('Monitoring contract differs from net; reconcile monitoring first.')
    return out


def state_digests():
    return {s: n.digest(p) if (p := ROOT / 'state' / s / 'terraform.tfstate').exists() else None
            for s in ('net', 'infra', 'bandwidth')}


def require_tests_absent():
    for stack in ('infra', 'bandwidth'):
        path = ROOT / 'state' / stack / 'terraform.tfstate'
        data = json.loads(path.read_text()) if path.exists() else {}
        if any(r.get('mode') == 'managed' and r.get('instances') for r in data.get('resources', [])):
            raise n.Stop('Remove and verify both test stacks before deleting monitoring: ' + stack)


def require_legacy_absent():
    for stack, kinds in [('infra', {'aws_flow_log', 'oci_logging_log', 'oci_core_capture_filter', 'oci_logging_log_group'}),
                         ('bandwidth', {'aws_cloudwatch_dashboard'})]:
        path = ROOT / 'state' / stack / 'terraform.tfstate'
        data = json.loads(path.read_text()) if path.exists() else {}
        if any(r.get('mode') == 'managed' and r['type'] in kinds and r.get('instances') for r in data.get('resources', [])):
            raise n.Stop('Legacy monitoring still belongs to ' + stack + '; finish its original teardown before creating mon. No automatic state migration.')


def review(plan, destroy=False):
    changes = []
    for r in plan.get('resource_changes', []):
        if r.get('mode') != 'managed':
            continue
        actions = r['change']['actions']
        if r['type'] not in ALLOWED or (destroy and actions not in (['delete'], ['no-op'])) or (not destroy and 'delete' in actions):
            raise n.Stop('Monitoring plan rejected: ' + r['address'] + ' ' + ','.join(actions))
        changes.append({'address': r['address'], 'actions': actions})
    return changes


def fingerprint(destroy):
    files = sorted(STACK.glob('*.tf')) + [STACK / '.terraform.lock.hcl', Path(__file__), Path(n.__file__),
             Path(infra.__file__), ROOT / '.env', STATE / 'inputs.json', STATE / 'terraform.tfstate']
    if not destroy:
        files.append(n.STATE / 'terraform.tfstate')
    return hashlib.sha256(''.join(str(p) + (n.digest(p) if p.exists() else 'missing') for p in files).encode()).hexdigest()


def identity(v, env, aws, oci):
    target = infra.identity(v, env, aws, oci)
    path = STATE / 'identity.json'
    if path.exists() and json.loads(path.read_text()) != target or owned() and not path.exists():
        raise n.Stop('Monitoring identity changed or owned state lacks its identity marker.')
    return target


def collisions(v, env, aws, oci):
    ids = owned()
    group = '/aws/vpc/' + v['lab_id']
    groups = n.run(aws + ['logs', 'describe-log-groups', '--log-group-name-prefix', group], env, json_result=True)['logGroups']
    if any(x['logGroupName'] == group and group not in ids for x in groups):
        raise n.Stop('Intended AWS log group exists outside mon state.')
    name = v['lab_id'] + '-network'
    dashboards = n.run(aws + ['cloudwatch', 'list-dashboards', '--dashboard-name-prefix', name], env, json_result=True)['DashboardEntries']
    if any(x['DashboardName'] == name and name not in ids for x in dashboards):
        raise n.Stop('Intended dashboard exists outside mon state; refusing overwrite.')
    for resource, display, logging in [('logGroups', v['lab_id'] + '-flow', True), ('captureFilters', v['lab_id'] + '-all-flows', False)]:
        items = raw_list(oci, env, resource, {'compartmentId': v['oci_compartment_ocid']}, logging=logging)
        if any(x['displayName'] == display and x['id'] not in ids and x.get('lifecycleState') not in ('DELETED', 'TERMINATED') for x in items):
            raise n.Stop('Intended OCI monitoring name exists outside mon state.')


def check(env, aws, oci):
    out = outputs()
    flow = n.run(aws + ['ec2', 'describe-flow-logs', '--flow-log-ids', out['aws_flow_log_id']], env, json_result=True)['FlowLogs'][0]
    log = n.run(oci + ['logging', 'log', 'get', '--log-group-id', out['oci_log_group_id'], '--log-id', out['oci_log_id']], env, json_result=True)['data']
    capture = n.run(oci + ['network', 'capture-filter', 'get', '--capture-filter-id', out['oci_capture_filter_id']], env, json_result=True)['data']
    source = log.get('configuration', {}).get('source', {})
    rules = capture.get('flow-log-capture-filter-rules', [])
    checks = {'aws_vpc_scope': flow.get('ResourceId') == out['aws_vpc_id'] and flow.get('TrafficType') == 'ALL',
              'aws_flow_active': flow.get('FlowLogStatus') == 'ACTIVE' and flow.get('DeliverLogsStatus') != 'FAILED',
              'oci_vcn_scope': source.get('category') == 'vcn' and source.get('resource') == out['oci_vcn_id'] and source.get('parameters', {}).get('capture_filter') == out['oci_capture_filter_id'],
              'oci_filter_available': capture.get('lifecycle-state') == 'AVAILABLE',
              'oci_log_active': log.get('lifecycle-state') == 'ACTIVE' and log.get('is-enabled') is True,
              'oci_all_flows': len(rules) == 1 and rules[0].get('sampling-rate') == 1 and rules[0].get('rule-action') == 'INCLUDE' and rules[0].get('flow-log-type') == 'ALL' and rules[0].get('is-enabled') is True and rules[0].get('protocol') in (None, '', 'all', 'ALL') and all(rules[0].get(k) in (None, '', '0.0.0.0/0') for k in ('source-cidr', 'destination-cidr')) and all(not rules[0].get(k) for k in ('tcp-options', 'udp-options', 'icmp-options'))}
    n.run(aws + ['cloudwatch', 'get-dashboard', '--dashboard-name', out['aws_dashboard_name']], env, json_result=True)
    print(json.dumps(checks, indent=2)); print('AWS dashboard:', out['aws_dashboard_url'])
    print('Configuration health only; run fresh traffic and query logs to prove delivery.')
    if not all(checks.values()):
        raise n.Stop('Monitoring API health incomplete.')


def verify_deleted(manifest, v, env, aws, oci, target):
    data = json.loads(manifest.read_text())
    if data['target'] != target:
        raise n.Stop('Teardown manifest target differs from configured identity.')
    old = data['outputs']; ids = data['resource_ids']
    if not all(old.get(k) for k in ('aws_log_group', 'aws_dashboard_name', 'oci_log_group_id', 'oci_capture_filter_id')):
        raise n.Stop('Partial-deployment manifest lacks complete outputs; inspect retained owned IDs before claiming absence.')
    flow = n.run(aws + ['ec2', 'describe-flow-logs'], env, json_result=True)['FlowLogs']
    logs = n.run(aws + ['logs', 'describe-log-groups', '--log-group-name-prefix', old['aws_log_group']], env, json_result=True)['logGroups']
    dashboards = n.run(aws + ['cloudwatch', 'list-dashboards', '--dashboard-name-prefix', old['aws_dashboard_name']], env, json_result=True)['DashboardEntries']
    groups = raw_list(oci, env, 'logGroups', {'compartmentId': v['oci_compartment_ocid']}, logging=True)
    filters = raw_list(oci, env, 'captureFilters', {'compartmentId': v['oci_compartment_ocid']})
    checks = {'aws_flow_absent': not any(x['FlowLogId'] in ids and x['FlowLogStatus'] != 'DELETED' for x in flow),
              'aws_log_group_absent': not any(x['logGroupName'] == old['aws_log_group'] for x in logs),
              'aws_dashboard_absent': not any(x['DashboardName'] == old['aws_dashboard_name'] for x in dashboards),
              'oci_log_group_and_log_absent': not any(x['id'] == old['oci_log_group_id'] for x in groups),
              'oci_capture_filter_absent': not any(x['id'] == old['oci_capture_filter_id'] and x.get('lifecycleState') != 'TERMINATED' for x in filters),
              'mon_state_empty': not owned(), 'other_states_unchanged': state_digests() == data['other_state_digests']}
    print(json.dumps(checks, indent=2))
    (manifest.parent / 'live-mon-deletion-checks.json').write_text(json.dumps(checks, indent=2) + '\n')
    return 0 if all(checks.values()) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--plan-only', action='store_true'); modes.add_argument('--apply', action='store_true')
    modes.add_argument('--check', action='store_true'); modes.add_argument('--verify-deleted', type=Path)
    parser.add_argument('--destroy', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True); n.STATE.mkdir(parents=True, exist_ok=True)
    (ROOT / 'artifacts').mkdir(exist_ok=True)
    with (n.STATE / 'operation.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise n.Stop('Another test or infrastructure operation is running.') from None
        v, env, aws, oci = n.load_configuration()
        target = identity(v, env, aws, oci)
        if args.verify_deleted:
            return verify_deleted(args.verify_deleted, v, env, aws, oci, target)
        if args.check:
            net = json.loads((n.STATE / 'terraform.tfstate').read_text())['outputs']['network']['value']
            require_contract(net); check(env, aws, oci); return 0
        if args.destroy:
            require_tests_absent()
        else:
            require_legacy_absent()
        inputs = STATE / 'inputs.json'
        if not args.destroy:
            net = json.loads((n.STATE / 'terraform.tfstate').read_text())['outputs']['network']['value']
            infra.require_ready(net, v)
            values = {k: v[k] for k in ('lab_id', 'aws_region', 'aws_expected_account_id', 'oci_region', 'oci_tenancy_ocid', 'oci_compartment_ocid', 'oci_profile', 'oci_auth')}
            role = infra.config()['AWS_VPC_FLOW_LOG_ROLE_ARN']
            if not re.fullmatch(r'arn:aws:iam::' + v['aws_expected_account_id'] + r':role/[\w+=,.@/-]+', role):
                raise n.Stop('Precreate the expected account flow-log role manually.')
            n.run(aws + ['iam', 'get-role', '--role-name', role.split('/')[-1]], env, json_result=True)
            values.update(network=net, flow_log_role_arn=role)
            encoded = json.dumps(values, indent=2) + '\n'
            if args.apply and (not inputs.exists() or inputs.read_text() != encoded):
                raise n.Stop('Monitoring inputs changed; plan again.')
            collisions(v, env, aws, oci)
            inputs.write_text(encoded)
        elif not inputs.exists():
            raise n.Stop('Monitoring retained inputs missing; preserve state.')
        tf = ['terraform', '-chdir=' + str(STACK)]
        pending = STATE / 'pending-plan.json'
        if args.apply:
            meta = json.loads(pending.read_text()) if pending.exists() else {}
            path = Path(meta.get('plan', '/missing'))
            if not meta or meta['destroy'] != args.destroy or meta['target'] != target or not 0 <= time.time() - meta['created_epoch'] <= 3600 or fingerprint(args.destroy) != meta['configuration_sha256'] or not path.is_file() or n.digest(path) != meta['plan_sha256']:
                raise n.Stop('Saved monitoring plan missing/stale/changed; plan again.')
            review(n.run(tf + ['show', '-json', str(path)], env, json_result=True), args.destroy)
            baseline = snapshot(target)
            manifest = path.parent / 'before-apply-manifest.json'
            manifest.write_text(json.dumps(baseline, indent=2) + '\n')
            (STATE / 'identity.json').write_text(json.dumps(target, indent=2) + '\n')
            log = path.parent / dt.datetime.now(dt.timezone.utc).strftime('apply-%Y%m%dT%H%M%S%fZ.log')
            n.stream_apply(tf + ['apply', '-input=false', '-no-color', str(path)], env, log)
            (path.parent / 'applied.json').write_text(json.dumps(meta, indent=2) + '\n'); pending.unlink()
            print('Monitoring Terraform operation complete.')
            if args.destroy:
                print('Absence check: ./scripts/15_provision_mon.sh --verify-deleted ' + str(manifest))
            return 0
        folder = Path(tempfile.mkdtemp(prefix=dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ-mon-'), dir=ROOT / 'artifacts'))
        print(n.run(tf + ['init', '-input=false', '-lockfile=readonly', '-no-color'], env, timeout=300), end='')
        print(n.run(tf + ['validate', '-no-color'], env), end='')
        path = folder / 'mon.tfplan'
        command = tf + ['plan', '-input=false', '-no-color', '-lock-timeout=30s', '-var-file=' + str(inputs), '-out=' + str(path)]
        if args.destroy:
            command.append('-destroy')
        output = n.run(command, env, timeout=1200); print(output, end=''); (folder / 'plan.txt').write_text(output)
        changes = review(n.run(tf + ['show', '-json', str(path)], env, json_result=True), args.destroy)
        meta = {'plan': str(path), 'destroy': args.destroy, 'target': target, 'created_epoch': time.time(),
                'configuration_sha256': fingerprint(args.destroy), 'plan_sha256': n.digest(path), 'changes': changes}
        (folder / 'plan-summary.json').write_text(json.dumps(meta, indent=2) + '\n'); pending.write_text(json.dumps(meta, indent=2) + '\n')
        print('Saved monitoring plan:', path)
        print('Logging ingestion/storage and dashboards can incur charges; 100% flow sampling is not packet capture or guaranteed lossless delivery.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (n.Stop, OSError, ValueError, KeyError, IndexError) as exc:
        print('STOP:', str(exc) if isinstance(exc, n.Stop) else 'Monitoring configuration or inventory unavailable.', file=sys.stderr)
        sys.exit(6)
