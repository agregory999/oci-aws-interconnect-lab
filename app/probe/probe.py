"""Invoke only an approved private Lambda endpoint, using stdin session credentials."""
import argparse
import base64
import hashlib
import ipaddress
import json
import os
import re
import secrets
import socket
import sys


def validate_endpoint(host, expected_ips):
    if not re.fullmatch(r'vpce-[a-z0-9-]+\.lambda\.us-east-1\.vpce\.amazonaws\.com', host):
        raise ValueError('Expected a regional Lambda endpoint-specific hostname')
    expected = {str(ipaddress.ip_address(x)) for x in expected_ips}
    resolved = {x[4][0] for x in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    if not resolved or not resolved <= expected or not all(ipaddress.ip_address(x).is_private for x in resolved):
        raise ValueError('Endpoint DNS does not match the approved private ENI addresses')
    return sorted(resolved)


def main():
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hostname', required=True)
    parser.add_argument('--expected-ip', action='append', required=True)
    parser.add_argument('--function-arn', required=True)
    parser.add_argument('--count', type=int, default=10)
    parser.add_argument('--payload-bytes', type=int, default=1024)
    args = parser.parse_args()
    try:
        if not 1 <= args.count <= 100 or not 1 <= args.payload_bytes <= 65536:
            raise ValueError('Test size out of range')
        addresses = validate_endpoint(args.hostname, args.expected_ip)
        credentials = json.loads(sys.stdin.read(32768))
        if any(not credentials.get(k) for k in ('AccessKeyId', 'SecretAccessKey', 'SessionToken')):
            raise ValueError('Temporary session credentials are required on stdin')
        session = boto3.Session(aws_access_key_id=credentials['AccessKeyId'],
                                aws_secret_access_key=credentials['SecretAccessKey'],
                                aws_session_token=credentials['SessionToken'], region_name='us-east-1')
        client = session.client('lambda', endpoint_url='https://' + args.hostname,
                                config=Config(connect_timeout=5, read_timeout=15, proxies={},
                                              retries={'total_max_attempts': 2, 'mode': 'standard'}))
        results = []
        for _ in range(args.count):
            payload = os.urandom(args.payload_bytes)
            event = {'nonce': secrets.token_hex(16), 'payload_b64': base64.b64encode(payload).decode()}
            response = client.invoke(FunctionName=args.function_arn, InvocationType='RequestResponse', Payload=json.dumps(event).encode())
            with response['Payload'] as stream:
                echoed = json.loads(stream.read(131072))
            if (response['StatusCode'] != 200 or response.get('FunctionError') or
                    any(echoed.get(k) != v for k, v in event.items()) or
                    echoed.get('sha256') != hashlib.sha256(payload).hexdigest() or
                    echoed.get('function_arn') != args.function_arn):
                raise ValueError('Invocation response did not match the expected echo')
            results.append({'nonce': event['nonce'], 'sha256': echoed['sha256'], 'request_id': echoed['request_id']})
        print(json.dumps({'status': 'ECHO_VERIFIED', 'resolved_private_ips': addresses, 'results': results,
                          'flow_log_path_evidence': 'NOT_COLLECTED'}))
        return 0
    except (ValueError, KeyError, OSError, BotoCoreError, ClientError) as exc:
        # Never emit SDK errors, response bodies, or signing/session material.
        print(json.dumps({'status': 'FAILED', 'category': type(exc).__name__}), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
