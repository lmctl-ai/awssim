#!/usr/bin/env python3
"""Real SigV4 requests, IAM deny precedence, and lmaws failure propagation."""
import base64
import zlib
import datetime
import hashlib
import hmac
import json
import xml.etree.ElementTree as ET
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
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
COMMAND = [str(Path(a).resolve()) if Path(a).is_file() else a for a in (sys.argv[1:] or [str(ROOT / 'dist/awssim')])]
ENV = {k: v for k, v in os.environ.items() if not k.startswith(('AWS_', 'FLOCI_', 'QUARKUS_', 'SIM_')) and 'proxy' not in k.lower()}
ENV.update(AWS_ACCESS_KEY_ID='test', AWS_SECRET_ACCESS_KEY='test', AWS_DEFAULT_REGION='us-east-1',
           AWS_REGION='us-east-1', AWS_EC2_METADATA_DISABLED='true', AWS_CONFIG_FILE=os.devnull,
           AWS_SHARED_CREDENTIALS_FILE=os.devnull, AWS_PAGER='')
checks = []
with tempfile.TemporaryDirectory(prefix='awssim-auth-') as folder:
    folder = Path(folder)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    endpoint = f'http://127.0.0.1:{port}'
    ENV['FLOCI_DOCKER_DOCKER_HOST'] = 'unix:///awssim-auth-missing.sock' if os.name == 'nt' else 'unix://' + str(folder / 'missing.sock')
    policy = {'Statement': [
        {'Effect': 'Allow', 'Action': ['s3:Create*', 'dynamodb:Create*', 'sqs:Create*'],
         'Resource': ['arn:aws:s3:::awssim-*', 'arn:aws:dynamodb:*:000000000000:table/awssim-*', 'arn:aws:sqs:*:000000000000:awssim-*']},
        {'Effect': 'Deny', 'Action': '*:Create*', 'Resource': '*denied*'}]}
    config = {'credentials': [
        {'accessKeyId': 'test', 'secretAccessKey': 'test', 'policy': policy},
        {'accessKeyId': 'custom', 'secretAccessKey': 'unique-dummy-secret', 'policy': policy},
        {'accessKeyId': 'unrestricted', 'secretAccessKey': 'unrestricted-secret'},
        {'accessKeyId': 'empty', 'secretAccessKey': 'empty-secret', 'policy': {'Statement': []}}]}
    (folder / 'auth.json').write_text(json.dumps(config))
    bad = subprocess.run(COMMAND + ['serve', '--auth', 'enforce', '--auth-config', str(folder / 'missing.json')],
                         env=ENV, capture_output=True, text=True, timeout=30)
    assert bad.returncode == 2 and 'invalid or unreadable auth config' in bad.stdout
    with (folder / 'server.log').open('w+') as log:
        process = subprocess.Popen(COMMAND + ['serve', '--port', str(port), '--auth', 'enforce', '--auth-config', str(folder / 'auth.json')], env=ENV, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 120
            while True:
                assert process.poll() is None, 'server exited'
                try:
                    with urllib.request.urlopen(endpoint + '/_floci/health', timeout=1): break
                except OSError: pass
                assert time.monotonic() < deadline, 'readiness timeout'
                time.sleep(.2)
            def request(service, name, key='test', secret='test', signed=True, tamper=False, stale=False, scope_service=None, streaming=None, malformed=False, method_override=None, extra_headers=None, query="", wire_query=None, body_override=None, target_override=None, return_headers=False):
                method, path, body = ('PUT', '/' + name, b'') if service == 's3' else ('POST', '/', json.dumps(
                    {'QueueName': name} if service == 'sqs' else {'TableName': name, 'AttributeDefinitions': [{'AttributeName': 'pk', 'AttributeType': 'S'}],
                     'KeySchema': [{'AttributeName': 'pk', 'KeyType': 'HASH'}], 'BillingMode': 'PAY_PER_REQUEST'}, separators=(',', ':')).encode())
                if method_override: method = method_override
                if body_override is not None: body = body_override
                date = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1 if stale else 0)).strftime('%Y%m%dT%H%M%SZ')
                headers = {'host': f'127.0.0.1:{port}', 'x-amz-date': date, 'x-amz-content-sha256': hashlib.sha256(body).hexdigest()}
                if service != 's3':
                    headers['content-type'] = 'application/x-amz-json-1.0'
                    headers['x-amz-target'] = target_override or ('AmazonSQS.CreateQueue' if service == 'sqs' else 'DynamoDB_20120810.CreateTable')
                if extra_headers: headers.update(extra_headers)
                if streaming:
                    headers['x-amz-content-sha256'] = 'STREAMING-AWS4-HMAC-SHA256-PAYLOAD' + ('-TRAILER' if streaming == 'trailer' else '')
                    headers['content-encoding'] = 'aws-chunked'
                    headers['x-amz-decoded-content-length'] = '13'
                    if streaming == 'trailer': headers['x-amz-trailer'] = 'x-amz-checksum-crc32'
                names = ';'.join(sorted(headers))
                scope = f'{date[:8]}/us-east-1/{scope_service or service}/aws4_request'
                canonical_query = '&'.join(sorted(urllib.parse.quote(k, safe='-_.~') + '=' + urllib.parse.quote(v, safe='-_.~') for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True)))
                canonical = f'{method}\n{path}\n{canonical_query}\n' + ''.join(f'{k}:{headers[k]}\n' for k in sorted(headers)) + f'\n{names}\n{headers["x-amz-content-sha256"]}'
                signing = ('AWS4' + secret).encode()
                for part in scope.split('/'): signing = hmac.new(signing, part.encode(), hashlib.sha256).digest()
                signature = hmac.new(signing, f'AWS4-HMAC-SHA256\n{date}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}'.encode(), hashlib.sha256).hexdigest()
                if signed: headers['authorization'] = f'AWS4-HMAC-SHA256 Credential={key}/{scope}, SignedHeaders={names}, Signature={signature}'
                if malformed: headers['authorization'] = 'not-a-signature'
                if streaming:
                    previous = signature
                    chunks = []
                    data = b'chunk message'
                    for chunk in (data, b''):
                        string = f'AWS4-HMAC-SHA256-PAYLOAD\n{date}\n{scope}\n{previous}\n{hashlib.sha256(b"").hexdigest()}\n{hashlib.sha256(chunk).hexdigest()}'
                        previous = hmac.new(signing, string.encode(), hashlib.sha256).hexdigest()
                        chunks.append(f'{len(chunk):x};chunk-signature={previous}\r\n'.encode() + chunk + (b'\r\n' if chunk or streaming != 'trailer' else b''))
                    if streaming == 'trailer':
                        checksum = base64.b64encode(zlib.crc32(data).to_bytes(4, 'big')).decode()
                        trailer = f'x-amz-checksum-crc32:{checksum}\n'
                        string = f'AWS4-HMAC-SHA256-TRAILER\n{date}\n{scope}\n{previous}\n{hashlib.sha256(trailer.encode()).hexdigest()}'
                        trailer_signature = hmac.new(signing, string.encode(), hashlib.sha256).hexdigest()
                        chunks.append(trailer.replace('\n', '\r\n').encode() + f'x-amz-trailer-signature:{trailer_signature}\r\n\r\n'.encode())
                    body = b''.join(chunks)
                if tamper: body = body.replace(b'chunk message', b'chunk forgery') if streaming else body + b' '
                effective_query = query if wire_query is None else wire_query
                req = urllib.request.Request(endpoint + path + ('?' + effective_query if effective_query else ''), data=body if method != 'HEAD' else None, headers=headers, method=method)
                try:
                    with urllib.request.urlopen(req, timeout=20) as res:
                        return (res.status, res.read().decode(), dict(res.headers)) if return_headers else (res.status, res.read().decode())
                except urllib.error.HTTPError as res:
                    return (res.code, res.read().decode(), dict(res.headers)) if return_headers else (res.code, res.read().decode())
            def vendor_error(service, body):
                if service == 's3':
                    error = ET.fromstring(body)
                    return error.findtext('Code'), error.findtext('Message')
                error = json.loads(body)
                return error['__type'], error['message']

            for service in ('s3', 'dynamodb', 'sqs'):
                for label, kwargs in [('missing', {'signed': False}), ('unknown', {'key': 'unknown'}), ('malformed', {'malformed': True}),
                                      ('wrong-secret', {'secret': 'wrong-dummy-secret'}), ('tampered', {'tamper': True}),
                                      ('expired', {'stale': True}), ('scope', {'scope_service': 'iam'}),
                                      ('empty-policy', {'key': 'empty', 'secret': 'empty-secret'})]:
                    status, body = request(service, 'awssim-' + label, **kwargs)
                    assert status == 403, (service, label, status, body)
                    assert vendor_error(service, body)[0] in {'SignatureDoesNotMatch', 'InvalidAccessKeyId', 'UnrecognizedClientException', 'AccessDenied', 'AccessDeniedException'}, body
                    assert 'wrong-dummy-secret' not in body and 'empty-secret' not in body
                    checks.append(service + ':' + label)
                for name, expected in [('awssim-allowed', 200), ('awssim-denied', 403), ('outside-prefix', 403)]:
                    status, body = request(service, name)
                    assert status == expected, (service, name, status, body)
                    if expected == 403: assert vendor_error(service, body)[0] == ('AccessDenied' if service == 's3' else 'AccessDeniedException')
                    checks.append(service + ':' + name)
                status, body = request(service, 'awssim-custom', key='custom', secret='unique-dummy-secret')
                assert status == 200, (service, status, body)
                checks.append(service + ':configured-key')
            for mode in ('chunks', 'trailer'):
                for tamper in (False, True):
                    status, body = request('s3', 'awssim-allowed/' + mode, key='unrestricted', secret='unrestricted-secret', streaming=mode, tamper=tamper)
                    assert status == (403 if tamper else 200), (mode, tamper, status, body)
                    checks.append('S3 signed ' + mode + (' tampering rejected' if tamper else ' accepted'))
            for kwargs in ({'method_override': 'POST'}, {'extra_headers': {'x-amz-copy-source': '/awssim-allowed/chunks'}}):
                status, body = request('s3', 'awssim-allowed/unsupported', key='unrestricted', secret='unrestricted-secret', **kwargs)
                assert status == 403 and vendor_error('s3', body) == ('AccessDenied', 'Unsupported S3 operation in enforced mode'), (status, body)
                checks.append('S3 compound operation rejected')
            for service in ('dynamodb', 'sqs'):
                status, body = request(service, 'awssim-allowed', key='unrestricted', secret='unrestricted-secret', query='QueueUrl=spoofed')
                assert status == 403 and vendor_error(service, body) == ('AccessDenied', 'Unsupported JSON request route'), (service, status, body)
                checks.append(service + ': query/body resource confusion rejected')
            status, body = request('s3', 'awssim-allowed//ambiguous', key='unrestricted', secret='unrestricted-secret')
            assert status == 403 and vendor_error('s3', body) == ('AccessDenied', 'Unsupported S3 operation in enforced mode')
            checks.append('S3 ambiguous path rejected')
            # S3 SDK x-id query parameter compatibility + SigV4 canonical query verification + fail-closed unknown query params
            status, body = request('s3', 'awssim-allowed/xid-obj', key='unrestricted', secret='unrestricted-secret',
                                   query='x-id=PutObject', body_override=b'xid-payload', extra_headers={'x-amz-meta-build_id': '42'})
            assert status == 200, (status, body)
            status, body = request('s3', 'awssim-allowed/xid-obj', key='unrestricted', secret='unrestricted-secret',
                                   method_override='GET', query='x-id=GetObject')
            assert status == 200 and body == 'xid-payload', (status, body)
            status, body = request('s3', 'awssim-allowed', key='unrestricted', secret='unrestricted-secret',
                                   method_override='GET', query='location=&x-id=GetBucketLocation')
            assert status == 200 and 'LocationConstraint' in body, (status, body)
            status, body = request('s3', 'awssim-allowed', key='unrestricted', secret='unrestricted-secret',
                                   method_override='GET', query='list-type=2&fetch-owner=false&x-id=ListObjectsV2')
            assert status == 200 and 'xid-obj' in body, (status, body)
            status, body = request('s3', '', key='unrestricted', secret='unrestricted-secret',
                                   method_override='GET', query='x-id=ListBuckets')
            assert status == 200 and 'ListAllMyBucketsResult' in body, (status, body)
            status, body = request('s3', 'awssim-allowed/xid-obj', key='unrestricted', secret='unrestricted-secret',
                                   method_override='DELETE', query='x-id=DeleteObject')
            assert status == 204, (status, body)
            checks.append('S3 x-id query parameter and x-amz-meta-* underscore signed headers accepted')
            status, body = request('s3', 'awssim-allowed/xid-tamper', key='unrestricted', secret='unrestricted-secret',
                                   query='x-id=PutObject', wire_query='x-id=GetObject', body_override=b'payload')
            assert status == 403 and vendor_error('s3', body)[0] == 'SignatureDoesNotMatch', (status, body)
            checks.append('S3 x-id query tampering rejected by SigV4 verification')
            for bad_query in ('uploads=&x-id=CreateMultipartUpload', 'acl=&x-id=GetBucketAcl', 'versioning=&x-id=GetBucketVersioning'):
                status, body = request('s3', 'awssim-allowed', key='unrestricted', secret='unrestricted-secret',
                                       method_override='GET', query=bad_query)
                assert status == 403 and vendor_error('s3', body) == ('AccessDenied', 'Unsupported S3 operation in enforced mode'), (bad_query, status, body)
            checks.append('S3 semantic query parameters fail closed even with x-id')
            status, body, hdrs = request('s3', 'awssim-denied', method_override='HEAD', return_headers=True)
            assert status == 403 and body == '' and hdrs.get('x-amzn-errortype') == 'AccessDenied', (status, body, hdrs)
            checks.append('S3 HEAD 403 returns x-amzn-errortype without body')
            # SQS ChangeMessageVisibility & PurgeQueue in enforced mode
            status, body = request('sqs', 'awssim-denied', target_override='AmazonSQS.ChangeMessageVisibility',
                                   body_override=json.dumps({'QueueUrl': f'{endpoint}/000000000000/awssim-denied', 'ReceiptHandle': 'rh', 'VisibilityTimeout': 0}).encode())
            assert status == 403 and vendor_error('sqs', body)[0] == 'AccessDeniedException', (status, body)
            status, body = request('sqs', 'awssim-allowed', key='unrestricted', secret='unrestricted-secret',
                                   target_override='AmazonSQS.PurgeQueue',
                                   body_override=json.dumps({'QueueUrl': f'{endpoint}/000000000000/awssim-allowed'}).encode())
            assert status == 200, (status, body)
            checks.append('SQS ChangeMessageVisibility and PurgeQueue supported in enforced mode')
            status, body = request('sqs', 'awssim-denied', target_override='AmazonSQS.SetQueueAttributes',
                                   body_override=json.dumps({'QueueUrl': f'{endpoint}/000000000000/awssim-denied', 'Attributes': {'VisibilityTimeout': '30'}}).encode())
            assert status == 403 and vendor_error('sqs', body)[0] == 'AccessDeniedException', (status, body)
            status, body = request('sqs', 'awssim-allowed', key='unrestricted', secret='unrestricted-secret',
                                   target_override='AmazonSQS.SetQueueAttributes',
                                   body_override=json.dumps({'QueueUrl': f'{endpoint}/000000000000/awssim-allowed', 'Attributes': {'VisibilityTimeout': '30'}}).encode())
            assert status == 200, (status, body)
            checks.append('SQS SetQueueAttributes enforced: denied principal 403, unrestricted principal 200')
            if os.environ.get('LMAWS_BINARY'):
                client = str(Path(os.environ['LMAWS_BINARY']).resolve())
                probe = subprocess.run([client, '--lmcode-schema', '--json'], capture_output=True, text=True, timeout=30)
                assert probe.returncode == 0, ('lmaws schema discovery is required', probe.stderr)
                assert json.loads(probe.stdout).get('dsl.schema') == 2
                (folder / 'schema.json').write_text(probe.stdout)
                compiler = os.environ.get('LMSCRIPT_BIN') or shutil.which('lmscript')
                assert compiler, 'LMSCRIPT_BIN is required for current lmcode integration'
                def run_lmaws_sdk(ledger):
                    program = (
                        'program = _lmcode_ schema="schema.json";\n'
                        'let cloud = aws.region("us-east-1");\n'
                        'let run = cloud.run("awssimauth", "owned.jsonl");\n'
                        'let item = run.' + kind + '("denied");\n'
                        'end _lmcode_\n'
                        'let result = run_lmcode(program, {command:[' + json.dumps(client) + ', "--live", "--profile", "lmaws", "--lmcode", "$DSLFILE"]});\n'
                        'println(json_stringify(result));\n')
                    (folder / 'deny.lms').write_text(program)
                    run_env = {**ENV, 'LMAWS_ENDPOINT': endpoint, 'LMAWS_LIVE': '1', 'CI': 'true',
                               'LMAWS_LEDGER_DIR': str(folder / ledger)}
                    return subprocess.run([compiler, 'deny.lms'], cwd=folder, env=run_env,
                                          capture_output=True, text=True, timeout=120)
                for kind in ('table', 'queue', 'bucket'):
                    (folder / 'owned.jsonl').unlink(missing_ok=True)
                    sdk = run_lmaws_sdk('ledgers')
                    assert sdk.returncode == 0, (sdk.returncode, sdk.stdout, sdk.stderr)
                    result = json.loads(sdk.stdout.strip().splitlines()[-1])
                    assert result == {'ok': False, 'phase': 'run', 'code': 'RUN_HOST', 'message': 'AWS ' + ('AWS_SERVICE_ERROR' if kind == 'bucket' else 'AccessDeniedException') + ' (HTTP 403)'}, result
                    assert 'unique-dummy-secret' not in sdk.stdout + sdk.stderr
                    checks.append('lmaws ' + kind + ' manifest error surfaced without secret leakage')
                process.terminate(); process.wait(timeout=20)
                config['credentials'][0]['secretAccessKey'] = 'rotated-dummy-secret'
                (folder / 'auth.json').write_text(json.dumps(config))
                process = subprocess.Popen(COMMAND + ['serve', '--port', str(port), '--auth', 'enforce', '--auth-config', str(folder / 'auth.json')], env=ENV, stdout=log, stderr=log)
                deadline = time.monotonic() + 120
                while True:
                    assert process.poll() is None
                    try:
                        with urllib.request.urlopen(endpoint + '/_floci/health', timeout=1): break
                    except OSError: pass
                    assert time.monotonic() < deadline
                    time.sleep(.2)
                (folder / 'owned.jsonl').unlink(missing_ok=True)
                sdk = run_lmaws_sdk('ledgers2')
                assert sdk.returncode == 0, (sdk.returncode, sdk.stdout, sdk.stderr)
                result = json.loads(sdk.stdout.strip().splitlines()[-1])
                assert result == {'ok': False, 'phase': 'run', 'code': 'RUN_HOST', 'message': 'AWS AWS_SERVICE_ERROR (HTTP 403)'}, result
                assert 'rotated-dummy-secret' not in sdk.stdout + sdk.stderr
                status, body = request('s3', 'awssim-rotation')
                assert status == 403 and vendor_error('s3', body)[0] == 'SignatureDoesNotMatch'
                checks.append('lmaws signature error surfaced without secret leakage')
            log.flush()
            assert 'unique-dummy-secret' not in (folder / 'server.log').read_text(errors='replace')
        except BaseException:
            log.flush(); print((folder / 'server.log').read_text(errors='replace'), file=sys.stderr); raise
        finally:
            process.terminate()
            try: process.wait(timeout=20)
            except subprocess.TimeoutExpired: process.kill(); process.wait()
print(json.dumps({'ok': True, 'checks': checks}, indent=2))
