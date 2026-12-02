#!/usr/bin/env python3
"""Fresh lmcode JSON templates and signed wire calls; lmaws SDK checks require the current host protocol.

Uses botocore (Apache-2.0), already installed with the pinned AWS CLI in CI.
All files, credentials, endpoints and server state are isolated per invocation.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials

ROOT = Path(__file__).resolve().parents[1]
COMMAND = sys.argv[1:] or [str(ROOT / 'dist/awssim')]
COMMAND[0] = str(Path(COMMAND[0]).resolve())
ENGINE = os.environ.get('LMSCRIPT_BIN') or shutil.which('lmscript')
CLIENT = os.environ.get('LMAWS_BINARY')
assert ENGINE and CLIENT, 'Set LMSCRIPT_BIN and LMAWS_BINARY (see README)'
LMAWS_SCHEMA_PROBE = subprocess.run([CLIENT, '--lmcode-schema', '--json'], capture_output=True, text=True, timeout=30)
LMAWS_LMCODE_AVAILABLE = LMAWS_SCHEMA_PROBE.returncode == 0
if not LMAWS_LMCODE_AVAILABLE:
    print('SKIP lmaws SDK lmcode invocation: pinned host does not expose the current --lmcode-schema discovery surface')
ENV = {k: v for k, v in os.environ.items()
       if not k.startswith(('AWS_', 'FLOCI_', 'QUARKUS_', 'SIM_', 'LMAWS_')) and 'proxy' not in k.lower()}
ENV.update(AWS_ACCESS_KEY_ID='test', AWS_SECRET_ACCESS_KEY='test', AWS_REGION='us-east-1',
           AWS_DEFAULT_REGION='us-east-1', AWS_EC2_METADATA_DISABLED='true',
           AWS_CONFIG_FILE=os.devnull, AWS_SHARED_CREDENTIALS_FILE=os.devnull,
           CI='true', LMAWS_LIVE='1')
checks = []
EXPECTED = 'hello "quoted" 雪 \\ path ${opaque}'
# The intentional literal marker is allowed only at these exact value paths.
HOSTILE_FIELDS = {
    'send': {('MessageBody',): EXPECTED, ('MessageAttributes', 'note', 'StringValue'): 'context: ' + EXPECTED},
    'sdk': {('body',): EXPECTED},
    'ddb-put': {('Item', 'body', 'S'): EXPECTED},
}
def validate_payload(name, value, path=()):
    if isinstance(value, dict):
        for key, child in value.items():
            assert '${' not in key, (name, path, key)
            validate_payload(name, child, path + (key,))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            validate_payload(name, child, path + (index,))
    elif isinstance(value, str):
        expected = HOSTILE_FIELDS.get(name, {}).get(path)
        if expected is not None:
            assert value == expected, (name, path, value)
        else:
            assert '${' not in value, (name, path, value)

with tempfile.TemporaryDirectory(prefix='awssim-templates-') as tmp:
    for mode in ('open', 'enforce'):
        folder = Path(tmp) / mode
        folder.mkdir()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        endpoint = f'http://127.0.0.1:{port}'
        env = {**ENV, 'LMAWS_ENDPOINT': endpoint, 'LMAWS_LEDGER_DIR': str(folder / 'ledgers'),
               'FLOCI_DOCKER_DOCKER_HOST': 'unix://' + str(folder / 'missing.sock')}
        def run(args, run_env=None):
            result = subprocess.run(args, cwd=folder, env=env if run_env is None else run_env,
                                    capture_output=True, text=True, timeout=120)
            assert result.returncode == 0, (args, result.stdout, result.stderr)
            return result.stdout
        run([ENGINE, str(ROOT / 'examples/templates.lms'), endpoint])
        payload = lambda name: json.loads((folder / (name + '.json')).read_text())
        assert isinstance(payload('receive')['MaxNumberOfMessages'], int)
        expected = EXPECTED
        for file in folder.glob('*.json'):
            validate_payload(file.stem, json.loads(file.read_text()))
        checks.append(mode + ': all generated payloads reject unresolved placeholders (literal fixture allowlist)')
        assert payload('send')['MessageBody'] == expected
        if LMAWS_LMCODE_AVAILABLE:
            (folder / 'schema.json').write_text(LMAWS_SCHEMA_PROBE.stdout)
            shutil.copyfile(ROOT / 'examples/templates-client.lms', folder / 'client.lms')
        with (folder / 'server.log').open('w+') as log:
            server = subprocess.Popen(COMMAND + ['serve', '--port', str(port), '--auth', mode,
                                      '--auth-config', str(folder / 'auth.json')],
                                      env=env, cwd=folder, stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 120
                while True:
                    assert server.poll() is None, 'server exited'
                    try:
                        with urllib.request.urlopen(endpoint + '/_floci/health', timeout=1): break
                    except OSError: pass
                    assert time.monotonic() < deadline, 'readiness timeout'
                    time.sleep(.2)
                def request(service, method, path='/', body=b'', target=None, tamper=False):
                    headers = {}
                    if target:
                        headers = {'Content-Type': 'application/x-amz-json-1.0', 'X-Amz-Target': ('AmazonSQS.' if service == 'sqs' else 'DynamoDB_20120810.') + target}
                    req = AWSRequest(method=method, url=endpoint + path, data=body, headers=headers)
                    signing = payload('signing')
                    SigV4Auth(Credentials(signing['accessKeyId'], signing['secretAccessKey']), service, signing['region']).add_auth(req)
                    if tamper:
                        authorization = req.headers['Authorization']
                        # Flip exactly one signature bit, retaining a well-formed SigV4 header.
                        req.headers.replace_header('Authorization', authorization[:-1] + format(int(authorization[-1], 16) ^ 1, 'x'))
                    wire = urllib.request.Request(req.url, data=body, method=method, headers=dict(req.headers))
                    try:
                        with urllib.request.urlopen(wire, timeout=20) as res: return res.status, res.read()
                    except urllib.error.HTTPError as res: return res.code, res.read()
                def sqs(action, file):
                    status, body = request('sqs', 'POST', body=(folder / file).read_bytes(), target=action)
                    return status, json.loads(body) if body else {}
                status, result = sqs('CreateQueue', 'create.json')
                assert status == 200 and result['QueueUrl'] == payload('send')['QueueUrl'], (status, result)
                status, result = sqs('SendMessage', 'send.json')
                assert status == 200 and result['MessageId'], (status, result)
                status, result = sqs('ReceiveMessage', 'receive.json')
                assert status == 200, (status, result)
                message = result['Messages'][0]
                assert message['Body'] == expected
                assert message['MessageAttributes']['note']['StringValue'] == 'context: ' + expected
                status, result = sqs('DeleteQueue', 'delete.json')
                if mode == 'open': assert status == 200, (status, result)
                else:
                    assert status == 403 and result['__type'] == 'AccessDeniedException', (status, result)
                    assert result['message'] == 'Access denied by policy'
                checks.append(mode + ': four SQS template requests, typed count, attributes and policy')
                # S3 content validation must run even if the optional SDK host is old.
                bucket_path = '/lmaws-templates-wire'
                status, body = request('s3', 'PUT', bucket_path)
                assert status == 200, (status, body)
                raw = payload('sdk')['body'].encode('utf-8')
                status, body = request('s3', 'PUT', bucket_path + '/quoted.txt', body=raw)
                assert status == 200, (status, body)
                status, body = request('s3', 'GET', bucket_path + '/quoted.txt')
                assert status == 200 and body == raw, (status, body)
                for path in (bucket_path + '/quoted.txt', bucket_path):
                    status, body = request('s3', 'DELETE', path)
                    assert status in (200, 204), (status, body)
                status, body = request('s3', 'GET', bucket_path + '/quoted.txt')
                assert status == 404 and ET.fromstring(body).findtext('Code') == 'NoSuchBucket', (status, body)
                checks.append(mode + ': S3 hostile UTF-8 bytes round trip and cleanup')
                status, body = request('s3', 'PUT', '/outside-template-policy')
                if mode == 'enforce':
                    error = ET.fromstring(body)
                    assert status == 403 and error.findtext('Code') == 'AccessDenied', (status, body)
                    assert error.findtext('Message') == 'Access denied by policy'
                else:
                    assert status == 200, (status, body)
                    assert request('s3', 'DELETE', '/outside-template-policy')[0] == 204
                checks.append(mode + ': S3 vendor XML policy boundary')

                def ddb(action, file):
                    status, body = request('dynamodb', 'POST', body=(folder / file).read_bytes(), target=action)
                    return status, json.loads(body)
                status, result = ddb('CreateTable', 'ddb-create.json')
                assert status == 200 and result['TableDescription']['TableName'] == payload('ddb-create')['TableName'], (status, result)
                status, result = ddb('PutItem', 'ddb-put.json')
                assert status == 200, (status, result)
                status, result = ddb('GetItem', 'ddb-get.json')
                assert status == 200 and result['Item'] == payload('ddb-put')['Item'], (status, result)
                assert result['Item']['body']['S'].encode('utf-8') == expected.encode('utf-8')
                status, result = ddb('DeleteTable', 'ddb-delete.json')
                assert status == 200 and result['TableDescription']['TableName'] == payload('ddb-create')['TableName'], (status, result)
                checks.append(mode + ': DynamoDB templated create/put/get/delete, complete item and hostile byte equality')

                status, body = request('sqs', 'POST', body=(folder / 'create.json').read_bytes(), target='CreateQueue', tamper=True)
                result = json.loads(body)
                if mode == 'enforce':
                    assert status == 403 and result['__type'] == 'SignatureDoesNotMatch', (status, result)
                    assert result['message'] == 'Signature validation failed', result
                else:
                    assert status == 200 and result['QueueUrl'] == payload('send')['QueueUrl'], (status, result)
                checks.append(mode + ': one-bit SigV4 tampering JSON error/control')

                if LMAWS_LMCODE_AVAILABLE:
                    sdk_env = {**env, 'LMAWS_BINARY': CLIENT}
                    run([ENGINE, 'client.lms'], run_env=sdk_env)
                    objects = json.loads((folder / 'objects.json').read_text())
                    assert len(objects) == 1 and objects[0]['key'] == 'quoted.txt', objects
                    # S3's single-part ETag verifies the actual SDK-written bytes before cleanup.
                    assert objects[0]['etag'].strip('"') == hashlib.md5(expected.encode('utf-8')).hexdigest(), objects
                    status, body = request('s3', 'GET', '/lmaws-templates-object/quoted.txt')
                    assert status == 404, (status, body)
                    checks.append(mode + ': optional lmaws S3 content digest and cleanup')

                # The exact same CreateQueue payload succeeds under the original policy.
                status, result = sqs('CreateQueue', 'create.json')
                assert status == 200 and result['QueueUrl'] == payload('send')['QueueUrl'], (status, result)
                original_request = (folder / 'create.json').read_bytes()
                (folder / 'auth.json').write_bytes((folder / 'auth-rotated.json').read_bytes())
                # Configuration is loaded once: rewriting alone must not rotate live policy.
                assert sqs('CreateQueue', 'create.json')[0] == 200
                server.terminate()
                server.wait(timeout=20)
                server = subprocess.Popen(COMMAND + ['serve', '--port', str(port), '--auth', mode,
                                          '--auth-config', str(folder / 'auth.json')],
                                          env=env, cwd=folder, stdout=log, stderr=log)
                deadline = time.monotonic() + 120
                while True:
                    assert server.poll() is None, 'restarted server exited'
                    try:
                        with urllib.request.urlopen(endpoint + '/_floci/health', timeout=1): break
                    except OSError: pass
                    assert time.monotonic() < deadline, 'restart readiness timeout'
                    time.sleep(.2)
                assert (folder / 'create.json').read_bytes() == original_request
                status, result = sqs('CreateQueue', 'create.json')
                if mode == 'enforce':
                    assert status == 403 and result['__type'] == 'AccessDeniedException', (status, result)
                    assert result['message'] == 'Access denied by policy', result
                else:
                    assert status == 200 and result['QueueUrl'] == payload('send')['QueueUrl'], (status, result)
                checks.append(mode + ': policy rewrite/restart changes allow to deny only in enforce mode')
            except BaseException:
                log.flush()
                print((folder / 'server.log').read_text(errors='replace'), file=sys.stderr)
                raise
            finally:
                server.terminate()
                try: server.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    server.kill(); server.wait()
                    raise AssertionError('server shutdown timeout')
print(json.dumps({'ok': True, 'engine': ENGINE, 'check_count': len(checks), 'sdk_available': LMAWS_LMCODE_AVAILABLE, 'checks': checks}, indent=2))
