"""Verify SSH/bootstrap, run bounded iperf3 ramps and collect cloud/host evidence."""
import argparse
import concurrent.futures
import csv
from contextlib import contextmanager
import datetime as dt
import fcntl
import html
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time

import bandwidth_infra as b
import infra as smoke
import network as n

UTC = dt.timezone.utc


@contextmanager
def measurement_lock(benchmark=False):
    """Exclude infrastructure mutations; permit RTT alongside one bandwidth run."""
    with (n.STATE / 'operation.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise n.Stop('An infrastructure operation or older bandwidth runner holds the network lock. Wait for it to finish.') from None
        with (b.STATE / 'test.lock').open('a') as traffic:
            try:
                fcntl.flock(traffic, (fcntl.LOCK_EX if benchmark else fcntl.LOCK_SH) | fcntl.LOCK_NB)
                active = False
            except BlockingIOError:
                if benchmark:
                    raise n.Stop('Another bandwidth test is running.') from None
                active = True
            if not benchmark:
                fcntl.flock(traffic, fcntl.LOCK_UN)
            yield active


def ssh_commands(config, pair, interactive=False):
    key = Path(config['SSH_PRIVATE_KEY_PATH']).expanduser()
    if not key.is_absolute():
        key = b.ROOT / key
    if not key.is_file() or key.stat().st_mode & 0o077:
        raise n.Stop('Use an existing owner-only SSH private key matching the Terraform public key.')
    public = str(ipaddress.IPv4Address(pair['oci_management_ip']))
    private = str(ipaddress.IPv4Address(pair['aws_private_ip']))
    hosts = str(b.STATE / 'known_hosts')
    common = ['ssh', '-F', '/dev/null', '-o', 'IdentitiesOnly=yes', '-o', 'ForwardAgent=no', '-o', 'ConnectTimeout=10',
              '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=3', '-o', 'UserKnownHostsFile=' + hosts,
              '-i', str(key)]
    strict = common + ['-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes']
    outer = common + (['-o', 'StrictHostKeyChecking=ask'] if interactive else ['-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes'])
    jump = strict + ['-W', '%h:%p', 'opc@' + public]
    return outer + ['opc@' + public], outer + ['-o', 'ProxyCommand=' + shlex.join(jump), 'ec2-user@' + private]


def require_trusted(pair):
    path = b.STATE / 'known_hosts'
    if not path.exists():
        raise n.Stop('Verify both VM host keys and log in with --show-login first; see docs/RUNBOOK.md.')
    for host in (pair['oci_management_ip'], pair['aws_private_ip']):
        result = subprocess.run(['ssh-keygen', '-F', host, '-f', str(path)], capture_output=True, text=True, timeout=10)
        if result.returncode:
            raise n.Stop('Missing trusted host key for ' + host + '; use --show-login and verify it first.')


def remote(ssh, command, env, timeout, cancel=None):
    """Keep stdin open as a liveness channel; close it on cancellation/disconnect."""
    with tempfile.TemporaryFile(mode='w+') as out, tempfile.TemporaryFile(mode='w+') as err:
        proc = subprocess.Popen(ssh + [shlex.join(command)], env=env, stdin=subprocess.PIPE,
                                stdout=out, stderr=err, start_new_session=True)
        deadline = time.monotonic() + timeout
        try:
            while proc.poll() is None:
                if (cancel and cancel.is_set()) or time.monotonic() >= deadline:
                    raise n.Stop('Remote test interrupted or timed out; traffic is bounded and disconnect stops the client.')
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
            if proc.returncode:
                err.seek(0)
                detail = n.redact_text(err.read(8000))[-1800:].strip()
                raise n.Stop(f'Remote command failed (exit {proc.returncode}): ' + (detail or 'No diagnostic output. Check host keys/bootstrap/receiver.'))
            out.seek(0)
            text = out.read(16_000_001)
            if len(text) > 16_000_000:
                raise n.Stop('Remote result exceeded the bounded report size.')
            return text
        finally:
            if proc.stdin:
                proc.stdin.close()
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()


def check_bootstrap(config, pairs, env):
    for pair in pairs:
        require_trusted(pair)
        oci, aws = ssh_commands(config, pair)
        script = 'sudo -n cloud-init status --wait && test -f /opt/interconnect-bandwidth/bootstrap-complete && iperf3 --version'
        remote(oci, ['timeout', '180', 'bash', '-c', script], env, 200)
        remote(aws, ['timeout', '180', 'bash', '-c', script + ' && systemctl is-active --quiet interconnect-iperf.service'], env, 200)
        print(f'Pair {pair["pair"]}: both bootstrap markers and receiver service passed.', flush=True)


def stream_profile(value):
    try:
        streams = [int(x) for x in value.split(',')]
    except ValueError:
        raise argparse.ArgumentTypeError('Use increasing stream counts, e.g. 1,2,4,8,16') from None
    if not streams or len(streams) > 5 or streams != sorted(set(streams)) or not 1 <= streams[0] <= streams[-1] <= 16:
        raise argparse.ArgumentTypeError('Use 1–5 strictly increasing stream counts between 1 and 16.')
    return streams


def target_profile(value):
    try:
        targets = [int(x) for x in value.split(',')]
    except ValueError:
        raise argparse.ArgumentTypeError('Use integer aggregate Mbps targets, e.g. 400,480,600.') from None
    if not targets or len(targets) > 8 or targets != sorted(set(targets)) or not 1 <= targets[0] <= targets[-1] <= 1000:
        raise argparse.ArgumentTypeError('Use 1–8 increasing aggregate targets between 1 and 1000 Mbps; omit the option for unlimited TCP.')
    return targets


def pacing_bps(target_mbps, streams, pairs):
    if target_mbps is None:
        return None
    if not 1 <= target_mbps <= 1000 or not 1 <= streams <= 16 or not 1 <= pairs <= 4:
        raise n.Stop('Pacing target/stream/pair counts outside bounds.')
    return target_mbps * 1_000_000 // (streams * pairs)


def summarize_stage(result):
    iperf = result['iperf']
    if iperf.get('error'):
        raise n.Stop('iperf3 reported an error; no successful sample was recorded.')
    receiver = iperf['end']['sum_received']
    rate = float(receiver['bits_per_second']) / 1_000_000
    if not math.isfinite(rate) or rate < 0 or receiver['seconds'] <= 0:
        raise n.Stop('Invalid receiver throughput result.')
    retransmits = iperf['end'].get('sum_sent', {}).get('retransmits')
    if retransmits is None:
        retransmits = iperf.get('server_output_json', {}).get('end', {}).get('sum_sent', {}).get('retransmits')
    return {'receiver_mbps': rate, 'receiver_bytes': receiver['bytes'], 'measured_seconds': receiver['seconds'],
            'sender_retransmits': retransmits,
            'iperf_cpu_percent': iperf['end'].get('cpu_utilization_percent', {})}


def client_runtime(source):
    path = '/opt/interconnect-bandwidth/client.py'
    return ("import sys; sys.path.insert(0, '/opt/interconnect-bandwidth'); "
            + 'exec(compile(' + repr(source) + ', ' + repr(path) + ", 'exec'), "
            + "{'__name__': '__main__', '__file__': " + repr(path) + '})')


def sample_stage(pair, config, env, streams, seconds, reverse, cancel, client_source, target_mbps=None, pair_count=1):
    oci, aws = ssh_commands(config, pair)
    sample_command = ['timeout', str(seconds + 30), 'python3', '/opt/interconnect-bandwidth/sample.py',
                      '--peer', pair['oci_private_ip'], '--expected-source', pair['aws_private_ip'], '--seconds', str(seconds + 7)]
    client_command = ['timeout', '-s', 'TERM', str(seconds + 35), 'python3', '-c', client_runtime(client_source),
                      '--server', pair['aws_private_ip'], '--expected-source', pair['oci_private_ip'],
                      '--streams', str(streams), '--seconds', str(seconds)] + (['--reverse'] if reverse else [])
    bitrate = pacing_bps(target_mbps, streams, pair_count)
    if bitrate is not None:
        client_command += ['--bitrate-bps', str(bitrate)]
    # The two host samplers have timestamped observations; SSH startup is not assumed simultaneous.
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        sampler = pool.submit(remote, aws, sample_command, env, seconds + 50, cancel)
        try:
            result = json.loads(remote(oci, client_command, env, seconds + 50, cancel))
            result['aws_host'] = json.loads(sampler.result())
        except BaseException:
            cancel.set()
            raise
    result.update(pair=pair['pair'], streams=streams, direction='reverse' if reverse else 'forward')
    result['pacing'] = {'target_total_mbps': target_mbps, 'per_stream_bps': bitrate,
                        'effective_total_target_mbps': bitrate * streams * pair_count / 1_000_000 if bitrate is not None else None}
    result['summary'] = summarize_stage(result)
    return result


def write_summary(folder, manifest, save_manifest=True):
    rows = [dict(pair=x['pair'], direction=x['direction'], streams=x['streams'],
                 target_total_mbps=x.get('pacing', {}).get('target_total_mbps'),
                 per_stream_bps=x.get('pacing', {}).get('per_stream_bps'), **x['summary']) for x in manifest['stages']]
    with (folder / 'summary.csv').open('w', newline='') as file:
        columns = ['pair', 'direction', 'streams', 'target_total_mbps', 'per_stream_bps', 'receiver_mbps', 'receiver_bytes', 'measured_seconds', 'sender_retransmits']
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction='ignore'); writer.writeheader(); writer.writerows(rows)
    grouped = {}
    retransmits = {}
    for row in rows:
        key = (row['direction'], row['streams'], row['target_total_mbps'])
        grouped[key] = grouped.get(key, 0) + row['receiver_mbps']
        retransmits.setdefault(key, []).append(row.get('sender_retransmits'))
    body = ['<!doctype html><html><meta charset="utf-8"><title>Interconnect bandwidth</title><style>body{font:16px system-ui;max-width:1000px;margin:40px auto;padding:0 20px;color:#213547}td,th{padding:8px;text-align:left}table{border-collapse:collapse;width:100%}tr{border-bottom:1px solid #ddd}.bar{background:#007f86;height:20px;border-radius:3px}small{color:#52616b}</style>',
            '<h1>Interconnect bandwidth run</h1><p>Status: ' + html.escape(manifest['status']) + '</p>',
            '<p>' + html.escape('; '.join(manifest.get('errors', []))) + '</p>',
            '<p>Receiver payload throughput. Streams are per pair; target and measured aggregate rates cover all selected pairs. Targets pace payload, not link overhead. Shared cloud metrics can include other traffic. No zero-filling of missing metrics.</p>',
            '<table><tr><th>Direction</th><th>Streams / pair</th><th>Aggregate target Mbps</th><th>Aggregate receiver Mbps</th><th>Sender retransmits</th><th>Scale</th></tr>']
    scale = max([500] + list(grouped.values()))
    for (direction, streams, target), rate in sorted(grouped.items(), key=lambda x: (x[0][0], x[0][1], x[0][2] or 0)):
        target_label = str(target) if target is not None else 'Unpaced'
        values = retransmits[(direction, streams, target)]
        count = f'{sum(values):,}' if all(isinstance(x, int) and not isinstance(x, bool) for x in values) else 'Unknown'
        body.append(f'<tr><td>{direction}</td><td>{streams}</td><td>{target_label}</td><td>{rate:.2f}</td><td>{count}</td><td style="width:30%"><div class="bar" style="width:{100*rate/scale:.2f}%"></div></td></tr>')
    body += ['</table><p>Sender retransmits are counts, not packet-loss percentages. Counts are summed across completed pairs for the row; any unavailable count is shown as Unknown.</p><p><small>See manifest.json, individual stage JSON, summary.csv and cloud-metrics.json for timestamps, CPU/interface samples, errors and raw evidence. Cloud charts have publication/aggregation delay.</small></p></html>']
    (folder / 'report.html').write_text('\n'.join(body))
    if save_manifest:
        (folder / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')


def oci_metric_read(command, env):
    """Retry transient metric failures and retain safe service codes, not raw errors."""
    for attempt in range(3):
        try:
            response = subprocess.run(command, env=env, capture_output=True, text=True, timeout=45)
        except subprocess.TimeoutExpired:
            if attempt < 2:
                time.sleep(attempt + 1)
                continue
            raise n.Stop('OCI monitoring read timed out after three attempts.') from None
        if not response.returncode:
            try:
                return json.loads(response.stdout)
            except ValueError:
                raise n.Stop('OCI monitoring returned malformed JSON.') from None
        error = response.stderr
        try:
            data = json.loads(error[error.index('{'):error.rindex('}') + 1])
        except ValueError:
            data = {}
        status = data.get('status')
        code = str(data.get('code', 'CLI_OR_AUTH_ERROR'))
        if not code.replace('_', '').isalnum() or len(code) > 80:
            code = 'UNKNOWN'
        if status in (429, 500, 502, 503, 504) and attempt < 2:
            time.sleep(attempt + 1)
            continue
        safe_status = str(status) if isinstance(status, int) else 'unknown'
        raise n.Stop(f'OCI monitoring {code} (HTTP {safe_status}); query unavailable, not zero traffic.')


def collect_metrics(folder, manifest, env, aws, oci):
    start = dt.datetime.fromisoformat(manifest['started_utc']) - dt.timedelta(seconds=60)
    finish = dt.datetime.fromisoformat(manifest['finished_utc']) + dt.timedelta(seconds=120)
    end = min(finish, dt.datetime.now(UTC))
    result = {'queried_utc': dt.datetime.now(UTC).isoformat(), 'start': start.isoformat(), 'end': end.isoformat(),
              'note': 'Cloud metrics can be delayed/denied/unsupported. Empty data is not zero traffic. OCI flow-log delivery is independent.', 'queries': []}
    queries = []
    for p in manifest['pairs']:
        for name, stat in (('NetworkIn', 'Sum'), ('NetworkOut', 'Sum'), ('CPUUtilization', 'Average')):
            queries.append({'Id': 'p' + str(p['pair']) + name.lower(), 'MetricStat': {'Metric': {'Namespace': 'AWS/EC2', 'MetricName': name,
                            'Dimensions': [{'Name': 'InstanceId', 'Value': p['aws_instance_id']}]}, 'Period': 60, 'Stat': stat}})
    net = manifest['network']
    for i, name in enumerate(('ConnectionBpsIngress', 'ConnectionBpsEgress', 'ConnectionUtilizationIngress', 'ConnectionUtilizationEgress')):
        queries.append({'Id': 'c' + str(i), 'MetricStat': {'Metric': {'Namespace': 'AWS/Interconnect', 'MetricName': name,
                        'Dimensions': [{'Name': 'InterconnectId', 'Value': net['aws_interconnect_id']}]}, 'Period': 60, 'Stat': 'Average'}})
    def call(label, command):
        try:
            data = n.run(command, env, json_result=True) if label == 'aws' else oci_metric_read(command, env)
            if label == 'aws':
                present = any(x.get('Values') for x in data.get('MetricDataResults', []))
                incomplete = any(x.get('StatusCode') != 'Complete' for x in data.get('MetricDataResults', []))
                status = 'PARTIAL' if incomplete or data.get('NextToken') else ('DATA' if present else 'NO_DATA_YET')
            else:
                status = 'DATA' if any(x.get('aggregated-datapoints') for x in data.get('data', [])) else 'NO_DATA_YET'
            return {'label': label, 'status': status, 'response': data}
        except (n.Stop, OSError) as exc:
            return {'label': label, 'status': 'UNAVAILABLE_OR_DENIED', 'message': str(exc)}
    work = [('aws', aws + ['cloudwatch', 'get-metric-data', '--start-time', start.isoformat(), '--end-time', end.isoformat(),
                          '--metric-data-queries', json.dumps(queries)])]
    for p in manifest['pairs']:
        for metric in ('VnicFromNetworkBytes', 'VnicToNetworkBytes', 'VnicIngressDropsSecurityList', 'VnicEgressDropsSecurityList'):
            query = f'{metric}[1m]{{resourceId = "{p["oci_vnic_id"]}"}}.sum()'
            work.append((f'oci_pair_{p["pair"]}_{metric}', oci + ['monitoring', 'metric-data', 'summarize-metrics-data', '--compartment-id',
                        net['oci_compartment_ocid'], '--namespace', 'oci_vcn', '--query-text', query, '--start-time', start.isoformat(), '--end-time', end.isoformat()]))
    for metric in ('BitRateSent', 'BitRateReceived', 'ConnectionState', 'PacketsError', 'PacketsDiscarded'):
        query = f'{metric}[1m]{{resourceId = "{net["oci_virtual_circuit_id"]}"}}.' + ('mean()' if metric.startswith('BitRate') or metric == 'ConnectionState' else 'sum()')
        work.append(('oci_circuit_' + metric, oci + ['monitoring', 'metric-data', 'summarize-metrics-data', '--compartment-id', net['oci_compartment_ocid'],
                    '--namespace', 'oci_fastconnect', '--query-text', query, '--start-time', start.isoformat(), '--end-time', end.isoformat()]))
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        result['queries'] = list(pool.map(lambda item: call(*item), work))
    (folder / 'cloud-metrics.json').write_text(json.dumps(result, indent=2) + '\n')
    print('Cloud metric query states:', {x['label']: x['status'] for x in result['queries']}, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--show-login', action='store_true')
    modes.add_argument('--check-bootstrap', action='store_true')
    modes.add_argument('--show-consoles', action='store_true')
    modes.add_argument('--collect-metrics', type=Path, help='Re-read delayed metrics for a saved run directory; no test traffic.')
    modes.add_argument('--render-report', type=Path, help='Regenerate HTML/CSV from a completed saved manifest; local only, no test traffic or cloud calls.')
    parser.add_argument('--streams', type=stream_profile, default=stream_profile('1,2,4,8,16'))
    parser.add_argument('--target-mbps', type=target_profile, help='Aggregate TCP pacing targets across ALL selected pairs/streams, e.g. 400,480,600; omit for unlimited.')
    parser.add_argument('--seconds', type=int, default=60)
    parser.add_argument('--cooldown', type=int, default=10)
    parser.add_argument('--direction', choices=('forward', 'reverse', 'both'), default='both')
    parser.add_argument('--pair', type=int, help='Only this deployed pair; default tests all deployed pairs concurrently.')
    args = parser.parse_args()
    os.umask(0o077)
    def terminate(signum, frame):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, terminate)
    if args.render_report:
        folder = args.render_report.resolve()
        manifest = json.loads((folder / 'manifest.json').read_text())
        if manifest['status'] == 'RUNNING':
            raise n.Stop('Wait for this run to finish before regenerating its report.')
        write_summary(folder, manifest, save_manifest=False)
        print('Regenerated report:', folder / 'report.html')
        return 0
    if not 5 <= args.seconds <= 300 or not 0 <= args.cooldown <= 60:
        parser.error('Use 5–300 measured seconds and 0–60 cooldown seconds.')
    directions = [False, True] if args.direction == 'both' else [args.direction == 'reverse']
    profiles = [(streams, target) for target in (args.target_mbps or [None]) for streams in args.streams]
    if len(directions) * len(profiles) * (args.seconds + 50 + args.cooldown) > 3600:
        parser.error('Profile exceeds the one-hour maximum run budget.')
    config = smoke.config()
    if args.collect_metrics:
        folder = args.collect_metrics.resolve()
        manifest = json.loads((folder / 'manifest.json').read_text())
        v, env, aws, oci = n.load_configuration()
        b.target_identity(v, env, aws, oci)
        smoke.require_ready(manifest['network'], v)
        collect_metrics(folder, manifest, env, aws, oci)
        return 0
    out = b.outputs()
    pairs = [p for p in out['pairs'] if args.pair is None or p['pair'] == args.pair]
    if not pairs:
        raise n.Stop('Requested deployed pair does not exist.')
    if args.show_login:
        for p in pairs:
            oci, aws = ssh_commands(config, p, interactive=True)
            print(f'Pair {p["pair"]}: verify OCI host first, then AWS host through it. Both keys stay local.')
            print(shlex.join(oci)); print(shlex.join(aws))
        return 0
    if args.show_consoles:
        print('AWS dashboard:', out['dashboard_url'])
        for p in pairs:
            print(f'OCI pair {p["pair"]}: Compute -> instance {p["oci_instance_id"]} -> Attached VNICs -> {p["oci_vnic_id"]} -> Metrics.')
        print('OCI FastConnect -> shared circuit -> Metrics; use one-minute intervals and auto-refresh. See docs/RUNBOOK.md.')
        return 0
    with measurement_lock(benchmark=not args.check_bootstrap):
        v, env, aws, oci = n.load_configuration()
        b.target_identity(v, env, aws, oci)
        values = json.loads((b.STATE / 'inputs.json').read_text())
        net = json.loads((n.STATE / 'terraform.tfstate').read_text())['outputs']['network']['value']
        if any(net.get(k) != values['network'].get(k) for k in ('aws_vpc_id', 'oci_vcn_id', 'aws_interconnect_id', 'oci_virtual_circuit_id')):
            raise n.Stop('Shared network IDs changed after bandwidth provisioning; reconcile before testing.')
        b.require_live_net(net, v, env, aws, oci)
        check_bootstrap(config, pairs, env)
        if args.check_bootstrap:
            return 0
        folder = Path(tempfile.mkdtemp(prefix=dt.datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ-bandwidth-run-'), dir=b.ROOT / 'artifacts'))
        client_source = (b.ROOT / 'app/bandwidth/client.py').read_text()
        manifest = {'status': 'RUNNING', 'started_utc': dt.datetime.now(UTC).isoformat(), 'network': net,
                    'test_client_sha256': hashlib.sha256(client_source.encode()).hexdigest(),
                    'monitoring': out.get('monitoring'), 'pairs': pairs, 'streams': args.streams, 'seconds_per_stage': args.seconds, 'warmup_seconds': 5,
                    'target_mbps': args.target_mbps, 'pacing_scope': 'Aggregate payload target divided across all selected pairs and streams; not a physical link cap.',
                    'cooldown_seconds': args.cooldown, 'stages': [], 'sizing': {k: values[k] for k in ('aws_ami_id', 'aws_instance_type', 'oci_ocpus', 'oci_memory_gbs', 'oci_image_id')},
                    'smoke_resources_present': bool(smoke.owned()), 'errors': []}
        write_summary(folder, manifest)
        cancel = threading.Event()
        result_code = 0
        print('Saving run:', folder, flush=True)
        try:
            for reverse in directions:
                for streams, target in profiles:
                    pacing = f'; aggregate target {target} Mbps ({pacing_bps(target, streams, len(pairs))} bps/stream)' if target is not None else '; unpaced TCP'
                    print(f'{dt.datetime.now(UTC).isoformat()} {"AWS -> OCI (Egress)" if reverse else "OCI -> AWS (Ingress)"}: '
                          f'{streams} streams/pair x {len(pairs)} pair(s), {args.seconds}s + 5s warmup{pacing}.', flush=True)
                    with concurrent.futures.ThreadPoolExecutor(max_workers=len(pairs)) as pool:
                        futures = [pool.submit(sample_stage, p, config, env, streams, args.seconds, reverse, cancel, client_source, target, len(pairs)) for p in pairs]
                        try:
                            for future in concurrent.futures.as_completed(futures):
                                stage = future.result()
                                suffix = f'-rate{target}M' if target is not None else ''
                                name = f'pair-{stage["pair"]}-{stage["direction"]}-p{streams}{suffix}.json'
                                (folder / name).write_text(json.dumps(stage, indent=2) + '\n')
                                manifest['stages'].append(stage)
                                print(f'  Pair {stage["pair"]}: receiver {stage["summary"]["receiver_mbps"]:.2f} Mbps; '
                                      f'retransmits {stage["summary"]["sender_retransmits"]}', flush=True)
                                write_summary(folder, manifest)
                        except BaseException:
                            cancel.set()
                            raise
                    if args.cooldown:
                        time.sleep(args.cooldown)
            manifest['status'] = 'COMPLETED'
        except (KeyboardInterrupt, n.Stop, OSError, ValueError, KeyError) as exc:
            cancel.set()
            manifest['status'] = 'INTERRUPTED' if isinstance(exc, KeyboardInterrupt) else 'FAILED'
            manifest['errors'].append(str(exc) if isinstance(exc, n.Stop) else type(exc).__name__)
            result_code = 130 if isinstance(exc, KeyboardInterrupt) else 8
        finally:
            cancel.set()
            manifest['finished_utc'] = dt.datetime.now(UTC).isoformat()
            write_summary(folder, manifest)
        if manifest['status'] != 'INTERRUPTED':
            collect_metrics(folder, manifest, env, aws, oci)
        print(manifest['status'], 'Report:', folder / 'report.html', flush=True)
        print('Refresh delayed metrics: ./scripts/32_test_bandwidth.sh --collect-metrics ' + str(folder))
        return result_code


def entry():
    try:
        return main()
    except KeyboardInterrupt:
        return 130
    except (n.Stop, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print('STOP:', str(exc) if isinstance(exc, n.Stop) else 'Bandwidth configuration/SSH/result unavailable; no credentials sent.', file=sys.stderr)
        return 8


if __name__ == '__main__':
    sys.exit(entry())
