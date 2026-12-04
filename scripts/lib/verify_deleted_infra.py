"""Read cloud inventories to verify a saved infra teardown manifest."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import sys

import infra


def raw_list(oci, env, resource, query, logging=False):
    n = infra.n
    base = 'https://logging.us-ashburn-1.oci.oraclecloud.com/20200531/' if logging else 'https://iaas.us-ashburn-1.oraclecloud.com/20160918/'
    params = dict(query)
    items, seen_pages = [], set()
    for _ in range(100):
        uri = base + resource + '?' + n.urlencode(params)
        response = n.run(oci + ['raw-request', '--http-method', 'GET', '--target-uri', uri], env, json_result=True)
        if str(response.get('status', '')).split(' ')[0] != '200' or not isinstance(response.get('data'), list):
            raise n.Stop('Complete live OCI inventory unavailable; cannot confirm absence.')
        items.extend(response['data'])
        page = response.get('headers', {}).get('opc-next-page')
        if not page:
            return items
        if page in seen_pages:
            raise n.Stop('OCI inventory pagination repeated; cannot confirm absence.')
        seen_pages.add(page)
        params['page'] = page
    raise n.Stop('OCI inventory exceeded the pagination bound; cannot confirm absence.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    args = parser.parse_args()
    n = infra.n
    baseline = json.loads(args.manifest.read_text())
    v, env, aws, oci = n.load_configuration()
    infra.identity(v, env, aws, oci)
    net, old = baseline['net_outputs'], baseline['infra_outputs']
    if net['lab_id'] != v['lab_id'] or net['aws_account_id'] != v['aws_expected_account_id'] or net['oci_compartment_ocid'] != v['oci_compartment_ocid'] or net['oci_tenancy_ocid'] != v['oci_tenancy_ocid']:
        raise n.Stop('Manifest does not match the configured cloud targets.')
    checks = {}
    functions = n.run(aws + ['lambda', 'list-functions', '--query', 'Functions[].FunctionName'], env, json_result=True)
    checks['lambda_absent'] = old['function_name'] not in functions
    endpoints = n.run(aws + ['ec2', 'describe-vpc-endpoints', '--filters', 'Name=vpc-id,Values=' + net['aws_vpc_id']], env, json_result=True)['VpcEndpoints']
    checks['endpoint_absent'] = not any(x['VpcEndpointId'] == old['endpoint_id'] and x['State'] != 'deleted' for x in endpoints)
    enis = n.run(aws + ['ec2', 'describe-network-interfaces', '--filters', 'Name=vpc-id,Values=' + net['aws_vpc_id']], env, json_result=True)['NetworkInterfaces']
    checks['endpoint_enis_absent'] = not any(x['NetworkInterfaceId'] in old['endpoint_eni_ids'] for x in enis)
    groups = n.run(aws + ['ec2', 'describe-security-groups', '--filters', 'Name=vpc-id,Values=' + net['aws_vpc_id']], env, json_result=True)['SecurityGroups']
    old_sg = baseline['resource_ids']['aws_security_group.endpoint']
    checks['endpoint_security_group_absent'] = not any(x['GroupId'] in old_sg for x in groups)
    logs = n.run(aws + ['logs', 'describe-log-groups', '--log-group-name-prefix', '/aws/', '--query', 'logGroups[].logGroupName'], env, json_result=True)
    checks['lambda_log_group_absent'] = old['lambda_log_group'] not in logs
    if old.get('monitoring_owner') != 'mon':
        flow = n.run(aws + ['ec2', 'describe-flow-logs', '--filter', 'Name=resource-id,Values=' + net['aws_endpoint_subnet_id']], env, json_result=True)['FlowLogs']
        checks['flow_log_absent'] = not any(x['FlowLogId'] == old['flow_log_id'] and x['FlowLogStatus'] != 'DELETED' for x in flow)
        checks['flow_group_absent'] = old['flow_log_group'] not in logs
    query = {'compartmentId': v['oci_compartment_ocid'], 'availabilityDomain': baseline['availability_domain']}
    instances = raw_list(oci, env, 'instances', query)
    checks['probe_terminated'] = not any(x['id'] == old['instance_id'] and x['lifecycleState'] != 'TERMINATED' for x in instances)
    volumes = raw_list(oci, env, 'bootVolumes', query)
    checks['boot_volume_absent_or_terminated'] = not any(x['id'] == baseline['boot_volume_id'] and x['lifecycleState'] != 'TERMINATED' for x in volumes)
    publics = raw_list(oci, env, 'publicIps', dict(query, scope='AVAILABILITY_DOMAIN'))
    checks['management_public_ip_released'] = not any(x.get('ipAddress') == old['management_ip'] for x in publics)
    nsgs = raw_list(oci, env, 'networkSecurityGroups', {'compartmentId': v['oci_compartment_ocid'], 'vcnId': net['oci_vcn_id']})
    old_nsg = baseline['resource_ids']['oci_core_network_security_group.probe']
    checks['probe_nsg_absent'] = not any(x['id'] in old_nsg and x['lifecycleState'] != 'TERMINATED' for x in nsgs)
    if old.get('oci_flow_log_group_id') and old.get('monitoring_owner') != 'mon':
        loggroups = raw_list(oci, env, 'logGroups', {'compartmentId': v['oci_compartment_ocid']}, logging=True)
        checks['oci_flow_log_group_absent'] = not any(x['id'] == old['oci_flow_log_group_id'] for x in loggroups)
        # Deleting the group requires its contained service log to be deleted.
        checks['oci_flow_log_absent'] = checks['oci_flow_log_group_absent']
        filters = raw_list(oci, env, 'captureFilters', {'compartmentId': v['oci_compartment_ocid']})
        checks['oci_capture_filter_absent'] = not any(x['id'] == old['oci_capture_filter_id'] and x['lifecycleState'] != 'TERMINATED' for x in filters)
    if baseline.get('mon_state_sha256'):
        checks['monitoring_state_unchanged'] = n.digest(infra.ROOT / 'state/mon/terraform.tfstate') == baseline['mon_state_sha256']
    checks['infra_state_empty'] = not infra.owned()
    netpath = n.STATE / 'terraform.tfstate'
    checks['net_state_unchanged'] = netpath.exists() and hashlib.sha256(netpath.read_bytes()).hexdigest() == baseline['net_state_sha256']
    report = {'checked_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'checks': checks,
              'manifest': str(args.manifest.resolve()), 'billing_verified': False}
    reportpath = args.manifest.parent / 'live-deletion-checks.json'
    reportpath.write_text(json.dumps(report, indent=2) + '\n'); reportpath.chmod(0o600)
    print(json.dumps(checks, indent=2)); print('Deletion evidence:', reportpath)
    return 0 if all(checks.values()) else 1


def entry():
    try:
        return main()
    except (infra.n.Stop, OSError, KeyError, ValueError) as exc:
        print('STOP:', str(exc) if isinstance(exc, infra.n.Stop) else 'Invalid manifest or configuration.', file=sys.stderr)
        return 6


if __name__ == '__main__':
    sys.exit(entry())
