"""Show VM login, check bootstrap, or invoke the private Lambda API over SSH."""
import argparse
import datetime
import ipaddress
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys

import infra


def ssh_command(config, outputs, interactive=False):
    host = str(ipaddress.IPv4Address(outputs['management_ip']))
    key = Path(config['SSH_PRIVATE_KEY_PATH']).expanduser()
    if not key.is_absolute():
        key = infra.ROOT / key
    if not key.is_file() or key.stat().st_mode & 0o077:
        raise infra.n.Stop('SSH private key is missing or readable by others; use owner-only permissions.')
    command = ['ssh', '-F', '/dev/null', '-o', 'IdentitiesOnly=yes', '-o', 'ForwardAgent=no',
               '-o', 'ConnectTimeout=10', '-o', 'UserKnownHostsFile=' + str(infra.STATE / 'known_hosts'),
               '-o', 'StrictHostKeyChecking=' + ('ask' if interactive else 'yes'), '-i', str(key)]
    if not interactive:
        command += ['-T', '-o', 'BatchMode=yes']
    return command + ['opc@' + host]


def trusted_host_required(host):
    path = infra.STATE / 'known_hosts'
    if not path.is_file():
        raise infra.n.Stop('First verify the VM host key and log in using --show-login. See docs/RUNBOOK.md.')
    result = subprocess.run(['ssh-keygen', '-F', host, '-f', str(path)], capture_output=True, text=True, timeout=10)
    if result.returncode:
        raise infra.n.Stop('No saved host key for this VM address; verify it using docs/RUNBOOK.md first.')


def invoke_remote(ssh, remote, credentials, env, timeout):
    result = subprocess.run(ssh + [shlex.join(remote)], env=env, input=json.dumps(credentials),
                            capture_output=True, text=True, timeout=timeout)
    if any(credentials[k] in result.stdout + result.stderr for k in ('AccessKeyId', 'SecretAccessKey', 'SessionToken')):
        raise infra.n.Stop('Credential-bearing output was withheld.')
    if result.returncode:
        # The probe emits only a category. Treat all remote text as untrusted:
        # never forward a traceback, SDK message or arbitrary JSON value.
        allowed = {'ValueError', 'KeyError', 'OSError', 'ClientError', 'EndpointConnectionError',
                   'ConnectTimeoutError', 'ReadTimeoutError', 'gaierror', 'SSLError', 'ParamValidationError'}
        category = 'SSH_TRANSPORT_ERROR' if result.returncode == 255 else 'UNCLASSIFIED_REMOTE_FAILURE'
        try:
            diagnostic = json.loads(result.stderr)
            if isinstance(diagnostic, dict) and diagnostic.get('status') == 'FAILED' and diagnostic.get('category') in allowed:
                category = diagnostic['category']
        except (ValueError, TypeError):
            pass
        raise infra.n.Stop('SSH/private invocation failed (' + category + '). No credentials or raw remote errors were logged. Check bootstrap, routing, endpoint policy and test-role access.')
    return json.loads(result.stdout)


def main():
    n = infra.n
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--show-login', action='store_true', help='Print the current SSH login command; no cloud calls.')
    mode.add_argument('--check-bootstrap', action='store_true', help='Check cloud-init and pinned SDK through trusted SSH.')
    parser.add_argument('--count', type=int)
    parser.add_argument('--payload-bytes', type=int, help='Override TEST_PAYLOAD_BYTES (1–65536 raw bytes per direction).')
    args = parser.parse_args()
    c = infra.config()
    outputs = json.loads((infra.STATE / 'terraform.tfstate').read_text())['outputs']['infra']['value']
    if args.show_login:
        print(shlex.join(ssh_command(c, outputs, interactive=True)))
        return 0
    trusted_host_required(outputs['management_ip'])
    ssh = ssh_command(c, outputs)
    v, env, aws, oci = n.load_configuration()
    infra.identity(v, env, aws, oci)
    timeout = min(max(int(c['TEST_TIMEOUT_SECONDS']), 30), 300)
    if args.check_bootstrap:
        command = 'sudo -n cloud-init status --wait && test -f /opt/interconnect/bootstrap-complete && /opt/interconnect/venv/bin/python -c ' + shlex.quote('import boto3; assert boto3.__version__ == "1.42.0"')
        result = subprocess.run(ssh + [command], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            raise n.Stop('SSH/bootstrap check failed. Log in interactively and inspect cloud-init status/logs; no AWS credentials were sent.')
        print('Bootstrap complete; pinned SDK import passed. Application traffic has not been tested.')
        return 0
    values = json.loads((infra.STATE / 'inputs.json').read_text())
    net = json.loads((n.STATE / 'terraform.tfstate').read_text())['outputs']['network']['value']
    infra.require_ready(net, v)
    count = args.count if args.count is not None else int(c['TEST_REQUEST_COUNT'])
    size = args.payload_bytes if args.payload_bytes is not None else int(c['TEST_PAYLOAD_BYTES'])
    if not 1 <= count <= 100 or not 1 <= size <= 65536:
        raise n.Stop('Test size outside the bounded demo range.')
    endpoint = n.run(aws + ['ec2', 'describe-vpc-endpoints', '--vpc-endpoint-ids', outputs['endpoint_id']], env, json_result=True)['VpcEndpoints'][0]
    if endpoint['State'] != 'available' or endpoint['VpcId'] != net['aws_vpc_id']:
        raise n.Stop('Expected private endpoint is not available in the lab VPC.')
    names = [x['DnsName'] for x in endpoint['DnsEntries'] if re.fullmatch(r'vpce-[a-z0-9]+-[a-z0-9]+\.lambda\.us-east-1\.vpce\.amazonaws\.com', x['DnsName'])]
    if len(names) != 1:
        raise n.Stop('Cannot identify the endpoint-specific regional Lambda hostname.')
    enis = n.run(aws + ['ec2', 'describe-network-interfaces', '--network-interface-ids'] + outputs['endpoint_eni_ids'], env, json_result=True)['NetworkInterfaces']
    if not enis or any(x['SubnetId'] != net['aws_endpoint_subnet_id'] for x in enis) or set(endpoint['NetworkInterfaceIds']) != set(outputs['endpoint_eni_ids']):
        raise n.Stop('Endpoint ENIs do not match the approved subnet/output contract.')
    addresses = [x['PrivateIpAddress'] for x in enis]
    remote = ['/opt/interconnect/venv/bin/python', '/opt/interconnect/probe.py', '--hostname', names[0],
              '--function-arn', outputs['function_arn'], '--count', str(count), '--payload-bytes', str(size)]
    for address in addresses:
        remote += ['--expected-ip', address]
    session = n.run(aws + ['sts', 'assume-role', '--role-arn', values['test_role_arn'], '--role-session-name',
                           'interconnect-private-probe', '--duration-seconds', '900'], env, json_result=True)
    credentials = session['Credentials']
    if not session['AssumedRoleUser']['Arn'].startswith('arn:aws:sts::' + v['aws_expected_account_id'] + ':assumed-role/' + values['test_role_arn'].split('/')[-1] + '/'):
        raise n.Stop('Unexpected assumed test-role identity.')
    test_started = datetime.datetime.now(datetime.timezone.utc).isoformat()
    report = invoke_remote(ssh, remote, credentials, env, timeout)
    test_finished = datetime.datetime.now(datetime.timezone.utc).isoformat()
    if report.get('status') != 'ECHO_VERIFIED' or len(report.get('results', [])) != count:
        raise n.Stop('Incomplete echo results.')
    report.update(checked_utc=test_finished, test_started_utc=test_started, test_finished_utc=test_finished,
                  endpoint_id=outputs['endpoint_id'], instance_id=outputs['instance_id'],
                  endpoint_hostname=names[0], flow_log_path_evidence='NOT_COLLECTED')
    report['flow_log_context'] = {
        'aws_account_id': v['aws_expected_account_id'], 'aws_region': v['aws_region'],
        'aws_log_group': outputs['flow_log_group'], 'aws_flow_log_id': outputs['flow_log_id'],
        'endpoint_eni_ids': outputs['endpoint_eni_ids'], 'endpoint_private_ips': addresses,
        'oci_region': v['oci_region'], 'oci_compartment_id': v['oci_compartment_ocid'],
        'oci_log_group_id': outputs.get('oci_flow_log_group_id'), 'oci_log_id': outputs.get('oci_flow_log_id'),
        'oci_probe_vnic_id': outputs.get('oci_probe_vnic_id'), 'oci_private_ip': outputs['private_ip'],
    }
    path = infra.ROOT / 'artifacts' / (datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-private-echo.json')
    path.write_text(json.dumps(report, indent=2) + '\n'); path.chmod(0o600)
    print(f'Verified {count} private-endpoint echo responses. Report: {path}')
    if report.get('performance'):
        metrics = report['performance']['all_calls']
        print(f'Application round trip: median {metrics["median_ms"]:.2f} ms; p95 {metrics["p95_ms"]:.2f} ms; '
              f'echo payload goodput {metrics["echo_payload_goodput_mbps"]:.3f} Mbps (not circuit bandwidth).')
    print('Show matching flow records: ./scripts/31_show_flow_logs.sh --test ' + str(path) + ' --cloud both')
    return 0


def entry():
    try:
        return main()
    except (infra.n.Stop, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        print('STOP:', str(exc) if isinstance(exc, infra.n.Stop) else 'Configuration, SSH or response check failed; sensitive output was withheld.', file=sys.stderr)
        return 8


if __name__ == '__main__':
    sys.exit(entry())
