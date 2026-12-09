#!/usr/bin/env python3
"""Credential-free, manually admitted observations; never qualifies production policy."""
import argparse
from contextlib import contextmanager
import hashlib
import http.client
import ipaddress
import json
import os
import platform
import re
import shutil
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import types
import urllib.parse
from pathlib import Path

REPOSITORY = 'openclaw/release-workflows'
PRODUCER = 'pqc-qualification-fixture'
MAX_ZIP = 16 * 1024 * 1024
MAX_METADATA = 1024 * 1024
MAX_METADATA_TOTAL = 8 * 1024 * 1024
MAX_REQUESTS = 32
MAX_REDIRECTS = 3
MAX_SECONDS = 600
CHUNK = 1024 * 1024
FIXTURES = {'fixture.txt': b'Public PQC transport qualification fixture.\n',
            'empty.bin': b'', 'pattern.bin': bytes(range(256)) * 4096}
SOURCE = Path(__file__).resolve().parent / 'pqc-release-authenticity/release.py'

class Rejected(Exception):
    """Only fixed non-sensitive error codes may leave the acquisition boundary."""

def require(ok, code):
    if not ok:
        raise Rejected(code)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def sha_file(path, maximum=256 * 1024 * 1024):
    h = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_size <= maximum, 'file-bound')
        n = 0
        for block in iter(lambda: f.read(CHUNK), b''):
            n += len(block)
            require(n <= s.st_size, 'file-grew')
            h.update(block)
        require(n == s.st_size, 'file-changed')
    return h.hexdigest()

def optional_source_sha(path):
    """Observe absent future product source without qualifying it."""
    try:
        return sha_file(path)
    except FileNotFoundError:
        return None

def write_new(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)

def write_json(path, value):
    write_new(path, (json.dumps(value, sort_keys=True, indent=2) + '\n').encode())

def number(value):
    require(type(value) is int and 1 <= value <= 9007199254740991, 'numeric-identity')
    return value

def decimal(value):
    require(type(value) is str and re.fullmatch(r'[1-9][0-9]{0,15}', value), 'decimal-identity')
    return number(int(value))

def hex_value(value, size):
    require(type(value) is str and re.fullmatch('[0-9a-f]{%d}' % size, value), 'hex-identity')
    return value

def hosts(text):
    result = text.split(',') if text else []
    require(len(result) <= 16 and len(set(result)) == len(result), 'host-list')
    require(all(len(h) <= 253 and re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', h) and '.' in h
                and '..' not in h and h != 'api.github.com' and not h.endswith('.')
                for h in result), 'host-name')
    for host in result:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            continue
        raise Rejected('host-literal')
    return result

def url_parts(url):
    try:
        u = urllib.parse.urlsplit(url)
        require(u.scheme == 'https' and u.hostname and not u.username and not u.password
                and u.port is None and not u.fragment and '\\' not in url
                and all(ord(x) >= 32 and ord(x) != 127 for x in url), 'unsafe-url')
        return u
    except ValueError:
        raise Rejected('unsafe-url') from None

def redacted_url(url):
    u = url_parts(url)
    # Never persist a signed query, its values, or a redirect capability path.
    return {'origin': 'https://' + u.hostname, 'pathSha256': digest(u.path.encode()),
            'pathSegments': len([x for x in u.path.split('/') if x]),
            'queryPresent': bool(u.query)}

def request_headers(host, token):
    h = {'User-Agent': 'release-workflows-pqc-qualification/1',
         'Accept-Encoding': 'identity', 'Accept': 'application/octet-stream'}
    if host == 'api.github.com':
        require(bool(token), 'read-token-absent')
        h.update({'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                  'X-GitHub-Api-Version': '2022-11-28'})
    return h

def context():
    e = os.environ
    sha = hex_value(e.get('PQC_SOURCE_SHA'), 40)
    require(e.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' and
            e.get('GITHUB_REPOSITORY') == REPOSITORY and
            e.get('GITHUB_SHA') == e.get('GITHUB_WORKFLOW_SHA') == sha and
            re.fullmatch(r'PQC-[A-Za-z0-9._/-]{1,160}', e.get('PQC_ADMISSION', '')),
            'source-admission')
    require(subprocess.check_output(['git', '-c', 'core.fsmonitor=false', 'rev-parse', 'HEAD'],
                                    text=True).strip() == sha, 'checkout-identity')
    return {'repository': REPOSITORY, 'repositoryId': decimal(e['GITHUB_REPOSITORY_ID']),
            'runId': decimal(e['GITHUB_RUN_ID']), 'runAttempt': decimal(e['GITHUB_RUN_ATTEMPT']),
            'sourceSha': sha, 'workflowRef': e['GITHUB_WORKFLOW_REF'],
            'workflowSha': e['GITHUB_WORKFLOW_SHA'], 'admission': e['PQC_ADMISSION'],
            'scriptSha256': sha_file(Path(__file__)), 'parserSha256': optional_source_sha(SOURCE)}

def artifact_name(c):
    return 'pqc-qualification-%d-%d' % (c['runId'], c['runAttempt'])

def fixture_inventory():
    return {name: {'bytes': len(value), 'sha256': digest(value)} for name, value in FIXTURES.items()}

def fixtures(out):
    c = context()
    out.mkdir(mode=0o700, exist_ok=False)
    for name, value in FIXTURES.items():
        write_new(out / name, value)
    return {'context': c, 'name': artifact_name(c), 'files': fixture_inventory()}

def identity(data, c, artifact_id, name, expected_digest):
    require(number(data.get('id')) == artifact_id and data.get('name') == name and
            data.get('expired') is False and data.get('digest') == 'sha256:' + expected_digest,
            'artifact-identity')
    run = data.get('workflow_run', {})
    match = re.fullmatch(r'pqc-qualification-' + str(c['runId']) + r'-([1-9][0-9]*)', name)
    require(match is not None, 'artifact-name')
    attempt = decimal(match[1])
    require(attempt <= c['runAttempt'] and number(run.get('id')) == c['runId'] and
            run.get('head_sha') == c['sourceSha'] and run.get('repository_id') == c['repositoryId'],
            'artifact-run')
    size = number(data.get('size_in_bytes'))
    require(size <= MAX_ZIP, 'artifact-size')
    return {'id': artifact_id, 'name': name, 'digest': expected_digest, 'bytes': size,
            'runId': c['runId'], 'producerAttempt': attempt, 'headSha': c['sourceSha'],
            'repositoryId': c['repositoryId']}

def producer(run, jobs, c, attempt=None):
    attempt = c['runAttempt'] if attempt is None else number(attempt)
    require(attempt <= c['runAttempt'], 'future-producer-attempt')
    require(number(run.get('id')) == c['runId'] and
            number(run.get('run_attempt')) == attempt and
            run.get('head_sha') == c['sourceSha'] and
            run.get('repository', {}).get('id') == c['repositoryId'] and
            run.get('path') == '.github/workflows/ci.yml' and
            run.get('event') == 'workflow_dispatch', 'producer-run')
    found = [j for j in jobs if j.get('name') == PRODUCER and
             j.get('run_id') == c['runId'] and j.get('run_attempt') == attempt and
             j.get('status') == 'completed' and j.get('conclusion') == 'success']
    require(len(found) == 1, 'producer-job')
    j = found[0]
    return {'runId': c['runId'], 'runAttempt': attempt, 'workflowId': number(run['workflow_id']),
            'path': run['path'], 'event': run['event'], 'headSha': run['head_sha'],
            'job': {k: j.get(k) for k in ('id', 'name', 'run_id', 'run_attempt', 'status', 'conclusion',
                                          'runner_id', 'runner_name', 'runner_group_id', 'runner_group_name', 'labels')},
            'referencedWorkflows': [{k: x.get(k) for k in ('path', 'sha', 'ref')}
                                    for x in run.get('referenced_workflows', [])]}

@contextmanager
def deadline(started):
    remaining = min(120, MAX_SECONDS - (time.monotonic() - started))
    require(remaining > 0, 'aggregate-deadline')
    previous = signal.getsignal(signal.SIGALRM)
    def expired(signum, frame):
        raise Rejected('request-deadline')
    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, remaining)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)

class Client:
    def __init__(self, token, allowed_hosts, receipt):
        self.token, self.allowed, self.receipt = token, set(allowed_hosts), receipt
        self.started, self.requests, self.metadata_bytes = time.monotonic(), 0, 0

    def response(self, url, api=False):
        require(time.monotonic() - self.started < MAX_SECONDS, 'aggregate-deadline')
        self.requests += 1
        require(self.requests <= MAX_REQUESTS, 'request-bound')
        u = url_parts(url)
        require((api and u.hostname == 'api.github.com') or
                (not api and u.hostname in self.allowed), 'unqualified-redirect-host')
        # No private-network/literal-IP destination and no proxy or netrc use.
        addresses = socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)
        require(addresses and all(ipaddress.ip_address(a[4][0]).is_global for a in addresses),
                'nonpublic-destination')
        conn = http.client.HTTPSConnection(u.hostname, timeout=30, context=ssl.create_default_context())
        try:
            conn.request('GET', u.path + ('?' + u.query if u.query else ''),
                         headers=request_headers(u.hostname if api else '', self.token))
            response = conn.getresponse()
            return conn, response
        except BaseException:
            conn.close()
            raise

    @contextmanager
    def request(self, url, api=False):
        conn = None
        with deadline(self.started):
            try:
                conn, response = self.response(url, api=api)
                yield response
            finally:
                if conn is not None:
                    conn.close()

    def get(self, path):
        require(path.startswith('/repos/' + REPOSITORY + '/actions/'), 'api-path')
        with self.request('https://api.github.com' + path, api=True) as response:
            require(response.status == 200 and response.getheader('Content-Encoding', 'identity')
                    in ('identity', ''), 'metadata-http')
            raw = response.read(MAX_METADATA + 1)
            self.metadata_bytes += len(raw)
            require(len(raw) <= MAX_METADATA and self.metadata_bytes <= MAX_METADATA_TOTAL,
                    'metadata-bound')
            value = json.loads(raw)
            self.receipt.setdefault('metadataBodies', []).append(
                {'path': path, 'bytes': len(raw), 'sha256': digest(raw), 'status': response.status})
            return value

    def archive(self, artifact, out):
        url = 'https://api.github.com/repos/' + REPOSITORY + '/actions/artifacts/' + str(artifact['id']) + '/zip'
        chain = self.receipt.setdefault('redirectChain', [])
        for index in range(MAX_REDIRECTS + 1):
            with self.request(url, api=index == 0) as response:
                row = dict(redacted_url(url), status=response.status,
                           contentEncoding=response.getheader('Content-Encoding', 'identity'),
                           authorizationSent=index == 0)
                chain.append(row)
                if response.status in (301, 302, 303, 307, 308):
                    require(index < MAX_REDIRECTS, 'redirect-bound')
                    location = response.getheader('Location')
                    require(bool(location), 'redirect-location')
                    next_url = urllib.parse.urljoin(url, location)
                    row['next'] = redacted_url(next_url)
                    # Record the observation, then stop before any unadmitted destination.
                    require(url_parts(next_url).hostname in self.allowed, 'unqualified-redirect-host')
                    url = next_url
                    continue
                require(index > 0 and response.status == 200, 'blob-http')
                require(row['contentEncoding'] in ('identity', ''), 'blob-encoding')
                lengths = response.headers.get_all('Content-Length', [])
                require(not lengths or (len(set(lengths)) == 1 and lengths[0].isdigit() and
                        int(lengths[0]) == artifact['bytes']), 'blob-length-header')
                row['declaredBytes'] = int(lengths[0]) if lengths else None
                h, count = hashlib.sha256(), 0
                fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, 'wb') as f:
                    while True:
                        require(time.monotonic() - self.started < MAX_SECONDS, 'aggregate-deadline')
                        block = response.read(min(CHUNK, artifact['bytes'] - count + 1))
                        if not block:
                            break
                        count += len(block)
                        require(count <= artifact['bytes'] <= MAX_ZIP, 'blob-size')
                        h.update(block)
                        f.write(block)
                    f.flush()
                    os.fsync(f.fileno())
                require(count == artifact['bytes'] and h.hexdigest() == artifact['digest'], 'blob-digest')
                self.receipt['compressedZip'] = {'name': out.name, 'bytes': count, 'sha256': h.hexdigest()}
                return
        raise Rejected('redirect-bound')

def load_parser(expected):
    try:
        raw = SOURCE.read_bytes()
    except FileNotFoundError:
        raise Rejected('reviewed-parser-absent') from None
    require(digest(raw) == hex_value(expected, 64), 'reviewed-parser-identity')
    module = types.ModuleType('pqc_reviewed_release')
    module.__file__ = str(SOURCE)
    exec(compile(raw, str(SOURCE), 'exec'), module.__dict__)
    return module

def verify_fixture(parser, archive, out, expected_digest, size):
    parser.extract_artifact(archive, out, {n: max(1, len(v)) for n, v in FIXTURES.items()},
                            expected_digest, size)
    require({p.name for p in out.iterdir()} == set(FIXTURES), 'fixture-set')
    require(all(sha_file(out / n) == digest(v) and (out / n).stat().st_size == len(v)
                for n, v in FIXTURES.items()), 'fixture-content')
    # The real exclusive promotion path must refuse replacement, preserving bytes.
    try:
        parser.extract_artifact(archive, out, {n: max(1, len(v)) for n, v in FIXTURES.items()},
                                expected_digest, size)
    except (ValueError, OSError):
        pass
    else:
        raise Rejected('replacement-accepted')
    require(all(sha_file(out / n) == digest(v) for n, v in FIXTURES.items()), 'replacement-modified')
    require(not list(out.parent.glob('.pqc-artifact-*')), 'parser-staging-leak')
    return {'files': fixture_inventory(), 'replacementRefused': True, 'stagingClean': True}

def collect(out):
    c = context()
    out.mkdir(mode=0o700, exist_ok=False)
    report = {'type': 'openclaw.pqc-hosted-observation.v1', 'context': c,
              'productionQualification': 'pending', 'status': 'pending',
              'limits': {'zip': MAX_ZIP, 'metadata': MAX_METADATA_TOTAL, 'requests': MAX_REQUESTS,
                         'redirects': MAX_REDIRECTS, 'seconds': MAX_SECONDS},
              'approvedRedirectHosts': hosts(os.environ.get('PQC_REDIRECT_HOSTS', ''))}
    zip_path = out / 'artifact.zip'
    try:
        e = os.environ
        aid = decimal(e['PQC_ARTIFACT_ID'])
        expected = hex_value(e['PQC_ARTIFACT_DIGEST'], 64)
        client = Client(e.get('PQC_READ_TOKEN', ''), report['approvedRedirectHosts'], report)
        api = '/repos/' + REPOSITORY + '/actions/'
        artifact_path = api + 'artifacts/' + str(aid)
        item = identity(client.get(artifact_path), c, aid, e['PQC_ARTIFACT_NAME'], expected)
        report['artifact'] = item
        attempt = api + 'runs/%d/attempts/%d' % (c['runId'], item['producerAttempt'])
        run = client.get(attempt)
        jobs, total = [], None
        for page in range(1, 11):
            body = client.get(attempt + '/jobs?per_page=100&page=' + str(page))
            count, batch = body.get('total_count'), body.get('jobs')
            require(type(count) is int and 0 <= count <= 1000 and (total is None or total == count)
                    and type(batch) is list and len(batch) <= 100, 'jobs-bound')
            total = count
            jobs.extend(batch)
            require(len(jobs) <= total, 'jobs-overflow')
            if len(jobs) == total:
                break
            require(len(batch) == 100, 'jobs-truncated')
        require(len(jobs) == total and len({number(j['id']) for j in jobs}) == total, 'jobs-incomplete')
        report['producer'] = producer(run, jobs, c, item['producerAttempt'])
        if item['producerAttempt'] != c['runAttempt']:
            current = client.get(api + 'runs/%d/attempts/%d' % (c['runId'], c['runAttempt']))
            require(current.get('id') == c['runId'] and current.get('run_attempt') == c['runAttempt'] and
                    current.get('head_sha') == c['sourceSha'], 'current-attempt')
            report['currentAttempt'] = {k: current.get(k) for k in ('id', 'run_attempt', 'head_sha', 'status', 'conclusion')}
        client.archive(item, zip_path)
        require(identity(client.get(artifact_path), c, aid, e['PQC_ARTIFACT_NAME'], expected) == item,
                'artifact-replaced')
        report['metadataReverified'] = True
        # The exact reviewed source hash is a distinct later proof admission.
        if not e.get('PQC_PARSER_SHA256'):
            report['parser'] = {'status': 'pending-separate-proof-admission'}
            report['status'] = 'observed-parser-pending'
            return 0
        parser = load_parser(e['PQC_PARSER_SHA256'])
        report['parser'] = dict(verify_fixture(parser, zip_path, out / 'extracted', expected, item['bytes']),
                                sourceSha256=c['parserSha256'])
        report['status'] = 'observed-awaiting-review'
        return 0
    except Rejected as error:
        report['failure'] = str(error)
        return 1
    except Exception:
        # Exceptions from HTTP/TLS libraries may contain signed URLs; never print them.
        report['failure'] = 'observation-error'
        return 1
    finally:
        if zip_path.exists() and 'compressedZip' not in report:
            zip_path.unlink()
        write_json(out / 'observation.json', report)

def tool(path):
    p = Path(path).resolve(strict=True)
    return {'path': str(p), 'bytes': p.stat().st_size, 'sha256': sha_file(p)}

def observe_runner(out):
    c = context()
    require(platform.system() == 'Darwin' and platform.machine() == 'arm64', 'native-arm64-required')
    out.mkdir(mode=0o700, exist_ok=False)
    def command(argv):
        p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=30, check=True,
                           env={'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LC_ALL': 'C', 'TZ': 'UTC'})
        require(len(p.stdout) <= 65536, 'observation-output-bound')
        return p.stdout.decode('utf-8').strip()
    developer = command(['/usr/bin/xcode-select', '-p'])
    sdk = command(['/usr/bin/xcrun', '--sdk', 'macosx', '--show-sdk-path'])
    clang = command(['/usr/bin/xcrun', '--find', 'clang'])
    result = {'type': 'openclaw.pqc-runner-observation.v1', 'context': c,
              'qualification': 'pending', 'platform': {'system': platform.system(),
                  'machine': platform.machine(), 'version': platform.mac_ver()[0]},
              'runner': {k: os.environ.get(k) for k in ('RUNNER_OS', 'RUNNER_ARCH', 'RUNNER_NAME',
                         'RUNNER_ENVIRONMENT', 'ImageOS', 'ImageVersion')},
              'developerDir': developer, 'sdkroot': sdk,
              'sdkSettings': tool(Path(sdk) / 'SDKSettings.json'),
              'osBuild': command(['/usr/bin/sw_vers', '-buildVersion']),
              'perlVersion': command(['/usr/bin/perl', '-e', 'print $^V']),
              'makeVersion': command(['/usr/bin/make', '--version']),
              'sdkVersion': command(
                  ['/usr/bin/xcrun', '--sdk', 'macosx', '--show-sdk-version']),
              'xcodeVersion': command(['/usr/bin/xcodebuild', '-version']),
              'toolchain': {k: tool(v) for k, v in {'perl': '/usr/bin/perl', 'make': '/usr/bin/make',
                         'cc': clang, 'python': sys.executable}.items()},
              'clangVersion': command([clang, '--version']),
              'publicGpg': {k: tool(p) if (p := shutil.which(k)) else None for k in ('gpg', 'gpgv')},
              'providerBuilds': 0, 'providerBinarySha256': None,
              'providerLockSha256': optional_source_sha(SOURCE.parent / 'provider-lock.json')}
    write_json(out / 'runner.json', result)
    return 0

def self_test(parser_sha):
    """Offline source-owned regressions. Separately admitted; never run implicitly."""
    import unittest
    import zipfile
    parser = load_parser(parser_sha)
    class Tests(unittest.TestCase):
        def test_redaction_and_auth(self):
            x = redacted_url('https://blob.example/a/b?sig=DO-NOT-KEEP&token=secret')
            self.assertNotIn('DO-NOT-KEEP', json.dumps(x))
            self.assertNotIn('secret', json.dumps(x))
            self.assertNotIn('Authorization', request_headers('blob.example', 'secret'))
            self.assertEqual(request_headers('api.github.com', 'secret')['Authorization'], 'Bearer secret')
            for bad in ('*.example', 'api.github.com', '127.0.0.1', 'host,host'):
                with self.assertRaises(Rejected): hosts(bad)
        def test_identity_and_attempt(self):
            c = {'runId': 7, 'runAttempt': 2, 'sourceSha': 'a'*40, 'repositoryId': 3}
            d = {'id': 9, 'name': artifact_name(c), 'expired': False, 'digest': 'sha256:'+'b'*64,
                 'size_in_bytes': 22, 'workflow_run': {'id': 7, 'head_sha': 'a'*40, 'repository_id': 3}}
            self.assertEqual(identity(d,c,9,artifact_name(c),'b'*64)['producerAttempt'],2)
            for key, value in (('expired',True),('digest','sha256:'+'c'*64),('size_in_bytes',MAX_ZIP+1)):
                with self.assertRaises(Rejected):identity(dict(d,**{key:value}),c,9,artifact_name(c),'b'*64)
            run = {'id':7,'run_attempt':2,'head_sha':'a'*40,'repository':{'id':3},
                   'path':'.github/workflows/ci.yml','event':'workflow_dispatch','workflow_id':5}
            j = {'id':1,'name':PRODUCER,'run_id':7,'run_attempt':2,'status':'completed','conclusion':'success'}
            self.assertEqual(producer(run,[j],c)['job']['id'],1)
            with self.assertRaises(Rejected):producer(run,[dict(j,run_attempt=1)],c)
            with self.assertRaises(Rejected):producer(run,[j,j],c)
            prior=dict(c,runAttempt=3)
            self.assertEqual(identity(d,prior,9,artifact_name(c),'b'*64)['producerAttempt'],2)
            self.assertEqual(producer(run,[j],prior,2)['runAttempt'],2)
        def test_bounded_redirect_and_whole_bytes(self):
            import io
            from email.message import Message
            payload=b'public compressed-byte fixture'
            class Response:
                def __init__(self,status,body=b'',**headers):
                    self.status=status;self.body=io.BytesIO(body);self.headers=Message()
                    for k,v in headers.items():self.headers[k.replace('_','-')]=v
                def getheader(self,k,default=None):return self.headers.get(k,default)
                def read(self,n=-1):return self.body.read(n)
            class Fake(Client):
                def __init__(self,allowed,sequence):
                    super().__init__('secret',allowed,{})
                    self.sequence=iter(sequence);self.visited=[]
                @contextmanager
                def request(self,url,api=False):
                    u=url_parts(url)
                    require((api and u.hostname=='api.github.com')or(not api and u.hostname in self.allowed),'unqualified-redirect-host')
                    self.visited.append((u.hostname,api))
                    yield next(self.sequence)
            redirect=lambda:Response(302,Location='https://blob.example/object?sig=DO-NOT-KEEP')
            item={'id':9,'bytes':len(payload),'digest':digest(payload)}
            with tempfile.TemporaryDirectory()as directory:
                root=Path(directory)
                missing=Fake([], [redirect()])
                with self.assertRaises(Rejected):missing.archive(item,root/'missing.zip')
                self.assertEqual(missing.visited,[('api.github.com',True)])
                self.assertNotIn('DO-NOT-KEEP',json.dumps(missing.receipt))
                good=Fake(['blob.example'],[redirect(),Response(200,payload,Content_Length=str(len(payload)))])
                good.archive(item,root/'complete.zip')
                self.assertEqual((root/'complete.zip').read_bytes(),payload)
                self.assertEqual(good.visited,[('api.github.com',True),('blob.example',False)])
                self.assertNotIn('DO-NOT-KEEP',json.dumps(good.receipt))
                for suffix,body,extra in [('truncated',payload[:-1],{}),('grown',payload+b'x',{}),
                                          ('encoding',payload,{'Content_Encoding':'gzip'})]:
                    bad=Fake(['blob.example'],[redirect(),Response(200,body,**extra)])
                    with self.assertRaises(Rejected):bad.archive(item,root/(suffix+'.zip'))
        def test_genuine_parser_and_replacement(self):
            with tempfile.TemporaryDirectory() as directory:
                root=Path(directory); archive=root/'fixture.zip'
                with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as z:
                    for name,value in FIXTURES.items():z.writestr(name,value)
                raw=archive.read_bytes();verify_fixture(parser,archive,root/'accepted',digest(raw),len(raw))
                with self.assertRaises(ValueError):parser.extract_artifact(archive,root/'bad',
                    {n:max(1,len(v))for n,v in FIXTURES.items()},'0'*64,len(raw))
                self.assertFalse((root/'bad').exists())
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(Tests)
    return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('fixtures','collect','observe-runner','self-test'))
    p.add_argument('--out',type=Path)
    p.add_argument('--parser-sha256')
    a=p.parse_args()
    try:
        if a.mode=='self-test':return self_test(a.parser_sha256)
        require(a.out is not None,'output-required')
        if a.mode=='fixtures':fixtures(a.out);return 0
        if a.mode=='collect':return collect(a.out)
        return observe_runner(a.out)
    except Rejected as error:
        print('PQC qualification stopped: '+str(error),file=sys.stderr)
        return 1
    except Exception:
        print('PQC qualification stopped: observation-error',file=sys.stderr)
        return 1

if __name__=='__main__':
    sys.exit(main())
