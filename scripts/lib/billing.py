"""Read AWS Cost Explorer for a configurable account-wide window; no settings changes."""
import argparse
import datetime as dt
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

import validate_access as access

ROOT = Path(__file__).resolve().parents[2]
UTC = dt.timezone.utc


class BillingError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def window(now, hours, granularity):
    end = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    start = end - dt.timedelta(hours=hours)
    if granularity == 'HOURLY':
        if hours > 336:
            raise ValueError('Hourly queries are limited to the past 14 days (336 hours).')
        return start.strftime('%Y-%m-%dT%H:%M:%SZ'), end.strftime('%Y-%m-%dT%H:%M:%SZ')
    # Daily data cannot isolate hours; explicitly expand to covering UTC calendar days.
    requested_start = now.astimezone(UTC) - dt.timedelta(hours=hours)
    return requested_start.date().isoformat(), (now.astimezone(UTC).date() + dt.timedelta(days=1)).isoformat()


def summarize(buckets, dimensions):
    totals = {}
    for bucket in buckets:
        for group in bucket.get('Groups', []):
            keys = group['Keys']
            metric = group['Metrics']['UnblendedCost']
            if len(keys) != len(dimensions):
                raise ValueError('Unexpected billing group dimensions.')
            amount = Decimal(metric['Amount'])
            if not amount.is_finite():
                raise ValueError('Invalid billing amount.')
            key = (tuple(keys), metric['Unit'])
            totals[key] = totals.get(key, Decimal(0)) + amount
    return [dict(zip(dimensions, keys), amount=str(amount), currency=unit)
            for (keys, unit), amount in sorted(totals.items(), key=lambda item: item[1], reverse=True)]


def query(command, env):
    try:
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        raise BillingError('UNAVAILABLE', 'AWS CLI unavailable or timed out; no billing conclusion.') from None
    if result.returncode:
        error = result.stderr.lower()
        if 'hourly' in error and any(x in error for x in ('enable', 'opt', 'available', 'granular')):
            raise BillingError('HOURLY_UNAVAILABLE', 'Enable hourly data manually in Cost Management preferences, or use --granularity daily.')
        if any(x in error for x in ('accessdenied', 'access denied', 'not authorized')):
            raise BillingError('ACCESS_DENIED', 'Check ce:GetCostAndUsage access and management-account member billing visibility; hourly opt-in can also cause denial. Use --profile for an authorized billing profile.')
        if any(x in error for x in ('not enabled', 'not subscribed', 'not registered', 'optinrequired')):
            raise BillingError('BILLING_NOT_ENABLED', 'Enable Cost Explorer manually in the billing console and wait for data preparation.')
        if 'dataunavailable' in error:
            raise BillingError('PENDING_DATA', 'AWS billing data is not available yet; rerun later.')
        match = re.search(r'an error occurred \(([a-z0-9]+)\)', error)
        raise BillingError('UNAVAILABLE', 'AWS billing request failed' + (f' ({match.group(1)})' if match else '') + '; check authentication and Cost Explorer prerequisites.')
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hours', type=int, default=24, help='Lookback hours; hourly mode uses completed UTC hours (default: 24).')
    parser.add_argument('--group-by', choices=('service', 'usage-type', 'both'), default='service')
    parser.add_argument('--granularity', choices=('hourly', 'daily'), default='hourly')
    parser.add_argument('--profile', help='AWS CLI billing profile; defaults to AWS_BILLING_PROFILE, then AWS_PROFILE in project config.')
    parser.add_argument('--end', help='UTC reference time for repeatable queries, e.g. 2026-12-02T03:00:00Z; defaults to now.')
    parser.add_argument('--print-command', action='store_true', help='Print the native CLI query without calling AWS.')
    args = parser.parse_args()
    if not 1 <= args.hours <= 8784:
        parser.error('--hours must be between 1 and 8784.')
    now = dt.datetime.now(UTC)  # Determine actual current time before every API invocation.
    reference = dt.datetime.fromisoformat(args.end.replace('Z', '+00:00')) if args.end else now
    if reference.tzinfo is None or reference > now:
        parser.error('--end must include a timezone and must not be in the future.')
    allowed = {x.partition('=')[0] for x in (ROOT / '.env.example').read_text().splitlines() if x and not x.startswith('#')}
    config = access.dotenv(ROOT / '.env.example', allowed)
    config.update({k: os.environ[k] for k in allowed if os.environ.get(k)})
    if (ROOT / '.env').exists():
        config.update(access.dotenv(ROOT / '.env', allowed))
    profile = args.profile or config.get('AWS_BILLING_PROFILE') or config.get('AWS_PROFILE')
    account = config.get('AWS_EXPECTED_ACCOUNT_ID', '')
    if not profile or not re.fullmatch(r'\d{12}', account):
        raise ValueError('Configure AWS_PROFILE and AWS_EXPECTED_ACCOUNT_ID, or select --profile with a configured target account.')
    granularity = args.granularity.upper()
    if granularity == 'HOURLY' and reference - dt.timedelta(hours=args.hours) < now - dt.timedelta(days=14):
        raise ValueError('Hourly query window must be within the last 14 days; use daily for older data.')
    start, end = window(reference, args.hours, granularity)
    dimensions = {'service': ['SERVICE'], 'usage-type': ['USAGE_TYPE'], 'both': ['SERVICE', 'USAGE_TYPE']}[args.group_by]
    env = os.environ.copy()
    # Always use the selected named profile, rather than ambient access keys.
    for key in ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'AWS_SECURITY_TOKEN',
                'AWS_ROLE_ARN', 'AWS_WEB_IDENTITY_TOKEN_FILE'):
        env.pop(key, None)
    env.update(AWS_PAGER='', AWS_CLI_AUTO_PROMPT='off')
    aws = ['aws', '--profile', profile, '--region', 'us-east-1', '--output', 'json', '--no-cli-pager']
    command = aws + ['ce', 'get-cost-and-usage', '--time-period', f'Start={start},End={end}',
                     '--granularity', granularity, '--metrics', 'UnblendedCost', '--group-by']
    command += ['Type=DIMENSION,Key=' + dim for dim in dimensions]
    command += ['--filter', json.dumps({'Dimensions': {'Key': 'LINKED_ACCOUNT', 'Values': [account]}}), '--no-paginate']
    if args.print_command:
        print(shlex.join(command[:-1]))  # Native CLI auto-pagination remains enabled for this printed command.
        return 0
    folder = ROOT / 'artifacts'
    folder.mkdir(exist_ok=True)
    report = {'queried_utc': now.isoformat(), 'profile': profile, 'target_account': account,
              'reference_utc': reference.astimezone(UTC).isoformat(), 'hours': args.hours,
              'start_inclusive': start, 'end_exclusive': end, 'granularity': granularity,
              'metric': 'UnblendedCost', 'dimensions': dimensions,
              'scope': 'Target account, all AWS regions/services; not lab-specific; all record types including credits/refunds.',
              'freshness': 'Not real time. Billing can lag more than 24 hours. Empty/zero results do not prove no charges.',
              'final_bill_verified': False}
    code = 0
    try:
        identity = query(aws + ['sts', 'get-caller-identity'], env)
        report['caller_account'] = identity['Account']
        print(f'Account {account}; caller account {identity["Account"]}; {granularity}: {start} to {end} (exclusive)', flush=True)
        print('UnblendedCost, including reported credits/refunds; account-wide across all regions. Not a final bill.', flush=True)
        print('Cost Explorer charges per API page; billing is delayed, not real time.', flush=True)
        buckets = []
        seen = set()
        token = None
        for page in range(100):
            response = query(command + (['--next-page-token', token] if token else []), env)
            buckets.extend(response.get('ResultsByTime', []))
            token = response.get('NextPageToken')
            if not token:
                break
            if token in seen:
                raise ValueError('Repeated billing page token; refusing incomplete totals.')
            seen.add(token)
        else:
            raise ValueError('Billing pagination limit reached; refusing incomplete totals.')
        rows = summarize(buckets, dimensions)
        report.update(rows=rows, api_pages=page + 1, estimated=any(x.get('Estimated', False) for x in buckets),
                      returned_intervals=sorted(set((x['TimePeriod']['Start'], x['TimePeriod']['End']) for x in buckets)))
        report['status'] = 'REPORTED_COST' if any(Decimal(x['amount']) != 0 for x in rows) else 'NO_REPORTED_CHARGE_YET'
        for row in rows:
            print(' | '.join(row[dim] for dim in dimensions) + f' | {row["amount"]} {row["currency"]}')
        for unit in sorted({x['currency'] for x in rows}):
            total = sum((Decimal(x['amount']) for x in rows if x['currency'] == unit), Decimal(0))
            print(f'TOTAL REPORTED: {total} {unit}')
        code = 0 if report['status'] == 'REPORTED_COST' else 9
    except BillingError as exc:
        report.update(status=exc.status, message=str(exc))
        code = 4 if exc.status == 'ACCESS_DENIED' else 9
    path = folder / (now.strftime('%Y%m%dT%H%M%S%fZ') + '-aws-billing.json')
    with open(path, 'x', opener=lambda name, flags: os.open(name, flags, 0o600)) as output:
        json.dump(report, output, indent=2)
        output.write('\n')
    print(report['status'] + ': ' + report.get('message', report['freshness']))
    print('Report:', path)
    return code


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, KeyError, OSError):
        print('Invalid configuration, window, or billing response; no billing conclusion.', file=sys.stderr)
        sys.exit(6)
