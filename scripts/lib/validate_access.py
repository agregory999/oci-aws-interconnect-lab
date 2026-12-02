"""Read-only starter preflight. Never establishes provisioning readiness."""
import argparse
import configparser
import csv
import datetime
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
OCI_CREDENTIAL_FIELDS = ('OCI_CLI_TENANCY', 'OCI_CLI_USER', 'OCI_CLI_FINGERPRINT',
                         'OCI_CLI_KEY_FILE', 'OCI_CLI_PASSPHRASE', 'OCI_CLI_KEY_CONTENT',
                         'OCI_CLI_SECURITY_TOKEN_FILE')


def oci_config_path(config):
    path = Path(config.get('OCI_CLI_CONFIG_FILE') or '~/.oci/config').expanduser()
    return path if path.is_absolute() else ROOT / path


def read_oci_config(path):
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with path.open() as source:
            parser.read_file(source)
    except (OSError, configparser.Error, UnicodeError):
        raise ValueError('OCI config file is missing, unreadable, or malformed.') from None
    return parser


def oci_profile(config):
    """Inspect profile metadata locally; credentials remain in the existing config."""
    path = oci_config_path(config)
    parser = read_oci_config(path)
    name = config['OCI_CLI_PROFILE']
    if name != 'DEFAULT' and not parser.has_section(name):
        raise ValueError('OCI profile not found; use --list-oci-profiles to see configured names.')
    profile = parser[name]
    auth = config.get('OCI_CLI_AUTH') or 'api_key'
    if auth not in ('api_key', 'security_token'):
        raise ValueError('This validator supports OCI api_key or security_token authentication.')
    required = ('tenancy', 'key_file', 'security_token_file') if auth == 'security_token' else (
        'tenancy', 'user', 'fingerprint', 'key_file')
    if any(not profile.get(key) for key in required):
        raise ValueError('OCI profile is incomplete for the selected authentication type.')
    for key in ('key_file', 'security_token_file') if auth == 'security_token' else ('key_file',):
        # OCI CLI interprets relative credential paths from the working directory.
        file = Path(profile[key]).expanduser()
        if not file.is_file():
            raise ValueError('OCI profile references a missing key or session-token file.')
    return path, profile['tenancy'], auth


def dotenv(path, allowed):
    values = {}
    for number, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        key, sep, value = line.partition('=')
        key = key.strip()
        if not sep or key not in allowed or key in values:
            raise ValueError(f'Invalid, unknown, or duplicate key at line {number}')
        # A deliberately small data-only dotenv grammar; no expansion or execution.
        if any(char in value for char in ('$', '`', '\\')):
            raise ValueError(f'Unsupported expansion or escape at line {number}')
        try:
            tokens = shlex.split(value, comments=True)
        except ValueError:
            raise ValueError(f'Invalid quoting at line {number}') from None
        if len(tokens) > 1:
            raise ValueError(f'Quote values containing spaces at line {number}')
        values[key] = tokens[0] if tokens else ''
    return values


def cloud_read(command, env):
    """Discard raw CLI errors: they can contain credentials and request details."""
    try:
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None, 'UNVERIFIED', 'CLI unavailable or timed out; check locally.'
    if result.returncode:
        err = result.stderr.lower()
        denied = any(x in err for x in ('accessdenied', 'notauthorized', 'not authorized'))
        expired = any(x in err for x in ('expiredtoken', 'expired token', 'token has expired'))
        return None, 'DENIED' if denied else 'UNVERIFIED', (
            'Access denied; inspect caller permissions and role trust.' if denied else
            'Session expired; sign in again.' if expired else
            'CLI request failed; check local authentication, region, and connectivity.')
    try:
        return json.loads(result.stdout), 'VERIFIED', 'Signed read request succeeded.'
    except ValueError:
        return None, 'UNVERIFIED', 'CLI returned an unexpected response.'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local-only', action='store_true', help='Skip all cloud requests.')
    parser.add_argument('--list-oci-profiles', action='store_true',
                        help='List only profile names from OCI config, without cloud requests.')
    args = parser.parse_args()
    os.umask(0o077)
    rows = []
    def add(check, status, detail):
        rows.append(dict(check=check, status=status, detail=detail))
    allowed = {line.partition('=')[0] for line in (ROOT / '.env.example').read_text().splitlines()
               if line and not line.startswith('#')}
    config = {key: os.environ[key] for key in allowed if os.environ.get(key)}
    env_path = ROOT / '.env'
    invalid = False
    if env_path.exists():
        try:
            config.update({k: v for k, v in dotenv(env_path, allowed).items() if v})
            add('.env', 'VERIFIED', 'Parsed as data; values omitted from reports.')
        except ValueError as exc:
            invalid = True
            add('.env', 'MISSING', str(exc))
    else:
        add('.env', 'MISSING', 'Copy .env.example to .env, chmod 600 .env, then populate locally.')
    if args.list_oci_profiles:
        if invalid:
            print('Correct invalid .env syntax before listing profiles.')
            return 2
        try:
            profiles = read_oci_config(oci_config_path(config))
        except ValueError as exc:
            print(str(exc))
            return 2
        names = (['DEFAULT'] if profiles.defaults() else []) + profiles.sections()
        print('OCI profile names (no credentials):')
        for name in names:
            print(json.dumps(name))
        return 0
    for tool in ('python3', 'aws', 'oci', 'terraform', 'ssh'):
        add('tool:' + tool, 'VERIFIED' if shutil.which(tool) else 'MISSING',
            'Executable found (version compatibility unverified).' if shutil.which(tool)
            else f'Install {tool}; see docs/RUNBOOK.md.')
    optional = {'AWS_PROFILE', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN',
                'AWS_PROVISION_ROLE_ARN', 'AWS_AUTHZ_POLICY_SOURCE_ARN', 'OCI_CLI_PASSPHRASE',
                'AWS_BILLING_PROFILE', 'OCI_BILLING_REGION', 'BILLING_START_UTC', 'BILLING_END_UTC'}
    optional.update({'OCI_CLI_PROFILE', 'OCI_CLI_CONFIG_FILE', 'OCI_CLI_AUTH'})
    profile_mode = bool(config.get('OCI_CLI_PROFILE'))
    if profile_mode:
        optional.update(OCI_CREDENTIAL_FIELDS)
        optional.add('OCI_EXPECTED_TENANCY_OCID')
    for key in sorted(allowed - optional):
        if not config.get(key):
            add('config:' + key, 'MISSING', f'Set {key} in .env (see .env.example).')
    keys = bool(config.get('AWS_ACCESS_KEY_ID') or config.get('AWS_SECRET_ACCESS_KEY'))
    if keys and (config.get('AWS_PROFILE') or not all(config.get(k) for k in
                  ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY'))):
        invalid = True
        add('AWS authentication', 'MISSING', 'Choose profile OR a complete key pair, never both.')
    if config.get('AWS_SESSION_TOKEN') and not keys:
        invalid = True
        add('AWS authentication', 'MISSING', 'A session token requires its matching key pair.')
    if not keys and not config.get('AWS_PROFILE'):
        add('AWS authentication', 'MISSING', 'Set AWS_PROFILE to a non-root lab profile.')
    for key in (('SSH_PRIVATE_KEY_PATH', 'SSH_PUBLIC_KEY_PATH') if profile_mode else
                ('OCI_CLI_KEY_FILE', 'SSH_PRIVATE_KEY_PATH', 'SSH_PUBLIC_KEY_PATH')):
        if config.get(key):
            path = Path(config[key]).expanduser()
            path = path if path.is_absolute() else ROOT / path
            config[key] = str(path)
            add('file:' + key, 'VERIFIED' if path.is_file() else 'MISSING',
                'Referenced file exists.' if path.is_file() else 'Referenced file does not exist.')
    try:
        aws = ipaddress.ip_network(config['AWS_VPC_CIDR'])
        oci = ipaddress.ip_network(config['OCI_VCN_CIDR'])
        if aws.overlaps(oci):
            raise ValueError()
        for key, parent in (('AWS_ENDPOINT_SUBNET_CIDR', aws), ('OCI_PROBE_SUBNET_CIDR', oci)):
            if not ipaddress.ip_network(config[key]).subnet_of(parent):
                raise ValueError()
        add('configured CIDRs', 'VERIFIED', 'Nonoverlapping VPC/VCN; subnets contained. Inventory overlap unverified.')
    except (KeyError, ValueError, TypeError):
        add('configured CIDRs', 'MISSING', 'Set valid nonoverlapping VPC/VCN CIDRs and contained subnets.')
    env = os.environ.copy()
    env.update(config)
    env.update(AWS_PAGER='', AWS_EC2_METADATA_DISABLED='true', AWS_CLI_AUTO_PROMPT='off')
    oci_command = ['oci']
    oci_valid = not invalid
    oci_tenancy = config.get('OCI_CLI_TENANCY')
    if profile_mode and not invalid:
        try:
            profile_path, oci_tenancy, auth = oci_profile(config)
            # Environment credentials override profile fields in OCI CLI. Remove them
            # so the checked profile is also the identity used by the actual request.
            for key in OCI_CREDENTIAL_FIELDS:
                env.pop(key, None)
            env['OCI_CLI_AUTH'] = auth
            oci_command += ['--profile', config['OCI_CLI_PROFILE'], '--config-file',
                            str(profile_path), '--auth', auth]
            add('OCI profile', 'VERIFIED', 'Profile, tenancy, and referenced files found locally; authentication unverified.')
        except ValueError as exc:
            oci_valid = False
            add('OCI profile', 'MISSING', str(exc))
    aws_ready = (not invalid and shutil.which('aws') and config.get('AWS_REGION') and
                 re.fullmatch(r'\d{12}', config.get('AWS_EXPECTED_ACCOUNT_ID', '')) and
                 (keys or config.get('AWS_PROFILE')))
    if not args.local_only and aws_ready:
        # Explicit CLI profile prevents ambient key credentials from selecting a different caller.
        command = ['aws']
        if config.get('AWS_PROFILE'):
            command += ['--profile', config['AWS_PROFILE']]
        if config.get('AWS_PROVISION_ROLE_ARN'):
            add('AWS identity', 'UNVERIFIED', 'Configure a role profile as AWS_PROFILE and leave AWS_PROVISION_ROLE_ARN blank; direct role assumption is not implemented yet.')
        else:
            data, status, detail = cloud_read(command + ['sts', 'get-caller-identity', '--region',
                                                       config['AWS_REGION'], '--output', 'json'], env)
            if status == 'VERIFIED':
                if not isinstance(data, dict) or data.get('Account') != config['AWS_EXPECTED_ACCOUNT_ID']:
                    status, detail = 'TARGET_MISMATCH', 'Caller does not match AWS_EXPECTED_ACCOUNT_ID; check profile and member account.'
                elif str(data.get('Arn', '')).endswith(':root'):
                    status, detail = 'TARGET_MISMATCH', 'Root credentials selected; configure a non-root lab identity.'
                else:
                    detail = 'Caller matches expected account. Provisioning permissions remain unverified.'
            add('AWS sts:GetCallerIdentity', status, detail)
    else:
        add('AWS sts:GetCallerIdentity', 'UNVERIFIED', 'Skipped: local-only mode or incomplete AWS tool/configuration.')
    oci_fields = ('OCI_REGION', 'OCI_COMPARTMENT_OCID')
    if not profile_mode:
        oci_fields += ('OCI_EXPECTED_TENANCY_OCID', 'OCI_CLI_TENANCY', 'OCI_CLI_USER', 'OCI_CLI_FINGERPRINT', 'OCI_CLI_KEY_FILE')
        env['OCI_CLI_AUTH'] = 'api_key'
    if oci_valid and oci_tenancy and config.get('OCI_EXPECTED_TENANCY_OCID') and oci_tenancy != config['OCI_EXPECTED_TENANCY_OCID']:
        oci_valid = False
        add('OCI identity', 'TARGET_MISMATCH', 'Configured tenancy differs from expected tenancy; no OCI request made.')
    if not args.local_only and oci_valid and shutil.which('oci') and all(config.get(k) for k in oci_fields):
        _, status, detail = cloud_read(oci_command + ['network', 'vcn', 'list', '--compartment-id',
                                       config['OCI_COMPARTMENT_OCID'], '--limit', '1',
                                       '--region', config['OCI_REGION'], '--output', 'json'], env)
        add('OCI VCN list in configured compartment', status, detail + ' Compartment tenancy membership remains unverified.')
    else:
        add('OCI signed read', 'UNVERIFIED', 'Skipped: local-only mode or incomplete OCI tool/configuration.')
    with (ROOT / 'docs/access-matrix.csv').open() as source:
        for entry in csv.DictReader(source):
            add(f"{entry['cloud']} stage {entry['stage']}: {entry['permission_family_or_candidate_actions']}",
                'UNVERIFIED', entry['limitation_or_manual_remediation'])
    add('Provisioning readiness', 'UNVERIFIED',
        'Starter only: provider feasibility, exact action inventory/simulation, role trust/PassRole, quotas, regional eligibility, image/shape, and live inventory checks remain unimplemented. Never use this report to authorize apply.')
    folder = ROOT / 'artifacts'
    folder.mkdir(mode=0o700, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ-'), dir=folder))
    (run / 'validation.json').write_text(json.dumps({'starter': True, 'checks': rows}, indent=2) + '\n')
    report = '\n'.join(f"{r['status']:16} {r['check']}: {r['detail']}" for r in rows) + '\n'
    (run / 'validation.txt').write_text(report)
    print(report, end='')
    print(f'Report: {run / "validation.txt"}')
    statuses = {r['status'] for r in rows}
    return (2 if 'MISSING' in statuses else 3 if 'TARGET_MISMATCH' in statuses else
            4 if 'DENIED' in statuses else 5)


if __name__ == '__main__':
    sys.exit(main())
