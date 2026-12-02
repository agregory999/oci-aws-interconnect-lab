"""Measure private ICMP round-trip latency from both bandwidth VMs concurrently."""
import argparse
import concurrent.futures
import csv
import datetime as dt
import hashlib
import html
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import bandwidth_infra as b
import bandwidth_test as t
import infra as smoke
import network as n


def write_report(folder, report):
    (folder / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    columns = ['pair', 'origin', 'transmitted', 'received', 'loss_percent', 'min_ms', 'avg_ms', 'max_ms', 'mdev_ms']
    rows = [dict(pair=x['pair'], origin=x['origin'], **x['summary']) for x in report['results'] if 'summary' in x]
    with (folder / 'summary.csv').open('w', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader(); writer.writerows(rows)
    cells = ''.join('<tr>' + ''.join('<td>' + html.escape(str(row.get(c) if row.get(c) is not None else 'Unavailable')) + '</td>' for c in columns) + '</tr>' for row in rows)
    errors = ''.join('<li>' + html.escape(x) + '</li>' for x in report['errors'])
    (folder / 'report.html').write_text('<!doctype html><meta charset="utf-8"><title>Private RTT</title>'
        '<style>body{font:16px system-ui;margin:40px}td,th{padding:8px;text-align:left}table{border-collapse:collapse}tr{border-bottom:1px solid #ddd}</style>'
        '<h1>Private round-trip latency</h1><p>' + html.escape(report['status'] + ' — ' + report['label']) + '</p>'
        '<p>Each origin measures the full round trip. These are ICMP RTTs, not one-way latency. Missing RTTs remain unavailable.</p>'
        '<table><tr>' + ''.join('<th>' + c + '</th>' for c in columns) + '</tr>' + cells + '</table><ul>' + errors + '</ul>')


def probe(pair, origin, config, env, count, source):
    oci, aws = t.ssh_commands(config, pair)
    local, peer = ('oci_private_ip', 'aws_private_ip') if origin == 'OCI' else ('aws_private_ip', 'oci_private_ip')
    command = ['timeout', '-s', 'TERM', str(count + 20), 'python3', '-c', t.client_runtime(source),
               '--peer', pair[peer], '--expected-source', pair[local], '--count', str(count)]
    result = json.loads(t.remote(oci if origin == 'OCI' else aws, command, env, count + 35))
    result.update(pair=pair['pair'], origin=origin)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--count', type=int, default=60, help='Probes per origin, one per second (1–300).')
    parser.add_argument('--label', choices=('idle', 'loaded'), default='idle', help='Describe the intended conditions; loaded requires a running updated bandwidth runner.')
    args = parser.parse_args()
    if not 1 <= args.count <= 300:
        parser.error('Count must be 1–300.')
    os.umask(0o077)
    with t.measurement_lock() as active:
        if (args.label == 'loaded') != active:
            raise n.Stop('For --label loaded, start the updated bandwidth runner first; for idle, wait for it to finish.')
        out = b.outputs()
        if not out.get('rtt_enabled') or not all(p.get('oci_rtt_nsg_id') for p in out['pairs']):
            raise n.Stop('Apply the bandwidth RTT Terraform rules first; see docs/RUNBOOK.md.')
        v, env, aws, oci = n.load_configuration()
        b.target_identity(v, env, aws, oci)
        values = json.loads((b.STATE / 'inputs.json').read_text())
        net = json.loads((n.STATE / 'terraform.tfstate').read_text())['outputs']['network']['value']
        if any(net.get(k) != values['network'].get(k) for k in ('aws_vpc_id', 'oci_vcn_id', 'aws_interconnect_id', 'oci_virtual_circuit_id')):
            raise n.Stop('Shared network changed; reconcile bandwidth before testing.')
        b.require_live_net(net, v, env, aws, oci)
        b.check_health(env, aws, oci)
        config = smoke.config()
        source = (b.ROOT / 'app/bandwidth/latency.py').read_text()
        for pair in out['pairs']:
            t.require_trusted(pair)
            for ssh in t.ssh_commands(config, pair):
                t.remote(ssh, ['sh', '-c', 'command -v ping && test -f /opt/interconnect-bandwidth/sample.py'], env, 25)
        folder = Path(tempfile.mkdtemp(prefix=dt.datetime.now(t.UTC).strftime('%Y%m%dT%H%M%SZ-rtt-'), dir=b.ROOT / 'artifacts'))
        report = {'status': 'RUNNING', 'label': args.label, 'bandwidth_runner_active_at_start': active,
                  'started_utc': dt.datetime.now(t.UTC).isoformat(), 'count_per_origin': args.count,
                  'runtime_sha256': hashlib.sha256(source.encode()).hexdigest(), 'results': [], 'errors': []}
        write_report(folder, report)
        print(f'Testing both origins: {args.count} probes each, about {args.count + 10} seconds. Saving: {folder}', flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2 * len(out['pairs'])) as pool:
            futures = {pool.submit(probe, p, origin, config, env, args.count, source): (p['pair'], origin)
                       for p in out['pairs'] for origin in ('OCI', 'AWS')}
            for future in concurrent.futures.as_completed(futures):
                pair, origin = futures[future]
                try:
                    result = future.result()
                    report['results'].append(result)
                    (folder / f'pair-{pair}-{origin.lower()}.json').write_text(json.dumps(result, indent=2) + '\n')
                    summary = result.get('summary', {})
                    if result.get('error') or not summary.get('received'):
                        report['errors'].append(f'Pair {pair} {origin}: no successful RTT result.')
                    print(f'Pair {pair} {origin} origin: average {summary.get("avg_ms")} ms; loss {summary.get("loss_percent")}%', flush=True)
                except (n.Stop, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                    report['errors'].append(f'Pair {pair} {origin}: ' + n.redact_text(str(exc)))
        report['finished_utc'] = dt.datetime.now(t.UTC).isoformat()
        report['status'] = 'FAILED' if report['errors'] else ('COMPLETED_WITH_LOSS' if any(x['summary']['loss_percent'] for x in report['results']) else 'COMPLETED')
        write_report(folder, report)
        print(report['status'], 'Report:', folder / 'report.html')
        return 8 if report['errors'] else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (n.Stop, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print('STOP:', str(exc) if isinstance(exc, n.Stop) else 'RTT configuration or SSH unavailable.', file=sys.stderr)
        sys.exit(8)
