"""Read-only absence verification after bandwidth teardown, before changing shared net."""
import argparse
import datetime as dt
import json
from pathlib import Path
import sys

import bandwidth_infra as b
import network as n
from verify_deleted_infra import raw_list


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    args = parser.parse_args()
    baseline = json.loads(args.manifest.read_text())
    values = baseline['inputs']
    v, env, aws, oci = n.load_configuration()
    b.target_identity(v, env, aws, oci)
    for key in ('lab_id', 'aws_expected_account_id', 'aws_region', 'oci_compartment_ocid', 'oci_tenancy_ocid', 'oci_region'):
        if values[key] != v[key]:
            raise n.Stop('Manifest target does not match configured cloud identities.')
    out = baseline.get('outputs', {})
    if not out.get('pairs') or len(out['pairs']) != len(values['pairs']):
        raise n.Stop('Partial deployment manifest lacks full outputs. Inspect retained owned IDs; do not infer absence.')
    old = baseline['resource_ids']
    checks = {}
    instances = [x for r in n.run(aws + ['ec2', 'describe-instances'], env, json_result=True)['Reservations'] for x in r['Instances']]
    checks['aws_instances_terminated'] = not any(x['InstanceId'] in old and x['State']['Name'] != 'terminated' for x in instances)
    enis = n.run(aws + ['ec2', 'describe-network-interfaces'], env, json_result=True)['NetworkInterfaces']
    checks['aws_enis_absent'] = not any(x['NetworkInterfaceId'] == p['aws_eni_id'] for x in enis for p in out['pairs'])
    volumes = n.run(aws + ['ec2', 'describe-volumes'], env, json_result=True)['Volumes']
    volume_ids = {i for p in out['pairs'] for i in p['aws_volume_ids']}
    checks['aws_boot_volumes_absent'] = not any(x['VolumeId'] in volume_ids for x in volumes)
    endpoints = n.run(aws + ['ec2', 'describe-vpc-endpoints'], env, json_result=True)['VpcEndpoints']
    checks['package_endpoint_absent'] = not any(x['VpcEndpointId'] in old and x['State'] != 'deleted' for x in endpoints)
    groups = n.run(aws + ['ec2', 'describe-security-groups'], env, json_result=True)['SecurityGroups']
    checks['aws_security_group_absent'] = not any(x['GroupId'] in old for x in groups)
    keys = n.run(aws + ['ec2', 'describe-key-pairs'], env, json_result=True)['KeyPairs']
    checks['aws_public_key_registration_absent'] = not any(x['KeyName'] in old for x in keys)
    if not baseline.get('inputs', {}).get('monitoring'):
        dashboards = n.run(aws + ['cloudwatch', 'list-dashboards', '--dashboard-name-prefix', out['dashboard_name']], env, json_result=True)['DashboardEntries']
        checks['dashboard_absent'] = not any(x['DashboardName'] == out['dashboard_name'] for x in dashboards)
    if baseline.get('mon_state_sha256'):
        checks['monitoring_state_unchanged'] = n.digest(b.ROOT / 'state/mon/terraform.tfstate') == baseline['mon_state_sha256']
    query = {'compartmentId': v['oci_compartment_ocid'], 'availabilityDomain': values['availability_domain']}
    oci_instances = raw_list(oci, env, 'instances', query)
    checks['oci_instances_terminated'] = not any(x['id'] in old and x['lifecycleState'] != 'TERMINATED' for x in oci_instances)
    oci_volumes = raw_list(oci, env, 'bootVolumes', query)
    checks['oci_boot_volumes_terminated'] = not any(x['id'] == p['oci_boot_volume_id'] and x['lifecycleState'] != 'TERMINATED' for x in oci_volumes for p in out['pairs'])
    publics = raw_list(oci, env, 'publicIps', dict(query, scope='AVAILABILITY_DOMAIN'))
    checks['oci_public_management_ips_released'] = not any(x.get('ipAddress') == p['oci_management_ip'] for x in publics for p in out['pairs'])
    privates = raw_list(oci, env, 'privateIps', {'subnetId': values['network']['oci_probe_subnet_id']})
    checks['oci_private_ips_released'] = not any(x['vnicId'] == p['oci_vnic_id'] for x in privates for p in out['pairs'])
    nsgs = raw_list(oci, env, 'networkSecurityGroups', {'compartmentId': v['oci_compartment_ocid']})
    checks['oci_rtt_nsgs_absent'] = not any(x['id'] in old and x['lifecycleState'] != 'TERMINATED' for x in nsgs)
    checks['bandwidth_state_empty'] = not b.owned()
    smoke_path = b.smoke.STATE / 'terraform.tfstate'
    checks['smoke_state_unchanged'] = (n.digest(smoke_path) if smoke_path.exists() else None) == baseline.get('smoke_state_sha256')
    checks['net_state_unchanged'] = n.digest(n.STATE / 'terraform.tfstate') == baseline['net_state_sha256']
    report = {'checked_utc': dt.datetime.now(dt.timezone.utc).isoformat(), 'checks': checks, 'billing_verified': False}
    path = args.manifest.parent / 'live-bandwidth-deletion-checks.json'
    path.write_text(json.dumps(report, indent=2) + '\n'); path.chmod(0o600)
    print(json.dumps(checks, indent=2)); print('Evidence:', path)
    return 0 if all(checks.values()) else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (n.Stop, OSError, ValueError, KeyError) as exc:
        print('STOP:', str(exc) if isinstance(exc, n.Stop) else 'Manifest, inventory or state unavailable; no absence conclusion.', file=sys.stderr)
        sys.exit(6)
