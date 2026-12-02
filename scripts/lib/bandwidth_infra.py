"""Saved-plan Terraform lifecycle for the independent bandwidth VM-pair stack."""
import argparse
import datetime as dt
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

import infra as smoke
import network as n
from verify_deleted_infra import raw_list

ROOT = n.ROOT
STACK = ROOT / 'terraform/bandwidth'
STATE = ROOT / 'state/bandwidth'
PENDING = STATE / 'pending-plan.json'
ALLOWED = {'aws_key_pair', 'aws_vpc_endpoint', 'aws_security_group', 'aws_vpc_security_group_ingress_rule',
           'aws_vpc_security_group_egress_rule', 'aws_instance', 'oci_core_instance', 'aws_cloudwatch_dashboard',
           'oci_core_network_security_group', 'oci_core_network_security_group_security_rule'}


def resources():
    path = STATE / 'terraform.tfstate'
    return json.loads(path.read_text()).get('resources', []) if path.exists() else []


def owned():
    return {i['attributes']['id']: r['type'] for r in resources() if r.get('mode') == 'managed'
            for i in r.get('instances', []) if i.get('attributes', {}).get('id')}


def outputs():
    return json.loads((STATE / 'terraform.tfstate').read_text())['outputs']['bandwidth']['value']


def review(plan, destroy=False):
    result = []
    for resource in plan.get('resource_changes', []):
        if resource.get('mode') != 'managed':
            continue
        actions = resource['change']['actions']
        if resource['type'] not in ALLOWED:
            raise n.Stop('Bandwidth resource allowlist rejected ' + resource['type'])
        if (destroy and actions not in (['delete'], ['no-op'])) or (not destroy and 'delete' in actions):
            raise n.Stop('Unexpected bandwidth action for ' + resource['address'] + ': ' + ', '.join(actions)
                         + '; replacement paths: ' + json.dumps(resource['change'].get('replace_paths', []))
                         + '. No apply allowed. Inspect the plan before deciding whether to destroy/recreate bandwidth.')
        result.append({'address': resource['address'], 'actions': actions})
    return result


def pair_addresses(net, count, first):
    subnets = [ipaddress.ip_network(net[k]) for k in ('aws_endpoint_subnet_cidr', 'oci_probe_subnet_cidr')]
    if not 1 <= count <= 4 or any(x.version != 4 or x.prefixlen != 24 for x in subnets) or not 5 <= first <= 254 - count + 1:
        raise n.Stop('Bandwidth requires 1–4 pairs, /24 subnets and unused host offsets between 5 and 254.')
    return [{'aws_ip': str(subnets[0].network_address + first + i),
             'oci_ip': str(subnets[1].network_address + first + i)} for i in range(count)]


def fingerprint(destroy):
    files = sorted(STACK.glob('*')) + sorted((ROOT / 'app/bandwidth').glob('*.py'))
    files += [Path(__file__), Path(n.__file__), ROOT / 'scripts/lib/infra.py',
                                     ROOT / 'scripts/lib/validate_access.py', ROOT / '.env', STATE / 'inputs.json',
                                     STACK / '.terraform.lock.hcl']
    if not destroy:
        files.extend([n.STATE / 'terraform.tfstate', ROOT / 'state/mon/terraform.tfstate', ROOT / 'scripts/lib/monitoring.py'])
    return hashlib.sha256(''.join(str(p) + n.digest(p) for p in files if p.is_file()).encode()).hexdigest()


def target_identity(v, env, aws, oci):
    target = smoke.identity(v, env, aws, oci)
    marker = STATE / 'identity.json'
    if marker.exists() and json.loads(marker.read_text()) != target:
        raise n.Stop('Bandwidth target identity differs from its retained marker.')
    if owned() and not marker.exists():
        raise n.Stop('Bandwidth state exists without its identity marker.')
    return target


def require_live_net(net, v, env, aws, oci):
    smoke.require_ready(net, v)
    connection = n.read_aws_connection(aws, env, net['aws_interconnect_id'])
    if (connection.get('state'), connection.get('bandwidth'), connection.get('billingTier')) != ('available', '500Mbps', 1):
        raise n.Stop('Expected available AWS 500 Mbps/tier 1 interconnect.')
    circuit = n.run(oci + ['network', 'virtual-circuit', 'get', '--virtual-circuit-id', net['oci_virtual_circuit_id']], env, json_result=True)['data']
    if (circuit.get('lifecycle-state'), circuit.get('bgp-session-state')) != ('PROVISIONED', 'UP'):
        raise n.Stop('Expected OCI PROVISIONED circuit with BGP UP.')


def prepare(v, c, env, aws, oci):
    net = json.loads((n.STATE / 'terraform.tfstate').read_text())['outputs']['network']['value']
    require_live_net(net, v, env, aws, oci)
    import monitoring
    mon = monitoring.require_contract(net)
    count = int(c.get('BANDWIDTH_PAIR_COUNT') or 1)
    pairs = pair_addresses(net, count, int(c.get('BANDWIDTH_FIRST_HOST') or 50))
    kind = c.get('BANDWIDTH_AWS_INSTANCE_TYPE') or 'c7i.large'
    if kind not in ('c5.large', 'c6i.large', 'c7i.large'):
        raise n.Stop('Use c5.large, c6i.large or c7i.large for this bounded x86 lab.')
    info = n.run(aws + ['ec2', 'describe-instance-types', '--instance-types', kind], env, json_result=True)['InstanceTypes'][0]
    cards = info['NetworkInfo']['NetworkCards']
    if cards[0].get('BaselineBandwidthInGbps', 0) < 0.5 or 'x86_64' not in info['ProcessorInfo']['SupportedArchitectures']:
        raise n.Stop('Receiver needs verified x86 support and at least 0.5 Gbps baseline bandwidth.')
    retained = json.loads((STATE / 'inputs.json').read_text()) if (STATE / 'inputs.json').exists() else {}
    ami = c.get('BANDWIDTH_AWS_AMI_ID') or retained.get('aws_ami_id')
    if not ami:
        ami = n.run(aws + ['ssm', 'get-parameter', '--name', '/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64'], env, json_result=True)['Parameter']['Value']
    image = n.run(aws + ['ec2', 'describe-images', '--image-ids', ami, '--owners', 'amazon'], env, json_result=True)['Images']
    if len(image) != 1 or image[0]['State'] != 'available' or image[0]['Architecture'] != 'x86_64' or not image[0]['Name'].startswith('al2023-ami-'):
        raise n.Stop('Use an available Amazon-owned x86 AL2023 AMI.')
    ocpus, memory = int(c.get('BANDWIDTH_OCI_OCPUS') or 1), int(c.get('BANDWIDTH_OCI_MEMORY_GBS') or 4)
    if not 1 <= ocpus <= 4 or not max(ocpus, 1) <= memory <= 16:
        raise n.Stop('OCI bandwidth sizing is bounded to 1–4 E4 OCPUs and up to 16 GB.')
    oi = n.run(oci + ['compute', 'image', 'get', '--image-id', c['OCI_IMAGE_OCID']], env, json_result=True)['data']
    if oi.get('lifecycle-state') != 'AVAILABLE' or (oi.get('operating-system'), oi.get('operating-system-version')) != ('Oracle Linux', '10'):
        raise n.Stop('Use an available Oracle Linux 10 x86 image.')
    n.run(oci + ['compute', 'image-shape-compatibility-entry', 'get', '--image-id', c['OCI_IMAGE_OCID'], '--shape-name', 'VM.Standard.E4.Flex'], env, json_result=True)
    public_path = Path(c['SSH_PUBLIC_KEY_PATH']).expanduser()
    if not public_path.is_absolute():
        public_path = ROOT / public_path
    public = public_path.read_text().strip()
    if not re.fullmatch(r'(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256) [A-Za-z0-9+/=]+(?: [^\n]+)?', public):
        raise n.Stop('Expected one SSH public key, never a private key.')
    own = owned()
    enis = n.run(aws + ['ec2', 'describe-network-interfaces', '--filters', 'Name=subnet-id,Values=' + net['aws_endpoint_subnet_id']], env, json_result=True)['NetworkInterfaces']
    used = {ip['PrivateIpAddress'] for nic in enis if nic.get('Attachment', {}).get('InstanceId') not in own for ip in nic.get('PrivateIpAddresses', [])}
    private = raw_list(oci, env, 'privateIps', {'subnetId': net['oci_probe_subnet_id']})
    owned_instances = {i for i, t in own.items() if t == 'oci_core_instance'}
    own_vnics = set()
    for instance in owned_instances:
        attachments = n.run(oci + ['compute', 'vnic-attachment', 'list', '--compartment-id', v['oci_compartment_ocid'], '--instance-id', instance,
                                   '--availability-domain', c['OCI_AVAILABILITY_DOMAIN'], '--all'], env, json_result=True).get('data') or []
        own_vnics.update(x['vnic-id'] for x in attachments if x['lifecycle-state'] == 'ATTACHED')
    if any(p['aws_ip'] in used or any(x['ipAddress'] == p['oci_ip'] and x.get('vnicId') not in own_vnics for x in private) for p in pairs):
        raise n.Stop('A requested paired private IP is already in use outside bandwidth state; choose another first host.')
    # Check naming collisions and prevent taking over another stack's package endpoint.
    endpoints = n.run(aws + ['ec2', 'describe-vpc-endpoints', '--filters', 'Name=vpc-id,Values=' + net['aws_vpc_id']], env, json_result=True)['VpcEndpoints']
    if any(x['VpcEndpointId'] not in own and x.get('VpcEndpointType') == 'Gateway' and x['ServiceName'].endswith('.s3') and net['aws_endpoint_route_table_id'] in x.get('RouteTableIds', []) for x in endpoints):
        raise n.Stop('A foreign S3 gateway endpoint already owns this route-table association; do not adopt it automatically.')
    keys = n.run(aws + ['ec2', 'describe-key-pairs', '--filters', 'Name=key-name,Values=' + v['lab_id'] + '-bandwidth'], env, json_result=True)['KeyPairs']
    if keys and v['lab_id'] + '-bandwidth' not in own:
        raise n.Stop('Same-name AWS key pair exists outside bandwidth state.')
    groups = n.run(aws + ['ec2', 'describe-security-groups', '--filters', 'Name=vpc-id,Values=' + net['aws_vpc_id']], env, json_result=True)['SecurityGroups']
    if any(x['GroupName'] == v['lab_id'] + '-bandwidth' and x['GroupId'] not in own for x in groups):
        raise n.Stop('Same-name receiver security group exists outside bandwidth state.')
    existing_vms = n.run(aws + ['ec2', 'describe-instances', '--filters', 'Name=tag:Name,Values=' + v['lab_id'] + '-bw-aws-*'], env, json_result=True)['Reservations']
    if any(x['InstanceId'] not in own and x['State']['Name'] != 'terminated' for reservation in existing_vms for x in reservation['Instances']):
        raise n.Stop('Same-name AWS bandwidth VM exists outside bandwidth state.')
    for i in range(count):
        uri = 'https://iaas.us-ashburn-1.oraclecloud.com/20160918/instances?' + n.urlencode({'compartmentId': v['oci_compartment_ocid'],
            'availabilityDomain': c['OCI_AVAILABILITY_DOMAIN'], 'displayName': v['lab_id'] + '-bw-oci-' + str(i + 1)})
        if any(x['id'] not in own and x['lifecycleState'] != 'TERMINATED' for x in smoke.instance_inventory(oci, env, uri)):
            raise n.Stop('Same-name OCI bandwidth VM exists outside owned state.')
    quota = n.run(aws + ['service-quotas', 'get-service-quota', '--service-code', 'ec2', '--quota-code', 'L-1216C47A'], env, json_result=True)['Quota']['Value']
    running = n.run(aws + ['ec2', 'describe-instances', '--filters', 'Name=instance-state-name,Values=pending,running'], env, json_result=True)['Reservations']
    other_cpus = sum(x.get('CpuOptions', {}).get('CoreCount', 0) * x.get('CpuOptions', {}).get('ThreadsPerCore', 1)
                     for reservation in running for x in reservation['Instances'] if x['InstanceId'] not in own)
    if other_cpus + count * info['VCpuInfo']['DefaultVCpus'] > quota:
        raise n.Stop('Requested pairs exceed the standard EC2 on-demand vCPU quota; reduce count or request quota manually.')
    result = {k: v[k] for k in ('lab_id', 'aws_region', 'aws_expected_account_id', 'oci_region', 'oci_tenancy_ocid', 'oci_profile', 'oci_auth', 'oci_compartment_ocid')}
    result.update(network=net, monitoring=mon, ssh_public_key=public, availability_domain=c['OCI_AVAILABILITY_DOMAIN'], oci_image_id=c['OCI_IMAGE_OCID'],
                  oci_ocpus=ocpus, oci_memory_gbs=memory, aws_ami_id=ami, aws_instance_type=kind, pairs=pairs)
    print('Receiver network specification:', json.dumps(info['NetworkInfo']), flush=True)
    print('Paired addresses:', json.dumps(pairs), flush=True)
    return result


def check_health(env, aws, oci):
    out = outputs()
    checks = {}
    for p in out['pairs']:
        vm = n.run(aws + ['ec2', 'describe-instances', '--instance-ids', p['aws_instance_id']], env, json_result=True)['Reservations'][0]['Instances'][0]
        ovm = n.run(oci + ['compute', 'instance', 'get', '--instance-id', p['oci_instance_id']], env, json_result=True)['data']
        nic = n.run(oci + ['network', 'vnic', 'get', '--vnic-id', p['oci_vnic_id']], env, json_result=True)['data']
        checks['pair_' + str(p['pair'])] = (vm['State']['Name'] == 'running' and vm['PrivateIpAddress'] == p['aws_private_ip']
            and not vm.get('PublicIpAddress') and ovm['lifecycle-state'] == 'RUNNING'
            and nic['private-ip'] == p['oci_private_ip'])
        if p.get('oci_rtt_nsg_id'):
            checks['pair_' + str(p['pair']) + '_rtt_nsg_attached'] = p['oci_rtt_nsg_id'] in (nic.get('nsg-ids') or [])
    print(json.dumps(checks, indent=2)); print('API resource health only; verify SSH host keys/bootstrap before tests.')
    if not all(checks.values()):
        raise n.Stop('Bandwidth API health incomplete.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--plan-only', action='store_true')
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--check', action='store_true')
    parser.add_argument('--destroy', action='store_true')
    args = parser.parse_args()
    if args.destroy and args.check:
        raise n.Stop('Use --check without --destroy.')
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True)
    n.STATE.mkdir(parents=True, exist_ok=True)
    (ROOT / 'artifacts').mkdir(exist_ok=True)
    with (n.STATE / 'operation.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise n.Stop('Another net/smoke/bandwidth operation is running.') from None
        v, env, aws, oci = n.load_configuration()
        target = target_identity(v, env, aws, oci)
        if args.check:
            check_health(env, aws, oci)
            return 0
        inputpath = STATE / 'inputs.json'
        if not args.destroy:
            values = prepare(v, smoke.config(), env, aws, oci)
            encoded = json.dumps(values, indent=2) + '\n'
            if args.apply and (not inputpath.exists() or inputpath.read_text() != encoded):
                raise n.Stop('Bandwidth inputs changed; make and review a fresh plan.')
            inputpath.write_text(encoded)
        elif not inputpath.exists():
            if not owned():
                print('No bandwidth resources or retained inputs.')
                return 0
            raise n.Stop('Retained bandwidth inputs missing; preserve state and recover them.')
        tf = ['terraform', '-chdir=' + str(STACK)]
        if args.apply:
            meta = json.loads(PENDING.read_text()) if PENDING.exists() else {}
            plan = Path(meta.get('plan', '/missing'))
            if (not meta or meta['destroy'] != args.destroy or meta['target'] != target or not 0 <= time.time() - meta['created_epoch'] <= 3600
                    or meta['configuration_sha256'] != fingerprint(args.destroy) or not plan.is_file() or n.digest(plan) != meta['plan_sha256']):
                raise n.Stop('Saved bandwidth plan missing/stale/changed; plan again.')
            review(n.run(tf + ['show', '-json', str(plan)], env, json_result=True), args.destroy)
            (STATE / 'identity.json').write_text(json.dumps(target, indent=2) + '\n')
            prior = json.loads((STATE / 'terraform.tfstate').read_text()) if (STATE / 'terraform.tfstate').exists() else {}
            manifest = {'resource_ids': owned(), 'outputs': prior.get('outputs', {}).get('bandwidth', {}).get('value', {}),
                        'net_state_sha256': n.digest(n.STATE / 'terraform.tfstate'),
                        'mon_state_sha256': n.digest(ROOT / 'state/mon/terraform.tfstate') if (ROOT / 'state/mon/terraform.tfstate').exists() else None,
                        'smoke_state_sha256': n.digest(smoke.STATE / 'terraform.tfstate') if (smoke.STATE / 'terraform.tfstate').exists() else None,
                        'inputs': json.loads(inputpath.read_text())}
            (plan.parent / 'before-apply-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
            log = plan.parent / dt.datetime.now(dt.timezone.utc).strftime('apply-%Y%m%dT%H%M%S%fZ.log')
            n.stream_apply(tf + ['apply', '-input=false', '-no-color', str(plan)], env, log)
            meta.update(applied_utc=dt.datetime.now(dt.timezone.utc).isoformat(), resources=owned())
            (plan.parent / 'applied.json').write_text(json.dumps(meta, indent=2) + '\n')
            if not args.destroy:
                (plan.parent / 'bandwidth-output.json').write_text(json.dumps(outputs(), indent=2) + '\n')
            PENDING.unlink()
            print('Bandwidth Terraform operation complete. ' + ('Verify live absence before removing net.' if args.destroy else 'Verify both SSH identities/bootstrap before running iperf3.'))
            if args.destroy:
                print('Absence check: python3 scripts/lib/verify_deleted_bandwidth.py ' + str(plan.parent / 'before-apply-manifest.json'))
            return 0
        folder = Path(tempfile.mkdtemp(prefix=dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ-bandwidth-'), dir=ROOT / 'artifacts'))
        print(n.run(tf + ['init', '-input=false', '-lockfile=readonly', '-no-color'], env, timeout=300), end='')
        print(n.run(tf + ['validate', '-no-color'], env), end='')
        plan = folder / 'bandwidth.tfplan'
        command = tf + ['plan', '-input=false', '-no-color', '-lock-timeout=30s', '-var-file=' + str(inputpath), '-out=' + str(plan)]
        if args.destroy:
            command.append('-destroy')
        text = n.run(command, env, timeout=1200)
        print(text, end=''); (folder / 'plan.txt').write_text(text)
        data = n.run(tf + ['show', '-json', str(plan)], env, json_result=True)
        changes = review(data, args.destroy)
        meta = {'plan': str(plan), 'destroy': args.destroy, 'target': target, 'created_epoch': time.time(), 'configuration_sha256': fingerprint(args.destroy),
                'plan_sha256': n.digest(plan), 'changes': changes}
        (folder / 'plan.json').write_text(json.dumps(n.redact_document(data), indent=2) + '\n')
        (folder / 'plan-summary.json').write_text(json.dumps(meta, indent=2) + '\n')
        PENDING.write_text(json.dumps(meta, indent=2) + '\n')
        print('Saved bandwidth plan:', plan)
        print('Billable: EC2/EBS with detailed monitoring, OCI E4/boot disks/public management IPs, dashboard and traffic. Shared circuit remains separate.')
    return 0


def entry():
    try:
        return main()
    except (n.Stop, OSError, ValueError, KeyError, IndexError) as exc:
        print('STOP:', str(exc) if isinstance(exc, n.Stop) else 'Bandwidth configuration/state/API response unavailable; sensitive details withheld.', file=sys.stderr)
        return 6


if __name__ == '__main__':
    sys.exit(entry())
