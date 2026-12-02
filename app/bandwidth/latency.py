"""Bounded Linux ICMP RTT probe, executed in memory through SSH."""
import argparse
import datetime as dt
import json
import os
import re
import subprocess

from sample import route


def parse_ping(text):
    packets = re.search(r'(\d+) packets transmitted, (\d+) (?:packets )?received,.*?([\d.]+)% packet loss', text)
    if not packets:
        raise ValueError('No ping packet summary received')
    sent, received = map(int, packets.group(1, 2))
    result = {'transmitted': sent, 'received': received, 'loss_percent': float(packets[3]),
              'min_ms': None, 'avg_ms': None, 'max_ms': None, 'mdev_ms': None}
    timing = re.search(r'(?:rtt|round-trip) min/avg/max/(?:mdev|stddev) = ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms', text)
    if received:
        if not timing:
            raise ValueError('Replies received without a valid RTT summary')
        result.update(zip(('min_ms', 'avg_ms', 'max_ms', 'mdev_ms'), map(float, timing.groups())))
    return result


def ping_command(peer, source, count):
    if not 1 <= count <= 300:
        raise ValueError('Probe count must be 1–300')
    return ['ping', '-4', '-n', '-D', '-I', source, '-c', str(count), '-i', '1', '-W', '2', '-w', str(count + 10), peer]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--peer', required=True)
    parser.add_argument('--expected-source', required=True)
    parser.add_argument('--count', type=int, default=60)
    args = parser.parse_args()
    interface = route(args.peer, args.expected_source)
    command = ping_command(args.peer, args.expected_source, args.count)
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    process = subprocess.run(command, capture_output=True, text=True, timeout=args.count + 15,
                             env=dict(os.environ, LC_ALL='C'))
    result = {'started_utc': started, 'finished_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
              'source': args.expected_source, 'peer': args.peer, 'interface': interface,
              'command': command, 'exit_code': process.returncode, 'stdout': process.stdout, 'stderr': process.stderr}
    if process.returncode not in (0, 1):
        result['error'] = 'Ping failed to execute successfully'
    else:
        result['summary'] = parse_ping(process.stdout)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
