"""Echo a nonce and base64 payload without logging input or credentials."""
import base64
import hashlib


def handler(event, context):
    payload = base64.b64decode(event['payload_b64'], validate=True)
    if len(payload) > 65536 or not isinstance(event['nonce'], str) or len(event['nonce']) > 128:
        raise ValueError('Invalid test payload')
    return {'nonce': event['nonce'], 'payload_b64': event['payload_b64'],
            'sha256': hashlib.sha256(payload).hexdigest(),
            'function_arn': context.invoked_function_arn, 'request_id': context.aws_request_id}
