"""Bounded per-core CPU and private-interface counter sampling; standard library only."""
import argparse
import datetime as dt
import ipaddress
import json
from pathlib import Path
import subprocess
import time


def route(peer, expected_source=None):
    address = ipaddress.ip_address(peer)
    if address.version != 4 or not address.is_private:
        raise ValueError('A private IPv4 peer is required')
    result = json.loads(subprocess.check_output(['ip', '-j', 'route', 'get', str(address)], text=True, timeout=5))[0]
    if expected_source and result.get('prefsrc', result.get('src')) != expected_source:
        raise ValueError('Local route source does not match the expected private address')
    device = result['dev']
    if '/' in device or device in ('.', '..', 'lo'):
        raise ValueError('Unexpected test interface')
    return device


def cpu_ticks():
    return {parts[0]: [int(x) for x in parts[1:9]] for line in Path('/proc/stat').read_text().splitlines()
            if (parts := line.split()) and parts[0].startswith('cpu')}


def cpu_usage(before, after):
    values = {}
    for core, ticks in after.items():
        if core not in before:
            continue
        delta = [x - y for x, y in zip(ticks, before[core])]
        total = sum(delta)
        if total > 0:
            values[core] = 100 * (total - delta[3] - delta[4]) / total
    return values


def collect(peer, seconds, expected_source=None):
    interface = route(peer, expected_source)
    def counters():
        return {name: int((Path('/sys/class/net') / interface / 'statistics' / name).read_text())
                for name in ('rx_bytes', 'tx_bytes', 'rx_dropped', 'tx_dropped', 'rx_errors', 'tx_errors')}
    before = cpu_ticks()
    samples = [{'utc': dt.datetime.now(dt.timezone.utc).isoformat(), 'monotonic': time.monotonic(), 'network': counters()}]
    for _ in range(seconds):
        time.sleep(1)
        after = cpu_ticks()
        samples.append({'utc': dt.datetime.now(dt.timezone.utc).isoformat(), 'monotonic': time.monotonic(),
                        'cpu_percent': cpu_usage(before, after), 'network': counters()})
        before = after
    return {'interface': interface, 'peer': peer, 'samples': samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--peer', required=True)
    parser.add_argument('--expected-source', required=True)
    parser.add_argument('--seconds', required=True, type=int)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 400:
        parser.error('Sampling duration must be 1–400 seconds')
    print(json.dumps(collect(args.peer, args.seconds, args.expected_source)))


if __name__ == '__main__':
    main()
