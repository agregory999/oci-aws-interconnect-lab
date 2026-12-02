"""Plan/apply staged OCI–AWS networking, acceptance, and circuit routing."""
import argparse
import base64
import datetime
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode

import validate_access as access

ROOT = Path(__file__).resolve().parents[2]
NET = ROOT / 'terraform/net'
STATE = ROOT / 'state/net'
PENDING = STATE / 'pending-plan.json'
RESOURCE_TYPES = {
    'aws_vpc', 'aws_subnet', 'aws_route_table', 'aws_route_table_association',
    'aws_vpn_gateway', 'aws_vpn_gateway_attachment', 'aws_route', 'aws_dx_gateway',
    'aws_dx_gateway_association', 'oci_core_vcn', 'oci_core_internet_gateway',
    'oci_core_drg', 'oci_core_drg_route_distribution',
    'oci_core_drg_route_distribution_statement', 'oci_core_drg_route_table',
    'oci_core_drg_attachment', 'oci_core_route_table', 'oci_core_security_list',
    'oci_core_subnet',
}
PROPOSAL_TYPE = 'oci_core_virtual_circuit'
ACCEPTANCE_TYPE = 'awscc_interconnect_connection'
ROUTING_TYPE = 'oci_core_drg_attachment_management'
PHASE_RANK = {'foundation': 0, 'oci-proposal': 1, 'aws-acceptance': 2, 'interconnect': 3}
SECRET_KEYS = {'providerservicekeyname', 'activationkey', 'referencecomment', 'privatekey',
               'secretaccesskey', 'sessiontoken', 'password', 'privatekeypassword'}
OCI_CIRCUIT_HOURLY_USD = 0.2125  # B88325, Oracle US public list, November 1, 2026.


class Stop(Exception):
    pass


def secret_key(key):
    return str(key).replace('_', '').replace('-', '').lower() in SECRET_KEYS


def redact_document(value):
    if isinstance(value, dict):
        return {k: '<redacted>' if secret_key(k) and v is not None else redact_document(v)
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact_document(v) for v in value]
    return value


def redact_text(text):
    # Tokens can be returned by provider refresh even though this phase never takes
    # one as an input. Protect human reports/CLI output as well as JSON reports.
    values = []
    def collect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if secret_key(key) and isinstance(item, str) and item:
                    values.append(item)
                else:
                    collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
    try:
        collect(json.loads((STATE / 'terraform.tfstate').read_text()))
    except (OSError, ValueError):
        pass
    try:
        value = (STATE / 'activation-key.txt').read_text().strip()
        if value:
            values.append(value)
    except OSError:
        pass
    for value in sorted(values, key=len, reverse=True):
        text = text.replace(value, '<redacted>')
    return re.sub(r'(?m)^(\s*(?:[+~\-]\s*)?(?:provider_service_key_name|activation_key|reference_comment)\s*=).*$',
                  r'\1 "<redacted>"', text)


def select_phase(requested=None, remove_proposal=False, destroy=False, remove_interconnect=False):
    current = 'foundation'
    path = STATE / 'phase.json'
    if path.exists():
        current = json.loads(path.read_text())['phase']
    types = set(state_resources().values())
    detected = ('interconnect' if ROUTING_TYPE in types else 'aws-acceptance' if ACCEPTANCE_TYPE in types
                else 'oci-proposal' if PROPOSAL_TYPE in types else 'foundation')
    if current not in PHASE_RANK:
        raise Stop('Invalid saved network phase.')
    current = max((current, detected), key=PHASE_RANK.get)
    phase = requested or current
    if phase not in PHASE_RANK:
        raise Stop('Unknown network phase.')
    if remove_proposal and remove_interconnect:
        raise Stop('Select one circuit-removal mode.')
    if (remove_proposal or remove_interconnect) and (phase != 'foundation' or destroy):
        raise Stop('To remove only the proposal, select --phase foundation --remove-oci-proposal without --destroy.')
    if remove_proposal and PHASE_RANK[current] >= 2:
        raise Stop('AWS acceptance exists or was attempted; use --remove-interconnect for reviewed two-sided removal.')
    if PHASE_RANK[phase] < PHASE_RANK[current] and not (remove_proposal or remove_interconnect):
        raise Stop('A proposal is present or was attempted. Refusing implicit phase downgrade; use --remove-oci-proposal for a reviewed circuit-only removal.')
    return phase


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def configuration_hash():
    files = sorted(NET.glob('*.tf')) + [NET / '.terraform.lock.hcl', ROOT / '.env']
    files += [Path(__file__), ROOT / 'scripts/lib/validate_access.py']
    if (STATE / 'activation-key.txt').exists():
        files.append(STATE / 'activation-key.txt')
    return hashlib.sha256(''.join(str(p.relative_to(ROOT)) + digest(p) for p in files).encode()).hexdigest()


def run(command, env, timeout=120, json_result=False):
    try:
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        raise Stop('Command unavailable or timed out; existing state is preserved.') from None
    if result.returncode:
        # Never include raw cloud errors or credential-bearing command arguments.
        if command[0] != 'terraform':
            text = result.stderr.lower()
            kind = 'access denied' if any(s in text for s in ('accessdenied', 'notauthorized', 'not authorized')) else 'request failed'
            raise Stop(f'{command[0]} {kind}; check the selected profile and permissions.')
        # Terraform inputs contain identifiers only; profile secrets stay outside Terraform variables.
        print(redact_text(result.stdout), end='')
        print(redact_text(result.stderr), end='', file=sys.stderr)
        raise Stop('Terraform failed. Preserve state and inspect the reported error before retrying.')
    if json_result:
        try:
            return json.loads(result.stdout)
        except ValueError:
            raise Stop('Unexpected JSON response; refusing to infer an empty inventory.') from None
    return redact_text(result.stdout)


def stream_apply(command, env, log_path, timeout=2400):
    """Tee redacted apply output without losing Terraform's exit status."""
    print('Live Terraform log:', log_path, flush=True)
    process = None
    try:
        # Exclusive creation keeps earlier attempt logs intact; only the owner can read it.
        with open(log_path, 'x', encoding='utf-8',
                  opener=lambda path, flags: os.open(path, flags, 0o600)) as log:
            process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + timeout

            def emit(raw):
                safe = redact_text(raw.decode('utf-8', errors='replace'))
                log.write(safe)
                log.flush()
                print(safe, end='', flush=True)

            pending = b''
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise subprocess.TimeoutExpired(command, timeout)
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        if pending:
                            emit(pending)
                        break
                    pending += chunk
                    # Redact complete lines so tokens split across pipe reads stay hidden.
                    while b'\n' in pending:
                        line, pending = pending.split(b'\n', 1)
                        emit(line + b'\n')
                code = process.wait(timeout=max(0.001, deadline - time.monotonic()))
            if code:
                raise Stop(f'Terraform failed (exit {code}). Preserve state and inspect {log_path} before retrying.')
    except (OSError, subprocess.TimeoutExpired):
        raise Stop(f'Apply logging unavailable or Terraform timed out. Preserve state; inspect {log_path}.') from None
    finally:
        if process is not None:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()


def load_configuration():
    allowed = {l.partition('=')[0] for l in (ROOT / '.env.example').read_text().splitlines()
               if l and not l.startswith('#')}
    config = {k: os.environ[k] for k in allowed if os.environ.get(k)}
    try:
        config.update({k: v for k, v in access.dotenv(ROOT / '.env', allowed).items() if v})
    except (OSError, ValueError):
        raise Stop('Missing or invalid .env; run 00_validate_access.sh.') from None
    required = ('LAB_ID', 'AWS_PROFILE', 'AWS_EXPECTED_ACCOUNT_ID', 'AWS_REGION', 'OCI_REGION',
                'OCI_CLI_PROFILE', 'OCI_COMPARTMENT_OCID', 'AWS_VPC_CIDR', 'AWS_ENDPOINT_SUBNET_CIDR',
                'OCI_VCN_CIDR', 'OCI_PROBE_SUBNET_CIDR', 'ADMIN_SOURCE_CIDR')
    if any(not config.get(k) for k in required):
        raise Stop('Foundation configuration is incomplete; run 00_validate_access.sh.')
    if any(config.get(k) for k in ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'AWS_PROVISION_ROLE_ARN')):
        raise Stop('This network wrapper requires AWS_PROFILE without explicit keys or AWS_PROVISION_ROLE_ARN.')
    if config['AWS_REGION'] != 'us-east-1' or config['OCI_REGION'] != 'us-ashburn-1':
        raise Stop('Only the us-east-1 / us-ashburn-1 pairing is supported.')
    if not re.fullmatch(r'\d{12}', config['AWS_EXPECTED_ACCOUNT_ID']):
        raise Stop('Invalid expected AWS account ID.')
    try:
        path, tenancy, auth = access.oci_profile(config)
    except ValueError as exc:
        raise Stop(str(exc)) from None
    if path.resolve() != Path('~/.oci/config').expanduser().resolve():
        raise Stop('The pinned OCI Terraform provider reads named profiles from ~/.oci/config. Use that config location for this wrapper; no credential files were changed.')
    if config.get('OCI_EXPECTED_TENANCY_OCID', tenancy) != tenancy:
        raise Stop('OCI profile tenancy differs from the optional expected tenancy.')
    try:
        aws_net = ipaddress.ip_network(config['AWS_VPC_CIDR'])
        oci_net = ipaddress.ip_network(config['OCI_VCN_CIDR'])
        aws_subnet = ipaddress.ip_network(config['AWS_ENDPOINT_SUBNET_CIDR'])
        oci_subnet = ipaddress.ip_network(config['OCI_PROBE_SUBNET_CIDR'])
        admin = ipaddress.ip_network(config['ADMIN_SOURCE_CIDR'])
        if (any(n.version != 4 or not n.is_private for n in (aws_net, oci_net, aws_subnet, oci_subnet))
                or aws_net.overlaps(oci_net) or not aws_subnet.subnet_of(aws_net)
                or not oci_subnet.subnet_of(oci_net) or admin.version != 4 or admin.prefixlen != 32):
            raise ValueError()
    except (ValueError, TypeError):
        raise Stop('Use nonoverlapping private IPv4 networks, contained subnets, and an IPv4 /32 SSH source.') from None
    variables = {
        'lab_id': config['LAB_ID'], 'aws_region': config['AWS_REGION'],
        'aws_expected_account_id': config['AWS_EXPECTED_ACCOUNT_ID'], 'oci_region': config['OCI_REGION'],
        'oci_tenancy_ocid': tenancy, 'oci_compartment_ocid': config['OCI_COMPARTMENT_OCID'],
        'oci_profile': config['OCI_CLI_PROFILE'], 'oci_auth': 'APIKey' if auth == 'api_key' else 'SecurityToken',
        'aws_vpc_cidr': str(aws_net), 'aws_endpoint_subnet_cidr': str(aws_subnet),
        'oci_vcn_cidr': str(oci_net), 'oci_probe_subnet_cidr': str(oci_subnet), 'admin_source_cidr': str(admin),
    }
    # A named profile must be the source of identity in both CLI and provider calls.
    env = {k: v for k, v in os.environ.items() if not k.startswith(('TF_', 'OCI_'))}
    for key in ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'AWS_SECURITY_TOKEN',
                'AWS_DEFAULT_PROFILE', 'AWS_WEB_IDENTITY_TOKEN_FILE', 'AWS_ROLE_ARN', 'AWS_ROLE_SESSION_NAME'):
        env.pop(key, None)
    env.update(AWS_PROFILE=config['AWS_PROFILE'], AWS_REGION=config['AWS_REGION'], AWS_DEFAULT_REGION=config['AWS_REGION'],
               AWS_PAGER='', AWS_CLI_AUTO_PROMPT='off', AWS_EC2_METADATA_DISABLED='true', TF_IN_AUTOMATION='1',
               OCI_CLI_PROFILE=config['OCI_CLI_PROFILE'], OCI_CLI_CONFIG_FILE=str(path), OCI_CLI_AUTH=auth)
    aws = ['aws', '--profile', config['AWS_PROFILE'], '--region', config['AWS_REGION'], '--output', 'json']
    oci = ['oci', '--profile', config['OCI_CLI_PROFILE'], '--config-file', str(path), '--auth', auth,
           '--region', config['OCI_REGION'], '--output', 'json']
    return variables, env, aws, oci


def state_resources():
    path = STATE / 'terraform.tfstate'
    if not path.exists():
        return {}
    try:
        state = json.loads(path.read_text())
        return {instance['attributes']['id']: resource['type'] for resource in state.get('resources', [])
                if resource.get('mode') == 'managed' for instance in resource.get('instances', [])
                if instance.get('attributes', {}).get('id')}
    except (OSError, ValueError, KeyError):
        raise Stop('Cannot read existing network state; refusing to proceed.') from None


def assert_no_overlap(network, inventories, owned):
    for item in inventories:
        if item['id'] not in owned and any(network.overlaps(ipaddress.ip_network(cidr)) for cidr in item['cidrs']):
            raise Stop('Requested CIDR overlaps a network outside this Terraform state; refusing adoption.')


def require_test_stacks_absent():
    for stack in ('infra', 'bandwidth', 'mon'):
        path = ROOT / 'state' / stack / 'terraform.tfstate'
        if path.exists() and any(r.get('mode') == 'managed' and r.get('instances') for r in json.loads(path.read_text()).get('resources', [])):
            raise Stop('Test stack ' + stack + ' still owns resources; delete smoke, bandwidth and monitoring before networking.')


def preflight(variables, env, aws, oci, destroy=False):
    identity = run(aws + ['sts', 'get-caller-identity'], env, json_result=True)
    if identity.get('Account') != variables['aws_expected_account_id'] or str(identity.get('Arn', '')).endswith(':root'):
        raise Stop('AWS target mismatch or root identity selected.')
    # Walk parents to establish that the configured compartment belongs to this profile's tenancy.
    compartment = variables['oci_compartment_ocid']
    for _ in range(20):
        if compartment == variables['oci_tenancy_ocid']:
            break
        data = run(oci + ['iam', 'compartment', 'get', '--compartment-id', compartment], env, json_result=True)['data']
        if data.get('lifecycle-state') != 'ACTIVE':
            raise Stop('OCI compartment is not active.')
        compartment = data['compartment-id']
    else:
        raise Stop('Could not establish OCI compartment membership in the selected tenancy.')
    target = {k: variables[k] for k in ('lab_id', 'aws_expected_account_id', 'aws_region',
                                       'oci_tenancy_ocid', 'oci_compartment_ocid', 'oci_region')}
    target['aws_principal_arn'] = identity['Arn']
    marker = STATE / 'identity.json'
    if marker.exists() and json.loads(marker.read_text()) != target:
        raise Stop('Target identity differs from the existing network identity marker.')
    owned = state_resources()
    if owned and not marker.exists():
        raise Stop('Network state exists without its identity marker; establish ownership before continuing.')
    if destroy:
        require_test_stacks_absent()
        return target
    vpcs = run(aws + ['ec2', 'describe-vpcs'], env, json_result=True)['Vpcs']
    assert_no_overlap(ipaddress.ip_network(variables['aws_vpc_cidr']), [
        {'id': item['VpcId'], 'cidrs': [c['CidrBlock'] for c in item.get('CidrBlockAssociationSet', [])
                                     if c.get('CidrBlockState', {}).get('State') == 'associated'] or [item['CidrBlock']]}
        for item in vpcs], owned)
    # raw-request wraps even an empty list as JSON, unlike some OCI CLI list renderings.
    base = 'https://iaas.us-ashburn-1.oraclecloud.com/20160918/'
    raw = run(oci + ['raw-request', '--http-method', 'GET', '--target-uri',
                    base + 'vcns?' + urlencode({'compartmentId': variables['oci_compartment_ocid']})], env, json_result=True)
    if raw.get('headers', {}).get('opc-next-page'):
        raise Stop('OCI VCN inventory is paginated; complete inventory support is required before provisioning.')
    vcns = raw['data']
    if not isinstance(vcns, list):
        raise Stop('Unexpected OCI VCN inventory.')
    assert_no_overlap(ipaddress.ip_network(variables['oci_vcn_cidr']), [
        {'id': item['id'], 'cidrs': item.get('cidrBlocks') or [item['cidrBlock']]}
        for item in vcns if item.get('lifecycleState') != 'TERMINATED'], owned)
    gateways = run(aws + ['directconnect', 'describe-direct-connect-gateways'], env, json_result=True)['directConnectGateways']
    if any(g.get('directConnectGatewayName') == variables['lab_id'] + '-dxgw'
           and g['directConnectGatewayId'] not in owned and g.get('directConnectGatewayState') != 'deleted' for g in gateways):
        raise Stop('A same-name DXGW exists outside this state; refusing adoption.')
    drgs = run(oci + ['raw-request', '--http-method', 'GET', '--target-uri',
                     base + 'drgs?' + urlencode({'compartmentId': variables['oci_compartment_ocid']})], env, json_result=True)
    if drgs.get('headers', {}).get('opc-next-page'):
        raise Stop('OCI DRG inventory is paginated; cannot safely rule out a naming collision.')
    if any(g.get('displayName') == variables['lab_id'] + '-drg' and g['id'] not in owned
           and g.get('lifecycleState') != 'TERMINATED' for g in drgs['data']):
        raise Stop('A same-name DRG exists outside this state; refusing adoption.')
    return target


def proposal_preflight(variables, env, aws, oci):
    environments = run(aws + ['interconnect', 'list-environments', '--provider', '{"cloudServiceProvider":"oci"}'], env, json_result=True)['environments']
    matching = [e for e in environments if e.get('provider', {}).get('cloudServiceProvider') == 'oci'
                and e.get('location') == variables['oci_region'] and e.get('type') == 'Multicloud']
    if len(matching) != 1 or matching[0].get('state') != 'available' or '500Mbps' not in matching[0].get('bandwidths', {}).get('available', []):
        raise Stop('The AWS/OCI local 500 Mbps environment is not uniquely available; no proposal will be created.')
    uri = 'https://iaas.us-ashburn-1.oraclecloud.com/20160918/virtualCircuits?' + urlencode({'compartmentId': variables['oci_compartment_ocid']})
    response = run(oci + ['raw-request', '--http-method', 'GET', '--target-uri', uri], env, json_result=True)
    if response.get('headers', {}).get('opc-next-page') or not isinstance(response.get('data'), list):
        raise Stop('Cannot establish complete OCI circuit inventory; refusing to create a duplicate proposal.')
    owned = state_resources()
    if any(c.get('displayName') == variables['lab_id'] + '-aws-interconnect' and c['id'] not in owned
           and c.get('lifecycleState') != 'TERMINATED' for c in response['data']):
        raise Stop('A same-name OCI circuit exists outside this Terraform state; refusing adoption.')


def resource_attributes(kind):
    try:
        state = json.loads((STATE / 'terraform.tfstate').read_text())
        matches = [i['attributes'] for r in state.get('resources', []) if r.get('mode') == 'managed'
                   and r['type'] == kind for i in r.get('instances', [])]
    except (OSError, ValueError, KeyError):
        raise Stop('Cannot read network resource metadata.') from None
    if len(matches) != 1:
        raise Stop('Expected exactly one state-owned ' + kind + '.')
    return matches[0]


def load_activation_key(expected_account, shared_id):
    path = STATE / 'activation-key.txt'
    try:
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise Stop('Activation-key file must be a regular owner-only file.')
        token = path.read_text().strip()
        payload = json.loads(base64.b64decode(token, validate=True))
        if (not token or len(token) > 2048 or payload.get('destinationAccountId') != expected_account
                or payload.get('connectionSizeMbps') != 500 or not shared_id
                or payload.get('sharedConnectionUuid') != shared_id):
            raise Stop('Activation key does not match this lab account, circuit, or bandwidth.')
    except (OSError, ValueError, TypeError):
        raise Stop('Missing or invalid private activation-key file; contents withheld.') from None
    return path, token


def describe_proposal(aws, env, token):
    # Some AWS CLI builds reject /dev/stdin as a paramfile. Use an owner-only
    # temporary request file and always delete it, including on API failure.
    with tempfile.TemporaryDirectory(prefix='.proposal-check-', dir=STATE) as folder:
        path = Path(folder) / 'request.json'
        path.write_text(json.dumps({'activationKey': token}))
        path.chmod(0o600)
        return run(aws + ['interconnect', 'describe-connection-proposal', '--cli-input-json', 'file://' + str(path)],
                   env, json_result=True)


def read_aws_connection(aws, env, identifier):
    return run(aws + ['interconnect', 'get-connection', '--identifier', identifier, '--query',
                     'connection.{id:id,arn:arn,state:state,bandwidth:bandwidth,billingTier:billingTier,sharedId:sharedId,provider:provider,attachPoint:attachPoint,environmentId:environmentId,location:location,ownerAccount:ownerAccount}'],
               env, json_result=True)


def acceptance_preflight(variables, env, aws, oci, phase):
    circuit = resource_attributes(PROPOSAL_TYPE)
    path, token = load_activation_key(variables['aws_expected_account_id'], circuit.get('shared_connection_uuid'))
    types = set(state_resources().values())
    if ACCEPTANCE_TYPE not in types:
        data = describe_proposal(aws, env, token)
        if (data.get('bandwidth') != '500Mbps' or data.get('location') != variables['oci_region']
                or data.get('provider', {}).get('cloudServiceProvider') != 'oci'):
            raise Stop('AWS describes an unexpected proposal provider, region, or bandwidth.')
        existing = run(aws + ['interconnect', 'list-connections', '--environment-id', data['environmentId'],
                             '--query', 'connections[].{id:id,state:state,bandwidth:bandwidth}'], env, json_result=True)
        if any(c.get('state') != 'deleted' and c.get('bandwidth') == '500Mbps' for c in existing):
            raise Stop('Another AWS 500 Mbps connection exists in this environment; verify ownership/free-tier eligibility before acceptance.')
    else:
        connection = resource_attributes(ACCEPTANCE_TYPE)
        data = read_aws_connection(aws, env, connection['connection_id'])
        pending = data.get('state') in ('pending', 'requested') and data.get('billingTier') in (None, 1)
        available = data.get('state') == 'available' and data.get('billingTier') == 1
        if (data.get('sharedId') != circuit.get('shared_connection_uuid') or data.get('bandwidth') != '500Mbps'
                or not (available or (phase == 'aws-acceptance' and pending))):
            raise Stop('Existing AWS connection has unexpected pairing, bandwidth, or billing tier.')
    if phase == 'interconnect':
        uri = 'https://iaas.us-ashburn-1.oraclecloud.com/20160918/drgAttachments?' + urlencode({
            'compartmentId': variables['oci_compartment_ocid'], 'drgId': circuit['gateway_id'],
            'attachmentType': 'VIRTUAL_CIRCUIT', 'networkId': circuit['id']})
        attachments = run(oci + ['raw-request', '--http-method', 'GET', '--target-uri', uri], env, json_result=True)['data']
        matches = [a for a in attachments if a.get('lifecycleState') == 'ATTACHED'
                   and a.get('networkDetails', {}).get('id') == circuit['id']]
        if len(matches) != 1:
            raise Stop('Circuit attachment is not ready; finish AWS acceptance and wait before the interconnect routing phase.')
    return str(path)


def review_plan(data, destroy, phase='foundation', remove_proposal=False, remove_interconnect=False):
    changes = []
    for change in data.get('resource_changes', []):
        if change.get('mode') != 'managed':
            continue
        allowed = RESOURCE_TYPES | ({PROPOSAL_TYPE} if phase != 'foundation' or destroy or remove_proposal or remove_interconnect else set())
        if phase in ('aws-acceptance', 'interconnect') or destroy or remove_interconnect:
            allowed |= {ACCEPTANCE_TYPE}
        if phase == 'interconnect' or destroy or remove_interconnect:
            allowed |= {ROUTING_TYPE}
        if change['type'] not in allowed:
            raise Stop('Plan includes a resource outside the foundation allowlist.')
        actions = change['change']['actions']
        if phase == 'oci-proposal' and not destroy and change['type'] != PROPOSAL_TYPE and actions != ['no-op']:
            raise Stop('OCI proposal phase must leave all foundation resources unchanged.')
        if phase in ('aws-acceptance', 'interconnect') and not destroy:
            mutable = {ACCEPTANCE_TYPE} if phase == 'aws-acceptance' else {ROUTING_TYPE}
            if change['type'] not in mutable and actions != ['no-op']:
                raise Stop('Acceptance/routing phase must preserve its existing dependencies unchanged.')
        removing_circuit = remove_proposal and change['type'] == PROPOSAL_TYPE and actions == ['delete']
        if remove_proposal and actions != ['no-op'] and not removing_circuit:
            raise Stop('Circuit-only removal cannot alter foundation resources.')
        removing_pair = remove_interconnect and change['type'] in {PROPOSAL_TYPE, ACCEPTANCE_TYPE, ROUTING_TYPE} and actions == ['delete']
        if remove_interconnect and actions != ['no-op'] and not removing_pair:
            raise Stop('Interconnect-only removal cannot alter foundation resources.')
        if not destroy and 'delete' in actions and not removing_circuit and not removing_pair:
            raise Stop('Creation plan contains deletion/replacement; review explicitly before proceeding.')
        if destroy and any(a in actions for a in ('create', 'update')):
            raise Stop('Destroy plan contains creation/update.')
        changes.append({'address': change['address'], 'actions': actions})
    return changes


def validate_saved_plan(meta, target, now=None):
    now = time.time() if now is None else now
    if now - meta['created_epoch'] > 3600 or now < meta['created_epoch']:
        raise Stop('Saved plan is older than one hour; create and review a new plan.')
    if meta['target'] != target or meta['configuration_sha256'] != configuration_hash():
        raise Stop('Identity or configuration changed after planning; create and review a new plan.')
    plan = Path(meta['plan'])
    if not plan.is_file() or digest(plan) != meta['plan_sha256']:
        raise Stop('Saved plan is missing or changed; refusing to apply.')
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--plan-only', action='store_true', help='Create a saved plan (default).')
    mode.add_argument('--apply', action='store_true', help='Apply exactly the most recent reviewed plan, at most one hour old.')
    parser.add_argument('--destroy', action='store_true', help='Plan/apply removal of all network resources.')
    parser.add_argument('--phase', choices=list(PHASE_RANK), default=None,
                        help='Default: remember the highest applied/attempted phase.')
    parser.add_argument('--remove-oci-proposal', action='store_true', help='With --phase foundation, explicitly plan/apply circuit-only removal.')
    parser.add_argument('--remove-interconnect', action='store_true', help='With --phase foundation, remove the paired interconnect while preserving foundation resources.')
    args = parser.parse_args()
    os.umask(0o077)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / 'operation.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop('Another network operation is running.') from None
        phase = select_phase(args.phase, args.remove_oci_proposal, args.destroy, args.remove_interconnect)
        if args.remove_oci_proposal or args.remove_interconnect:
            require_test_stacks_absent()
        variables, env, aws, oci = load_configuration()
        variables['net_phase'] = phase
        target = preflight(variables, env, aws, oci, args.destroy)
        if phase != 'foundation' and not args.destroy:
            proposal_preflight(variables, env, aws, oci)
        if phase in ('aws-acceptance', 'interconnect') and not args.destroy:
            variables['activation_key_file'] = acceptance_preflight(variables, env, aws, oci, phase)
        terraform = ['terraform', '-chdir=' + str(NET)]
        if args.apply:
            if not PENDING.is_file():
                raise Stop('No saved plan. Run --plan-only and review its output first.')
            meta = json.loads(PENDING.read_text())
            if (meta['destroy'] != args.destroy or meta['phase'] != phase
                    or meta.get('remove_oci_proposal', False) != args.remove_oci_proposal
                    or meta.get('remove_interconnect', False) != args.remove_interconnect):
                raise Stop('Saved plan is for a different operation.')
            plan = validate_saved_plan(meta, target)
            data = run(terraform + ['show', '-json', str(plan)], env, json_result=True)
            review_plan(data, args.destroy, phase, args.remove_oci_proposal, args.remove_interconnect)
            # Preserve target ownership even if apply creates only some resources before failing.
            (STATE / 'identity.json').write_text(json.dumps(target, indent=2) + '\n')
            if not args.remove_oci_proposal and not args.remove_interconnect:
                (STATE / 'phase.json').write_text(json.dumps({'phase': phase}) + '\n')
            print('Applying reviewed network plan:', plan, flush=True)
            log_path = plan.parent / datetime.datetime.now(datetime.timezone.utc).strftime('apply-%Y%m%dT%H%M%S%fZ.log')
            stream_apply(terraform + ['apply', '-input=false', '-no-color', str(plan)], env, log_path)
            (STATE / 'identity.json').write_text(json.dumps(target, indent=2) + '\n')
            meta['applied_utc'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            meta['resource_ids'] = state_resources()
            (STATE / 'phase.json').write_text(json.dumps({'phase': 'foundation' if args.destroy else phase}) + '\n')
            if not args.destroy:
                outputs = run(terraform + ['output', '-json', 'network'], env, json_result=True)
                (plan.parent / 'network-output.json').write_text(json.dumps(outputs, indent=2) + '\n')
            (plan.parent / 'applied.json').write_text(json.dumps(meta, indent=2) + '\n')
            PENDING.unlink()
            print('Network operation complete. Verify live connection health before reporting readiness; no application traffic was tested.')
            return 0
        artifacts = ROOT / 'artifacts'
        artifacts.mkdir(mode=0o700, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ-net-'), dir=artifacts))
        varfile = run_dir / 'inputs.tfvars.json'
        varfile.write_text(json.dumps(variables, indent=2) + '\n')
        print(run(terraform + ['init', '-input=false', '-lockfile=readonly', '-no-color'], env, timeout=300), end='')
        print(run(terraform + ['validate', '-no-color'], env), end='')
        plan = run_dir / (phase + '.tfplan')
        command = terraform + ['plan', '-input=false', '-no-color', '-lock-timeout=30s', '-out=' + str(plan), '-var-file=' + str(varfile)]
        if args.destroy:
            command.append('-destroy')
        output = run(command, env, timeout=1200)
        (run_dir / 'plan.txt').write_text(output)
        print(output, end='')
        data = run(terraform + ['show', '-json', str(plan)], env, json_result=True)
        changes = review_plan(data, args.destroy, phase, args.remove_oci_proposal, args.remove_interconnect)
        (run_dir / 'plan.json').write_text(json.dumps(redact_document(data), indent=2) + '\n')
        meta = {'phase': phase, 'destroy': args.destroy, 'remove_oci_proposal': args.remove_oci_proposal,
                'remove_interconnect': args.remove_interconnect,
                'created_epoch': time.time(), 'target': target,
                'plan': str(plan), 'plan_sha256': digest(plan), 'configuration_sha256': configuration_hash(),
                'changes': changes, 'interconnect_ready': False,
                'estimated_idle_hourly_usd': OCI_CIRCUIT_HOURLY_USD if phase != 'foundation' and not args.destroy else 0,
                'cost_scope': 'OCI public US 1 Gbps rate for 500 Mbps. AWS local Tier 1 500 Mbps offer subject to eligibility; actual billing/credits unverified. Workloads and endpoints excluded.' if phase != 'foundation' else 'Empty network foundation only; excludes workloads, traffic, endpoints, IP allocations, and managed circuits.',
                'authorization': 'Plan/read checks do not prove future mutation permissions.'}
        (run_dir / 'plan-summary.json').write_text(json.dumps(meta, indent=2) + '\n')
        PENDING.write_text(json.dumps(meta, indent=2) + '\n')
        print('Saved plan summary:', run_dir / 'plan-summary.json')
        print('Estimated network charge once metered: $' + str(meta['estimated_idle_hourly_usd']) + '/hour; see cost_scope in the summary.')
        print('Read/plan success does not prove mutation permissions or a final bill. Application connectivity remains untested.')
        return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Stop as exc:
        print('STOP:', str(exc), file=sys.stderr)
        sys.exit(6)
