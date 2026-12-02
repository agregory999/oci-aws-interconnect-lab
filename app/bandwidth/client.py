"""Run one bounded private iperf3 stage and collect OCI host samples."""
import argparse
import datetime as dt
import json
import os
import signal
import threading
from pathlib import Path
import subprocess
import sys
import tempfile

from sample import route


def watch_disconnect(fd, disconnected, get_client):
    # A daemon must not hold Python's buffered stdin lock during interpreter exit.
    if os.read(fd, 1) == b'':
        disconnected.set()
        client = get_client()
        if client is not None and client.poll() is None:
            client.kill()


def iperf_command(server, streams, seconds, reverse=False, bitrate_bps=None):
    command = ['iperf3', '-c', server, '-p', '5201', '-P', str(streams), '-t', str(seconds),
               '-O', '5', '-J', '-i', '1', '--connect-timeout', '5000', '--get-server-output']
    if bitrate_bps is not None:
        if not 1 <= bitrate_bps <= 1_000_000_000:
            raise ValueError('Per-stream pacing is outside bounds')
        command += ['-b', str(bitrate_bps)]
    if reverse:
        command += ['-R']
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server', required=True)
    parser.add_argument('--expected-source', required=True)
    parser.add_argument('--streams', type=int, required=True)
    parser.add_argument('--seconds', type=int, required=True)
    parser.add_argument('--reverse', action='store_true')
    parser.add_argument('--bitrate-bps', type=int, help='Positive per-stream TCP pacing rate; absent means unlimited.')
    args = parser.parse_args()
    if not 1 <= args.streams <= 16 or not 5 <= args.seconds <= 300:
        parser.error('Stage bounds: 1–16 streams, 5–300 seconds')
    route(args.server, args.expected_source)
    command = iperf_command(args.server, args.streams, args.seconds, args.reverse, args.bitrate_bps)
    sampler = None
    client = None
    disconnected = threading.Event()
    def stop_signal(signum, frame):
        raise KeyboardInterrupt()
    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(signum, stop_signal)
    threading.Thread(target=watch_disconnect, args=(sys.stdin.fileno(), disconnected, lambda: client), daemon=True).start()
    with tempfile.TemporaryFile(mode='w+') as samples:
        try:
            started = dt.datetime.now(dt.timezone.utc).isoformat()
            sampler = subprocess.Popen(['python3', str(Path(__file__).with_name('sample.py')), '--peer', args.server,
                                        '--expected-source', args.expected_source, '--seconds', str(args.seconds + 5)], stdout=samples)
            client = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if disconnected.is_set():
                client.kill()
            stdout, _ = client.communicate(timeout=args.seconds + 30)
            finished = dt.datetime.now(dt.timezone.utc).isoformat()
            data = json.loads(stdout)
            if client.returncode or data.get('error'):
                raise ValueError('iperf3 stage failed')
            sampler.wait(timeout=15)
            if sampler.returncode:
                raise ValueError('Host sampler failed')
            samples.seek(0)
            print(json.dumps({'started_utc': started, 'finished_utc': finished, 'iperf': data, 'oci_host': json.load(samples)}))
        finally:
            if client and client.poll() is None:
                client.kill()
                client.wait()
            if sampler and sampler.poll() is None:
                sampler.kill()
                sampler.wait()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError, KeyboardInterrupt):
        print('Bounded iperf3 stage failed; verify private routing/bootstrap/receiver.', file=sys.stderr)
        sys.exit(1)
