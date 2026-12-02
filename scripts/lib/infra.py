"""Plan/apply workload resources in an isolated state; IAM is operator-owned."""
import argparse
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import zipfile

import network as n

ROOT = n.ROOT
STACK = ROOT / 'terraform/infra'
STATE = ROOT / 'state/infra'
PENDING = STATE / 'pending-plan.json'
ALLOWED = {'aws_cloudwatch_log_group', 'aws_lambda_function', 'aws_security_group',
           'aws_vpc_security_group_ingress_rule', 'aws_vpc_endpoint', 'aws_flow_log',
           'oci_core_network_security_group', 'oci_core_network_security_group_security_rule', 'oci_core_instance',
           'oci_logging_log_group', 'oci_logging_log', 'oci_core_capture_filter'}


def config():
    allowed = {l.partition('=')[0] for l in (ROOT / '.env.example').read_text().splitlines() if l and not l.startswith('#')}
    values = n.access.dotenv(ROOT / '.env.example', allowed)
    values.update({k: os.environ[k] for k in allowed if os.environ.get(k)})
    values.update(n.access.dotenv(ROOT / '.env', allowed))
    return values


def owned():
    path = STATE / 'terraform.tfstate'
    if not path.exists():
        return {}
    return {i['attributes']['id']: r['type'] for r in json.loads(path.read_text()).get('resources', [])
            if r.get('mode') == 'managed' for i in r.get('instances', []) if i.get('attributes', {}).get('id')}


def identity(v, env, aws, oci):
    who = n.run(aws + ['sts', 'get-caller-identity'], env, json_result=True)
    if who['Account'] != v['aws_expected_account_id'] or who['Arn'].endswith(':root'):
        raise n.Stop('AWS target mismatch or root identity.')
    parent = v['oci_compartment_ocid']
    for _ in range(20):
        if parent == v['oci_tenancy_ocid']:
            break
        item = n.run(oci + ['iam', 'compartment', 'get', '--compartment-id', parent], env, json_result=True)['data']
        if item['lifecycle-state'] != 'ACTIVE':
            raise n.Stop('OCI compartment is not active.')
        parent = item['compartment-id']
    else:
        raise n.Stop('Cannot establish compartment tenancy.')
    target = {k: v[k] for k in ('lab_id', 'aws_expected_account_id', 'aws_region', 'oci_tenancy_ocid', 'oci_compartment_ocid', 'oci_region')}
    target['aws_principal_arn'] = who['Arn']
    marker = STATE / 'identity.json'
    if marker.exists() and json.loads(marker.read_text()) != target:
        raise n.Stop('Infrastructure identity changed.')
    if owned() and not marker.exists():
        raise n.Stop('Infrastructure state has no identity marker.')
    return target


def require_ready(net, v):
    matches = {'lab_id': v['lab_id'], 'aws_account_id': v['aws_expected_account_id'], 'aws_region': v['aws_region'],
               'oci_tenancy_ocid': v['oci_tenancy_ocid'], 'oci_compartment_ocid': v['oci_compartment_ocid'], 'oci_region': v['oci_region']}
    if net.get('interconnect_ready') is not True or any(net.get(k) != x for k, x in matches.items()):
        raise n.Stop('Matching net.interconnect_ready=true is required; finish network provisioning/routing first.')


def inputs(v, c):
    keys = {'function_name': 'LAMBDA_FUNCTION_NAME', 'lambda_role_arn': 'AWS_LAMBDA_EXECUTION_ROLE_ARN',
            'test_role_arn': 'AWS_TEST_ROLE_ARN',
            'availability_domain': 'OCI_AVAILABILITY_DOMAIN', 'image_ocid': 'OCI_IMAGE_OCID', 'probe_shape': 'OCI_PROBE_SHAPE'}
    result = {k: v[k] for k in ('lab_id', 'aws_region', 'aws_expected_account_id', 'oci_region', 'oci_tenancy_ocid',
                                'oci_compartment_ocid', 'oci_profile', 'oci_auth', 'admin_source_cidr')}
    if any(not c.get(k) for k in (*keys.values(), 'SSH_PUBLIC_KEY_PATH')):
        raise n.Stop('Missing infrastructure configuration; see .env.example.')
    result.update({k: c[x] for k, x in keys.items()})
    for key in ('lambda_role_arn', 'test_role_arn'):
        if not re.fullmatch(r'arn:aws:iam::' + v['aws_expected_account_id'] + r':role/[\w+=,.@/-]+', result[key]):
            raise n.Stop('Use precreated roles in the expected AWS account.')
    bounds = {'log_retention_days': ('LOG_RETENTION_DAYS', 1, 30), 'lambda_memory_mb': ('LAMBDA_MEMORY_MB', 128, 512),
              'lambda_timeout_seconds': ('LAMBDA_TIMEOUT_SECONDS', 1, 30), 'lambda_concurrency': ('LAMBDA_RESERVED_CONCURRENCY', -1, 5),
              'probe_ocpus': ('OCI_PROBE_OCPUS', 1, 2), 'probe_memory_gbs': ('OCI_PROBE_MEMORY_GBS', 1, 16)}
    for key, (source, low, high) in bounds.items():
        number = int(c[source])
        if not low <= number <= high or (key == 'lambda_concurrency' and number == 0):
            raise n.Stop('Infrastructure sizing outside the bounded lab range: ' + source)
        result[key] = number
    if result['probe_shape'] != 'VM.Standard.E4.Flex':
        raise n.Stop('This bootstrap is validated for the configured x86 E4 Flex shape only.')
    path = Path(c['SSH_PUBLIC_KEY_PATH']).expanduser()
    if not path.is_absolute():
        path = ROOT / path
    public = path.read_text().strip()
    if not re.fullmatch(r'(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256) [A-Za-z0-9+/=]+(?: [^\n]+)?', public):
        raise n.Stop('Expected a single SSH public key, never a private key.')
    result['ssh_public_key'] = public
    return result


def review(data, destroy):
    changes = []
    for item in data.get('resource_changes', []):
        if item.get('mode') != 'managed':
            continue
        actions = item['change']['actions']
        if item['type'] not in ALLOWED:
            raise n.Stop('Infra resource allowlist rejected ' + item['type'])
        if ('delete' in actions and not destroy) or (destroy and actions not in (['delete'], ['no-op'])):
            raise n.Stop('Unexpected infra replacement/deletion or destroy-time creation.')
        changes.append({'address': item['address'], 'actions': actions})
    return changes


def fingerprint(destroy):
    files = sorted(STACK.glob('*.tf')) + sorted(STACK.glob('*.tftpl'))
    files += sorted((ROOT / 'app').rglob('*.py')) + sorted((ROOT / 'app').rglob('*.txt'))
    files += [Path(__file__), Path(n.__file__), ROOT / 'scripts/lib/validate_access.py', ROOT / '.env',
              STACK / '.terraform.lock.hcl', STATE / 'inputs.json']
    if not destroy:
        files.extend([ROOT / 'state/net/terraform.tfstate', ROOT / 'state/mon/terraform.tfstate', ROOT / 'scripts/lib/monitoring.py'])
    return hashlib.sha256(''.join(str(p) + n.digest(p) for p in files).encode()).hexdigest()


def package():
    path = ROOT / 'generated/echo.zip'
    path.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        item = zipfile.ZipInfo('handler.py', date_time=(2026, 1, 1, 0, 0, 0))
        item.external_attr = 0o644 << 16
        archive.writestr(item, (ROOT / 'app/lambda_echo/handler.py').read_bytes())


def destroy_manifest():
    state = json.loads((STATE / 'terraform.tfstate').read_text())
    values = json.loads((STATE / 'inputs.json').read_text())
    resources = {r['type'] + '.' + r['name']: [i['attributes'] for i in r.get('instances', [])]
                 for r in state.get('resources', []) if r.get('mode') == 'managed'}
    instance = next(iter(resources.get('oci_core_instance.probe', [])), {})
    netpath = n.STATE / 'terraform.tfstate'
    return {'started_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'net_state_sha256': n.digest(netpath) if netpath.exists() else None, 'net_outputs': values['network'],
            'mon_state_sha256': n.digest(ROOT / 'state/mon/terraform.tfstate') if (ROOT / 'state/mon/terraform.tfstate').exists() else None,
            'infra_outputs': state.get('outputs', {}).get('infra', {}).get('value', {}),
            'resource_ids': {k: [a['id'] for a in items] for k, items in resources.items()},
            'boot_volume_id': instance.get('boot_volume_id'),
            'availability_domain': instance.get('availability_domain', values['availability_domain'])}


def instance_inventory(oci, env, uri):
    for attempt in range(3):
        response = n.run(oci + ['raw-request', '--http-method', 'GET', '--target-uri', uri], env, json_result=True)
        status = str(response.get('status', '')).split(' ')[0]
        if status in ('429', '502', '503', '504') and attempt < 2:
            time.sleep(2 ** (attempt + 1))
            continue
        if status != '200' or not isinstance(response.get('data'), list):
            raise n.Stop('OCI instance inventory unavailable or malformed; refusing to infer no resources.')
        if response.get('headers', {}).get('opc-next-page'):
            raise n.Stop('OCI instance inventory is paginated; complete inventory required.')
        return response['data']


def health(env, aws, oci):
    path = STATE / 'terraform.tfstate'
    if not path.exists() or not owned():
        raise n.Stop('No deployed infrastructure to check.')
    outputs = json.loads(path.read_text())['outputs']['infra']['value']
    values = json.loads((STATE / 'inputs.json').read_text())
    function = n.run(aws + ['lambda', 'get-function-configuration', '--function-name', outputs['function_name'],
                            '--query', '{State:State,LastUpdateStatus:LastUpdateStatus,Runtime:Runtime,Role:Role}'], env, json_result=True)
    endpoint = n.run(aws + ['ec2', 'describe-vpc-endpoints', '--vpc-endpoint-ids', outputs['endpoint_id']], env, json_result=True)['VpcEndpoints'][0]
    enis = n.run(aws + ['ec2', 'describe-network-interfaces', '--network-interface-ids'] + outputs['endpoint_eni_ids'], env, json_result=True)['NetworkInterfaces']
    flow = n.run(aws + ['ec2', 'describe-flow-logs', '--flow-log-ids', outputs['flow_log_id']], env, json_result=True)['FlowLogs'][0]
    instance = n.run(oci + ['compute', 'instance', 'get', '--instance-id', outputs['instance_id']], env, json_result=True)['data']
    checks = {
        'lambda_active': function.get('State') == 'Active' and function.get('LastUpdateStatus') == 'Successful',
        'lambda_configuration': function.get('Runtime') == 'python3.13' and function.get('Role') == values['lambda_role_arn'],
        'endpoint_available': endpoint.get('State') == 'available' and endpoint.get('VpcId') == values['network']['aws_vpc_id'],
        'endpoint_enis_available': bool(enis) and all(x.get('Status') == 'in-use' and x.get('SubnetId') == values['network']['aws_endpoint_subnet_id'] for x in enis),
        'flow_log_active': flow.get('FlowLogStatus') == 'ACTIVE' and flow.get('DeliverLogsStatus') != 'FAILED',
        'probe_running': instance.get('lifecycle-state') == 'RUNNING' and instance.get('availability-domain') == values['availability_domain'],
    }
    if outputs.get('oci_flow_log_id'):
        log = n.run(oci + ['logging', 'log', 'get', '--log-group-id', outputs['oci_flow_log_group_id'],
                          '--log-id', outputs['oci_flow_log_id']], env, json_result=True)['data']
        capture = n.run(oci + ['network', 'capture-filter', 'get', '--capture-filter-id', outputs['oci_capture_filter_id']],
                        env, json_result=True)['data']
        source = log.get('configuration', {}).get('source', {})
        checks['oci_flow_log_active'] = log.get('lifecycle-state') == 'ACTIVE' and log.get('is-enabled') is True
        checks['oci_flow_log_scope'] = (source.get('resource') == values['network']['oci_vcn_id'] and source.get('category') == 'vcn'
                                        and source.get('parameters', {}).get('capture_filter') == outputs['oci_capture_filter_id'])
        checks['oci_capture_filter_available'] = capture.get('lifecycle-state') == 'AVAILABLE'
    report = {'checked_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'checks': checks,
              'endpoint_private_ips': [x['PrivateIpAddress'] for x in enis], 'resource_ids': owned(),
              'bootstrap_verified': False, 'ssh_host_identity_verified': False, 'application_tested': False,
              'flow_log_delivery_status': flow.get('DeliverLogsStatus')}
    folder = ROOT / 'artifacts'
    folder.mkdir(exist_ok=True)
    reportpath = folder / (datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-infra-health.json')
    reportpath.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(checks, indent=2)); print('Live health report:', reportpath)
    if not all(checks.values()):
        raise n.Stop('Infrastructure API health is incomplete; inspect the retained report.')
    return 0


def prepare(v, c, env, aws, oci, applying=False):
    result = inputs(v, c)
    netpath = ROOT / 'state/net/terraform.tfstate'
    if not netpath.exists():
        raise n.Stop('Network state is missing.')
    net = json.loads(netpath.read_text())['outputs']['network']['value']
    require_ready(net, v)
    import monitoring
    result['monitoring'] = monitoring.require_contract(net)
    live = n.read_aws_connection(aws, env, net['aws_interconnect_id'])
    if (live.get('state'), live.get('bandwidth'), live.get('billingTier')) != ('available', '500Mbps', 1):
        raise n.Stop('AWS connection is not live/500 Mbps/tier 1.')
    circuit = n.run(oci + ['network', 'virtual-circuit', 'get', '--virtual-circuit-id', net['oci_virtual_circuit_id']], env, json_result=True)['data']
    if (circuit.get('lifecycle-state'), circuit.get('bgp-session-state')) != ('PROVISIONED', 'UP'):
        raise n.Stop('OCI circuit is not provisioned with BGP UP.')
    for key in ('lambda_role_arn', 'test_role_arn'):
        n.run(aws + ['iam', 'get-role', '--role-name', result[key].split('/')[-1]], env, json_result=True)
    quota = n.run(aws + ['lambda', 'get-account-settings'], env, json_result=True)
    if result['lambda_concurrency'] == -1:
        if quota['AccountLimit']['ConcurrentExecutions'] > 5:
            raise n.Stop('No-reservation demo mode requires the account concurrency limit to remain at most 5; configure a function reservation for larger accounts.')
    elif quota['AccountLimit']['UnreservedConcurrentExecutions'] < 100 + result['lambda_concurrency'] and not owned():
        if applying:
            raise n.Stop('AWS Lambda quota cannot reserve the configured concurrency while leaving 100 unreserved. Choose no reservation (-1) or obtain a quota increase before apply.')
        print('QUOTA BLOCKER: This plan can be reviewed, but apply cannot reserve the configured concurrency at the current AWS account limit.')
    image = n.run(oci + ['compute', 'image', 'get', '--image-id', result['image_ocid']], env, json_result=True)['data']
    if image.get('lifecycle-state') != 'AVAILABLE' or image.get('operating-system') != 'Oracle Linux' or image.get('operating-system-version') != '10':
        raise n.Stop('Bootstrap requires the selected available Oracle Linux 10 image.')
    n.run(oci + ['compute', 'image-shape-compatibility-entry', 'get', '--image-id', result['image_ocid'], '--shape-name', result['probe_shape']], env, json_result=True)
    # List calls are read-only. Existing objects are never adopted automatically.
    inventory = n.run(aws + ['lambda', 'list-functions', '--query', 'Functions[].{id:FunctionArn,name:FunctionName}'], env, json_result=True)
    # Terraform's Lambda ID is its function name, not its ARN.
    if any(x['name'] == result['function_name'] and owned().get(x['name']) != 'aws_lambda_function' for x in inventory):
        raise n.Stop('Same-name Lambda exists outside infra state.')
    groups = n.run(aws + ['logs', 'describe-log-groups', '--log-group-name-prefix', '/aws/', '--query', 'logGroups[].logGroupName'], env, json_result=True)
    for group in ('/aws/lambda/' + result['function_name'],):
        if group in groups and group not in owned():
            raise n.Stop('An intended log group already exists outside infra state.')
    # Scope to the same AD as the planned instance. A regional list can fail
    # because of another AD; OCI display names are not cross-AD unique IDs.
    uri = 'https://iaas.us-ashburn-1.oraclecloud.com/20160918/instances?' + n.urlencode({
        'compartmentId': v['oci_compartment_ocid'], 'availabilityDomain': result['availability_domain'],
        'displayName': v['lab_id'] + '-probe'})
    instances = instance_inventory(oci, env, uri)
    if any(x['id'] not in owned() and x['lifecycleState'] != 'TERMINATED' for x in instances):
        raise n.Stop('OCI instance inventory is incomplete or a same-name instance exists outside infra state.')
    result['network'] = net
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--plan-only', action='store_true')
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--check', action='store_true', help='Read-only live infrastructure health; does not test application traffic.')
    parser.add_argument('--destroy', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    n.STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (n.STATE / 'operation.lock').open('a') as netlock, (STATE / 'operation.lock').open('a') as lock:
        for handle in (netlock, lock):
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise n.Stop('Another net/infra operation is running.') from None
        v, env, aws, oci = n.load_configuration()
        target = identity(v, env, aws, oci)
        if args.check:
            if args.destroy:
                raise n.Stop('Use --check without --destroy.')
            return health(env, aws, oci)
        inputpath = STATE / 'inputs.json'
        if not args.destroy:
            values = prepare(v, config(), env, aws, oci, applying=args.apply)
            encoded = json.dumps(values, indent=2) + '\n'
            if args.apply and (not inputpath.exists() or inputpath.read_text() != encoded):
                raise n.Stop('Inputs or network outputs changed; generate a new infra plan.')
            inputpath.write_text(encoded)
        elif not inputpath.exists():
            if not owned():
                print('No infra resources or retained inputs; nothing to delete.')
                return 0
            raise n.Stop('Retained infra inputs missing; preserve state and recover the inputs.')
        package()
        terraform = ['terraform', '-chdir=' + str(STACK)]
        if args.apply:
            meta = json.loads(PENDING.read_text()) if PENDING.exists() else {}
            plan = Path(meta.get('plan', '/missing'))
            if (not meta or meta.get('destroy') != args.destroy or meta.get('target') != target or
                    time.time() - meta['created_epoch'] > 3600 or meta['configuration_sha256'] != fingerprint(args.destroy) or
                    not plan.is_file() or n.digest(plan) != meta['plan_sha256']):
                raise n.Stop('Saved infra plan missing, stale, changed, or for a different operation; plan again.')
            review(n.run(terraform + ['show', '-json', str(plan)], env, json_result=True), args.destroy)
            (STATE / 'identity.json').write_text(json.dumps(target, indent=2) + '\n')
            (plan.parent / 'before-apply-resources.json').write_text(json.dumps(owned(), indent=2) + '\n')
            if args.destroy:
                manifestpath = plan.parent / 'before-destroy-manifest.json'
                manifestpath.write_text(json.dumps(destroy_manifest(), indent=2) + '\n')
                print('Saved teardown manifest:', manifestpath, flush=True)
            log_path = plan.parent / datetime.datetime.now(datetime.timezone.utc).strftime('apply-%Y%m%dT%H%M%S%fZ.log')
            n.stream_apply(terraform + ['apply', '-input=false', '-no-color', str(plan)], env, log_path)
            meta.update(applied_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(), resources=owned())
            (plan.parent / 'applied.json').write_text(json.dumps(meta, indent=2) + '\n')
            if not args.destroy:
                result = n.run(terraform + ['output', '-json', 'infra'], env, json_result=True)
                (plan.parent / 'infra-output.json').write_text(json.dumps(result, indent=2) + '\n')
            PENDING.unlink()
            print('Infra Terraform destroy complete. Verify live absence using the saved teardown manifest; billing is a separate check.' if args.destroy else
                  'Infra Terraform apply complete. Verify bootstrap, SSH host identity, and live resource health; application connectivity is not yet tested.')
            return 0
        folder = Path(tempfile.mkdtemp(prefix=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ-infra-'), dir=ROOT / 'artifacts'))
        print(n.run(terraform + ['init', '-input=false', '-lockfile=readonly', '-no-color'], env, timeout=300), end='')
        print(n.run(terraform + ['validate', '-no-color'], env), end='')
        plan = folder / 'infra.tfplan'
        command = terraform + ['plan', '-input=false', '-no-color', '-lock-timeout=30s', '-var-file=' + str(inputpath), '-out=' + str(plan)]
        if args.destroy:
            command.append('-destroy')
        output = n.run(command, env, timeout=1200)
        (folder / 'plan.txt').write_text(output)
        print(output, end='')
        data = n.run(terraform + ['show', '-json', str(plan)], env, json_result=True)
        changes = review(data, args.destroy)
        (folder / 'plan.json').write_text(json.dumps(n.redact_document(data), indent=2) + '\n')
        meta = {'plan': str(plan), 'target': target, 'destroy': args.destroy, 'created_epoch': time.time(),
                'configuration_sha256': fingerprint(args.destroy), 'plan_sha256': n.digest(plan), 'changes': changes}
        (folder / 'plan-summary.json').write_text(json.dumps(meta, indent=2) + '\n')
        PENDING.write_text(json.dumps(meta, indent=2) + '\n')
        print('Saved infrastructure plan:', plan)
        print('Billable resources: one PrivateLink AZ, OCI E4 compute/50GB boot disk, logs and request usage. See infra runbook for pricing scope.')
        return 0


def entry():
    try:
        return main()
    except (n.Stop, OSError, ValueError, KeyError) as exc:
        print('STOP:', str(exc) if isinstance(exc, n.Stop) else 'Invalid or unavailable local configuration/state; no credentials were logged.', file=sys.stderr)
        return 6


if __name__ == '__main__':
    sys.exit(entry())
