"""Find AWS/OCI flow records for a saved smoke or bandwidth test; never create resources."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import sys
import time

import infra

UTC = dt.timezone.utc


def timestamp(value):
    value = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('Timezone required')
    return value.astimezone(UTC)


def context(report, expected):
    if report.get('status') not in ('ECHO_VERIFIED', 'BANDWIDTH_COMPLETED') or not report.get('flow_log_context'):
        raise infra.n.Stop('Run a fresh private echo test to record its flow-log identifiers and time window.')
    c = report['flow_log_context']
    if (c['aws_account_id'] != expected['aws_expected_account_id'] or c['aws_region'] != expected['aws_region']
            or c['oci_region'] != expected['oci_region'] or c['oci_compartment_id'] != expected['oci_compartment_ocid']
            or c['aws_log_group'] != '/aws/vpc/' + expected['lab_id']):
        raise infra.n.Stop('Test report targets differ from the configured lab.')
    ipaddress.IPv4Address(c['oci_private_ip'])
    if not c['endpoint_private_ips'] or not c['endpoint_eni_ids']:
        raise ValueError('Missing endpoint context')
    for address in c['endpoint_private_ips']:
        ipaddress.IPv4Address(address)
    for eni in c['endpoint_eni_ids']:
        if not re.fullmatch(r'eni-[a-f0-9]+', eni):
            raise ValueError('Invalid ENI')
    start, end = timestamp(report['test_started_utc']), timestamp(report['test_finished_utc'])
    if not 0 <= (end - start).total_seconds() <= (3600 if report.get("status") == "BANDWIDTH_COMPLETED" else 600):
        raise ValueError('Invalid test interval')
    return c, start, end


def commands(c, start, end, aws, oci):
    low = start - dt.timedelta(seconds=120)
    high = end + dt.timedelta(seconds=120)
    # Address/port/interface filtering is finalized from parsed records so one
    # query can safely cover multiple endpoint IPs and both flow directions.
    port = int(c.get('port', 443))
    if port not in (443, 5201):
        raise ValueError('Unexpected test port')
    aws_filter = json.dumps(c['oci_private_ip'])
    a = aws + ['logs', 'filter-log-events', '--log-group-name', c['aws_log_group'],
               '--start-time', str(int(low.timestamp() * 1000)), '--end-time', str(int(high.timestamp() * 1000)),
               '--filter-pattern', aws_filter, '--limit', '100']
    o = None
    if c.get('oci_log_id') and c.get('oci_log_group_id'):
        for field, kind in [('oci_compartment_id', 'compartment'), ('oci_log_group_id', 'loggroup'), ('oci_log_id', 'log')]:
            if not re.fullmatch(r'ocid1\.' + kind + r'\.[A-Za-z0-9._-]+', c[field]):
                raise ValueError('Invalid log scope')
        pairs = []
        for address in c['endpoint_private_ips']:
            pairs.append(f"(data.sourceAddress = '{c['oci_private_ip']}' and data.destinationAddress = '{address}')")
            pairs.append(f"(data.sourceAddress = '{address}' and data.destinationAddress = '{c['oci_private_ip']}')")
        scope = '/'.join(c[k] for k in ('oci_compartment_id', 'oci_log_group_id', 'oci_log_id'))
        query = (f'search "{scope}" | where (' + ' or '.join(pairs) + ') and data.protocol = 6 '
                 f'and (data.sourcePort = {port} or data.destinationPort = {port}) '
                 f'and data.startTime <= {int(high.timestamp())} and data.endTime >= {int(low.timestamp())} '
                 '| sort by datetime desc')
        # Search includes ingestion delay; capture-window fields above still
        # restrict the packet times to this test, rather than later invocations.
        search_end = max(high, dt.datetime.now(UTC) + dt.timedelta(seconds=1))
        o = oci + ['logging-search', 'search-logs', '--search-query', query,
                   '--time-start', low.isoformat(), '--time-end', search_end.isoformat(), '--limit', '100']
    return {'aws': a, 'oci': o}


def matches(record, c, start, end):
    vm, endpoints = c['oci_private_ip'], c['endpoint_private_ips']
    pair = ((record['source'] == vm and record['destination'] in endpoints and record['destination_port'] == c.get('port', 443))
            or (record['destination'] == vm and record['source'] in endpoints and record['source_port'] == c.get('port', 443)))
    return (pair and record['protocol'] == 6 and record['start'] <= end.timestamp() + 120
            and record['end'] >= start.timestamp() - 120)


def aws_records(response, c, start, end):
    records = []
    for event in response.get('events', []):
        fields = event.get('message', '').split()
        if len(fields) != 14 or fields[2] not in c['endpoint_eni_ids']:
            continue
        try:
            r = {'cloud': 'aws', 'interface': fields[2], 'source': fields[3], 'destination': fields[4],
                 'source_port': int(fields[5]), 'destination_port': int(fields[6]), 'protocol': int(fields[7]),
                 'packets': int(fields[8]), 'bytes': int(fields[9]), 'start': int(fields[10]), 'end': int(fields[11]),
                 'action': fields[12], 'status': fields[13]}
        except ValueError:
            continue
        if matches(r, c, start, end):
            records.append(r)
    return records


def oci_records(response, c, start, end):
    records = []
    data = response.get('data', {})
    for result in data.get('results') or []:
        outer = result.get('data', {})
        content = outer.get('logContent', outer)
        values = {k.lower(): v for k, v in content.get('data', {}).items()}
        metadata = {k.lower(): v for k, v in content.get('oracle', {}).items()}
        if metadata.get('vnicocid', c['oci_probe_vnic_id']) != c['oci_probe_vnic_id']:
            continue
        try:
            r = {'cloud': 'oci', 'interface': c['oci_probe_vnic_id'],
                 'source': values['sourceaddress'], 'destination': values['destinationaddress'],
                 'source_port': int(values['sourceport']), 'destination_port': int(values['destinationport']),
                 'protocol': int(values['protocol']), 'packets': int(values['packets']),
                 'bytes': int(values['bytesout']), 'start': int(values['starttime']), 'end': int(values['endtime']),
                 'action': values['action'], 'status': values['status']}
        except (ValueError, TypeError, KeyError):
            continue  # NoData/SkipData quality events have no packet tuple.
        if matches(r, c, start, end):
            records.append(r)
    return records


def accepted(records):
    return [r for r in records if r['action'] == 'ACCEPT' and r['status'] == 'OK']


def shared_tuples(results):
    def key(r):
        return tuple(r[k] for k in ('source', 'destination', 'source_port', 'destination_port', 'protocol'))
    return sorted({key(r) for r in accepted(results.get('aws', []))} &
                  {key(r) for r in accepted(results.get('oci', []))})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--test', type=Path, help='The exact private-echo JSON report to inspect.')
    source.add_argument('--bandwidth-run', type=Path, help='Completed bandwidth run directory; query TCP 5201 within its window.')
    parser.add_argument('--pair', type=int, default=1, help='Deployed pair in a saved bandwidth run (default 1).')
    source.add_argument('--latest', action='store_true', help='Inspect the newest private-echo report.')
    parser.add_argument('--cloud', choices=('aws', 'oci', 'both'), default='both')
    parser.add_argument('--wait', type=int, default=0, metavar='SECONDS', help='Bounded polling, 0–900 seconds; no repeated test invocations.')
    parser.add_argument('--print-commands', action='store_true', help='Print native CLI read commands without executing them.')
    args = parser.parse_args()
    os.umask(0o077)
    if not 0 <= args.wait <= 900:
        raise ValueError('Wait must be between 0 and 900 seconds')
    path = args.test
    if args.latest:
        files = sorted((infra.ROOT / 'artifacts').glob('*-private-echo.json'))
        if not files:
            raise infra.n.Stop('No private-echo report; run 30_test_connectivity.sh first.')
        path = files[-1]
    if args.bandwidth_run:
        path = args.bandwidth_run / 'manifest.json'
        saved = json.loads(path.read_text())
        if saved.get('status') != 'COMPLETED' or not saved.get('monitoring'):
            raise infra.n.Stop('Run a fresh completed bandwidth test after provisioning mon to save its flow-log context.')
        pairs = [p for p in saved['pairs'] if p['pair'] == args.pair]
        if len(pairs) != 1:
            raise ValueError('Requested bandwidth pair absent')
        pair, mon, net = pairs[0], saved['monitoring'], saved['network']
        report = {'status': 'BANDWIDTH_COMPLETED', 'test_started_utc': saved['started_utc'], 'test_finished_utc': saved['finished_utc'],
                  'flow_log_context': {'aws_account_id': net['aws_account_id'], 'aws_region': net['aws_region'],
                    'oci_region': net['oci_region'], 'oci_compartment_id': net['oci_compartment_ocid'],
                    'aws_log_group': mon['aws_log_group'], 'oci_log_group_id': mon['oci_log_group_id'], 'oci_log_id': mon['oci_log_id'],
                    'endpoint_private_ips': [pair['aws_private_ip']], 'endpoint_eni_ids': [pair['aws_eni_id']],
                    'oci_private_ip': pair['oci_private_ip'], 'oci_probe_vnic_id': pair['oci_vnic_id'], 'port': 5201}}
    else:
        report = json.loads(path.read_text())
    v, env, aws, oci = infra.n.load_configuration()
    c, start, end = context(report, v)
    selected = ('aws', 'oci') if args.cloud == 'both' else (args.cloud,)
    cmd = commands(c, start, end, aws, oci)
    for cloud in selected:
        if cmd[cloud] is None:
            raise infra.n.Stop('This test predates OCI flow logging; run a fresh echo after enabling it.')
    if args.print_commands:
        for cloud in selected:
            print('# ' + cloud.upper()); print(shlex.join(cmd[cloud]))
        return 0
    infra.identity(v, env, aws, oci)
    print('Test:', path, flush=True)
    print('Packet window:', start.isoformat(), 'through', end.isoformat(), '(120-second aggregation tolerance)', flush=True)
    deadline, last = time.monotonic() + args.wait, None
    results = {}
    while True:
        cmd = commands(c, start, end, aws, oci)
        def fetch(cloud):
            response = infra.n.run(cmd[cloud], env, timeout=45, json_result=True)
            parse = aws_records if cloud == 'aws' else oci_records
            return cloud, parse(response, c, start, end)
        with ThreadPoolExecutor(max_workers=len(selected)) as pool:
            for cloud, records in pool.map(fetch, selected):
                results[cloud] = records
        counts = {cloud: len(accepted(results[cloud])) for cloud in selected}
        common = shared_tuples(results) if args.cloud == 'both' else []
        complete = all(counts.values()) and (bool(common) if args.cloud == 'both' else True)
        status = 'MATCHED' if complete else 'PENDING_OR_NOT_OBSERVED'
        output = {'checked_utc': dt.datetime.now(UTC).isoformat(), 'test_report': str(path.resolve()),
                  'status': status, 'records': results, 'shared_accepted_tuples': common,
                  'scope': 'Matching endpoint interfaces, addresses, TCP ports and capture-time window; aggregated flows cannot identify a unique Lambda nonce/request ID.'}
        evidence = path.with_name(path.stem + (f'-pair{args.pair}' if args.bandwidth_run else '') + '-flows-' + args.cloud + '.json')
        evidence.write_text(json.dumps(output, indent=2) + '\n')
        if counts != last or complete:
            print('Accepted records:', json.dumps(counts), flush=True)
            last = counts
        if complete or time.monotonic() >= deadline:
            for cloud in selected:
                for record in results[cloud][:4]:
                    print(f"{cloud.upper()}: {record['source']}:{record['source_port']} -> {record['destination']}:{record['destination_port']} TCP {record['action']} {record['status']}", flush=True)
            print(status + '; evidence: ' + str(evidence), flush=True)
            if not complete:
                print('Logs may still be batching, delayed or skipped. Rerun this lookup; it generates no test traffic.', flush=True)
            return 0 if complete else 9
        time.sleep(min(30, max(0, deadline - time.monotonic())))


def entry():
    try:
        return main()
    except (infra.n.Stop, OSError, ValueError, KeyError, TypeError) as exc:
        print('STOP:', str(exc) if isinstance(exc, infra.n.Stop) else 'Invalid test report or log response; refusing to infer a match.', file=sys.stderr)
        return 6


if __name__ == '__main__':
    sys.exit(entry())
