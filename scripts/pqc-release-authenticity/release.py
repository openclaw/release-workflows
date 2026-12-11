#!/usr/bin/env python3
"""Workflow-owned release authentication and bounded artifact transport."""
import argparse
import base64
import binascii
import ctypes
from contextlib import contextmanager
import gzip
import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import signal
import socket
import ssl
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

POLICY_SHA256 = '74f1f1782a28a6d23cf9ec1d8dbac0c1207ce4bc10c4af1c3dce3ac7647c0651'
SOURCE_SHA256 = '809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03'
ML, EC = 'ML-DSA-87', 'ECDSA-P384-SHA384'
ALGORITHMS = (ML, EC)
DOMAIN, REHEARSAL = 'openclaw.release-boundary.v1', 'openclaw.release-rehearsal.v1'
MANIFEST, SIGNATURES, INVENTORY = 'PQC-RELEASE-MANIFEST.json', 'PQC-RELEASE-SIGNATURES.json', 'ASSET-INVENTORY.json'
REPO, REPO_ID = 'openclaw/Peekaboo', 988488798
CALLEE = 'openclaw/release-workflows/.github/workflows/release-sparkle-app-v2.yml'
N = int('ffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973', 16)
LIMITS = dict(manifest=65536, signatures=16384, depth=8, string=4096, files=32,
              filename=255, asset=536870912, total=2147483648, controls=262144,
              compressed=2214592512, chunk=1048576, headers=128, extended=65536,
              appcast=4194304, notes=1048576, entry=65536, signing=262144,
              state=262144, receipt=8388608)
# The official run authenticated the artifact and its first redirect. Its initial
# collector stopped before following the host; the retained ZIP was independently
# digest-checked and consumed by this parser. Do not claim a hosted round trip.
ARTIFACT_TRANSPORT = dict(status='observed-host',
    redirectHosts=['productionresultssa3.blob.core.windows.net'],
    observationRun=48469831963, observationAttempt=1, strictCollectorComplete=False)
TRANSPORT = dict(zipOverhead=1048576, central=65536, extra=4096, members=8,
                 metadata=1048576, jobs=1000, redirects=3, attempts=5,
                 inactivitySeconds=30, attemptSeconds=600, totalSeconds=1800)
VERIFICATION_POLICY_SHA256 = hashlib.sha256(json.dumps(dict(limits=LIMITS,releaseCodeSha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),publicPolicySha256=POLICY_SHA256),sort_keys=True,separators=(',',':')).encode()).hexdigest()
HERE = Path(__file__).resolve().parent

def require(ok, message):
    if not ok: raise ValueError(message)
def sha(data): return hashlib.sha256(data).hexdigest()
def exact(obj, keys): require(type(obj) is dict and set(obj)==set(keys), 'unexpected object fields')
def uint(value, positive=False):
    require(type(value) is int and (1 if positive else 0)<=value<=9007199254740991,'invalid integer')
    return value
def hexstr(value, length):
    require(type(value) is str and re.fullmatch('[0-9a-f]{%d}'%length,value),'invalid digest/object identity')
    return value
def filename(name):
    require(type(name) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,254}',name) and not name.endswith('.'),'unsafe filename')
    return name
def pairs(items):
    out={}
    for k,v in items:
        require(k not in out,'duplicate JSON field');out[k]=v
    return out
def canonical(obj): return json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')
def validate_tree(v,depth=0,key=''):
    require(depth<=LIMITS['depth'],'JSON nesting limit')
    if type(v) is dict:
        for k,x in v.items(): validate_tree(k,depth+1);validate_tree(x,depth+1,k)
    elif type(v) is list:
        require(len(v)<=128,'JSON array limit')
        for x in v:validate_tree(x,depth+1,key)
    elif type(v) is str:
        require(all(32<=ord(c)<=126 for c in v),'non-ASCII/control string')
        require(len(v)<= {'signature':6172,'manifest':65536,'signatureFile':16384}.get(key,LIMITS['string']),'JSON string limit')
    else:uint(v)
def parse(raw,limit,canonical_required=True):
    require(len(raw)<=limit and not raw.startswith(b'\xef\xbb\xbf'),'JSON byte limit/BOM')
    def bad(_):raise ValueError('non-integer JSON number')
    v=json.loads(raw.decode('ascii'),object_pairs_hook=pairs,parse_float=bad,parse_constant=bad)
    validate_tree(v)
    if canonical_required:require(canonical(v)==raw,'noncanonical JSON')
    return v
def read_regular(path,limit):
    path=Path(path);fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        s=os.fstat(fd);require(stat.S_ISREG(s.st_mode) and s.st_size<=limit,'file type/size')
        with os.fdopen(fd,'rb',closefd=False) as f:data=f.read(limit+1)
        require(len(data)==s.st_size and len(data)<=limit,'file changed/oversized');return data
    finally:os.close(fd)
def write_new(path,data):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as f:f.write(data)
def decimal_id(value):
    require(type(value)is str and re.fullmatch(r'[1-9][0-9]*',value),'invalid decimal ID')
    return uint(int(value),True)
def transport_spec(kind,env,role=None):
    """Fixed producer and regular-file sets; no artifact-controlled paths."""
    payload=LIMITS['compressed'];small=LIMITS['controls']
    specs={
        'provider':('pqc-provider-','1a · Build qualified public OpenSSL provider',{'openssl':134217728,'libcrypto.a':134217728,'build-receipt.json':1048576},False),
        'raw':('raw-sparkle-','2 · Build unsigned app and CLI',{'app.zip':LIMITS['asset'],'build-toolchain.json':small},False),
        'inputs':('sparkle-release-inputs-','1 · Validate frozen Sparkle source',{'app.entitlements':small,'appcast.xml':LIMITS['appcast'],'background.png':16777216,'RELEASE-NOTES.md':LIMITS['notes']},False),
        'signed':('signed-sparkle-','3 · Approve, sign, notarize, and staple',{'signed-sparkle.tar.gz':payload},True),
        'package':('sparkle-release-assets-','4 · Package signed assets and appcast',{'sparkle-release-assets.tar.gz':payload},True),
        'final':('pqc-release-assets-','4a · Sign canonical PQ release manifest',{'sparkle-release-assets.tar.gz':payload},True)}
    if kind=='receipt':
        require(role in('arm64','x86_64','runtime-audit'),'invalid verifier role')
        final=env['PQC_FINAL_NAME'];require(re.fullmatch(r'pqc-release-assets-'+re.escape(env['GITHUB_RUN_ID'])+r'-[1-9][0-9]*',final),'final artifact name')
        return ('verified-sparkle-'+role+'-'+final+'-','7 · Independent Sparkle verify ('+role+')',{'verified-sparkle-attestation.json':LIMITS['receipt']},False)
    require(kind in specs,'unknown artifact kind');prefix,job,files,single=specs[kind]
    if kind=='raw'and env.get('CLI_BINARY_NAME'):files['cli.tar.gz']=LIMITS['asset']
    if kind=='inputs'and env.get('CLI_BUILD_SCRIPT'):files['LICENSE']=small
    return prefix,job,files,single
def artifact_identity(data,kind,artifact_id,name,digest,env,role=None):
    prefix,job,files,single=transport_spec(kind,env,role)
    runid=str(decimal_id(env['GITHUB_RUN_ID']));current=decimal_id(env['GITHUB_RUN_ATTEMPT'])
    suffix=prefix if kind=='receipt'else prefix+runid+'-'
    match=re.fullmatch(re.escape(suffix)+r'([1-9][0-9]*)',name)
    require(match is not None,'artifact producer name');attempt=decimal_id(match[1]);require(attempt<=current,'future artifact attempt')
    expected_digest='sha256:'+hexstr(digest,64);size=uint(data.get('size_in_bytes'));cap=sum(files.values())+TRANSPORT['zipOverhead']
    require(0<size<=cap,'compressed artifact size')
    run=data.get('workflow_run',{})
    require(uint(data.get('id'),True)==decimal_id(artifact_id)and data.get('name')==name and data.get('expired')is False and data.get('digest')==expected_digest,'artifact ID/name/digest/expiry')
    require(uint(run.get('id'),True)==int(runid)and run.get('head_sha')==hexstr(env['PQC_RUN_HEAD_SHA'],40),'artifact run identity')
    return dict(id=int(artifact_id),name=name,digest=expected_digest,size=size,runId=int(runid),headSha=run['head_sha'],attempt=attempt,job=job)
def artifact_producer(identity,run,jobs,env):
    callee=CALLEE+'@'+hexstr(env['PQC_CALLEE_SHA'],40)
    require(uint(run.get('id'),True)==identity['runId']and uint(run.get('run_attempt'),True)==identity['attempt']and run.get('head_sha')==identity['headSha'],'producer attempt identity')
    refs=[x for x in run.get('referenced_workflows',[])if x.get('path')==callee and x.get('sha')==env['PQC_CALLEE_SHA']]
    require(len(refs)==1,'producer callee identity')
    hits=[x for x in jobs if(x.get('name')==identity['job']or str(x.get('name','')).endswith(' / '+identity['job']))and x.get('status')=='completed'and x.get('conclusion')=='success'and x.get('run_attempt')==identity['attempt']]
    require(len(hits)==1,'successful producer job identity')
def _zip_extra(raw):
    require(len(raw)<=TRANSPORT['extra'],'ZIP extra limit');seen=set();pos=0
    while pos<len(raw):
        require(pos+4<=len(raw),'truncated ZIP extra');tag,n=struct.unpack_from('<HH',raw,pos);pos+=4
        require(tag in(0x5455,0x7875)and tag not in seen and pos+n<=len(raw),'unsupported/duplicate ZIP extra');seen.add(tag);pos+=n
def _rename_exclusive(source,destination):
    """Atomic same-filesystem directory publication without replacement."""
    libc=ctypes.CDLL(None,use_errno=True)
    if sys.platform=='darwin':
        fn=libc.renamex_np;fn.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_uint];args=(os.fsencode(source),os.fsencode(destination),4)
    elif sys.platform.startswith('linux'):
        fn=libc.renameat2;fn.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint];args=(-100,os.fsencode(source),-100,os.fsencode(destination),1)
    else:raise ValueError('atomic exclusive directory promotion unsupported')
    fn.restype=ctypes.c_int
    if fn(*args)!=0:raise OSError(ctypes.get_errno(),'exclusive artifact promotion failed')
def _transport_parent(destination):
    dest=Path(destination).absolute();parent=dest.parent
    # Every parent is workflow-selected. Reject artifact-planted symlinks.
    missing=[];p=parent
    while not p.exists():missing.append(p);p=p.parent
    require(p.is_dir()and not p.is_symlink(),'transport parent')
    for p in reversed(missing):p.mkdir(mode=0o700)
    require(parent.is_dir()and not parent.is_symlink()and not os.path.lexists(dest),'transport destination exists/unsafe')
    return dest
def extract_artifact(archive,destination,files,digest,size,single=False):
    """Authenticate compressed bytes, validate the entire ZIP, then promote."""
    require(type(files)is dict and 1<=len(files)<=TRANSPORT['members'],'artifact allowlist')
    for name,cap in files.items():filename(name);uint(cap,True)
    require(len({x.casefold()for x in files})==len(files),'allowlist case collision')
    require(not single or len(files)==1,'single artifact file set')
    dest=_transport_parent(destination);stage=Path(tempfile.mkdtemp(prefix='.pqc-artifact-',dir=dest.parent));out=stage/'content';out.mkdir(mode=0o700)
    fd=None
    try:
        fd=os.open(archive,os.O_RDONLY|os.O_NOFOLLOW);st=os.fstat(fd);cap=sum(files.values())+TRANSPORT['zipOverhead']
        require(stat.S_ISREG(st.st_mode)and st.st_size==uint(size,True)and size<=cap,'outer ZIP file/size');h=hashlib.sha256()
        with os.fdopen(fd,'rb',closefd=False)as f:
            count=0
            for chunk in iter(lambda:f.read(LIMITS['chunk']),b''):count+=len(chunk);require(count<=size,'outer ZIP grew');h.update(chunk)
            require(count==size and h.hexdigest()==hexstr(digest,64),'compressed artifact digest');require(size>=22,'truncated ZIP')
            f.seek(size-22);end=struct.unpack('<4s4H2IH',f.read(22));sig,disk,cd_disk,n_disk,n,cd_size,cd_offset,comment=end
            require(sig==b'PK\x05\x06'and disk==cd_disk==comment==0 and n_disk==n==len(files)and cd_size<=TRANSPORT['central']and cd_offset+cd_size==size-22,'ZIP directory/ZIP64/comment')
            f.seek(cd_offset);central=f.read(cd_size);require(len(central)==cd_size,'truncated ZIP directory');pos=0;entries=[];seen=set()
            while pos<len(central):
                require(pos+46<=len(central),'truncated ZIP entry');a=struct.unpack_from('<4s6H3I5H2I',central,pos);pos+=46
                sig,made,needed,flags,method,mt,md,crc,cs,us,nl,xl,cl,edisk,ia,ea,offset=a
                require(sig==b'PK\x01\x02'and needed in(10,20)and made>>8 in(0,3)and flags&~0x080e==0 and method in(0,8)and(method==8 or not flags&6)and edisk==cl==0 and 0<nl<=255 and xl<=TRANSPORT['extra']and pos+nl+xl<=len(central),'unsupported ZIP entry')
                rawname=central[pos:pos+nl];name=rawname.decode('ascii');pos+=nl;_zip_extra(central[pos:pos+xl]);pos+=xl
                filename(name);mode=ea>>16;require(name in files and name.casefold()not in seen and len(seen)<TRANSPORT['members'],'unexpected/duplicate ZIP member');seen.add(name.casefold())
                require(stat.S_IFMT(mode)in(0,stat.S_IFREG)and mode&0o7000==0 and not ea&0x10 and us<=files[name]and cs<=size,'ZIP member type/size')
                entries.append(dict(name=name,rawname=rawname,needed=needed,flags=flags,method=method,crc=crc,compressed=cs,length=us,offset=offset))
            require(pos==cd_size and len(entries)==len(files)and {x['name']for x in entries}==set(files),'ZIP complete allowlist')
            cursor=0;total=0
            for item in sorted(entries,key=lambda x:x['offset']):
                require(item['offset']==cursor,'ZIP gap/overlap');f.seek(cursor);raw=f.read(30);require(len(raw)==30,'truncated local ZIP header');a=struct.unpack('<4s5H3I2H',raw)
                sig,needed,flags,method,mt,md,crc,cs,us,nl,xl=a
                require(sig==b'PK\x03\x04'and(needed,flags,method)==(item['needed'],item['flags'],item['method'])and nl==len(item['rawname'])and xl<=TRANSPORT['extra'],'local ZIP header conflict')
                require(f.read(nl)==item['rawname'],'local ZIP filename conflict');extra=f.read(xl);require(len(extra)==xl,'local ZIP extra');_zip_extra(extra)
                if flags&8:require((crc,cs,us)in((0,0,0),(item['crc'],item['compressed'],item['length'])),'local ZIP descriptor conflict')
                else:require((crc,cs,us)==(item['crc'],item['compressed'],item['length']),'local ZIP size/CRC conflict')
                data_start=f.tell();data_end=data_start+item['compressed'];require(data_end<=cd_offset,'ZIP data overlap');left=item['compressed'];actual=0;actual_crc=0;inflater=zlib.decompressobj(-15)if method==8 else None
                target=out/item['name'];ofd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                with os.fdopen(ofd,'wb')as output:
                    def emit(data):
                        nonlocal actual,actual_crc,total
                        actual+=len(data);total+=len(data);require(actual<=item['length']and actual<=files[item['name']]and total<=sum(files.values()),'ZIP expanded limit');actual_crc=binascii.crc32(data,actual_crc);output.write(data)
                    while left:
                        chunk=f.read(min(left,LIMITS['chunk']));require(chunk,'truncated ZIP data');left-=len(chunk)
                        if inflater is None:emit(chunk);continue
                        pending=chunk
                        while pending:
                            decoded=inflater.decompress(pending,min(LIMITS['chunk'],item['length']-actual+1));emit(decoded);tail=inflater.unconsumed_tail
                            require(not inflater.unused_data,'trailing deflate data');require(tail!=pending or decoded,'deflate made no progress');pending=tail
                    if inflater is not None:
                        while not inflater.eof:
                            decoded=inflater.decompress(b'',min(LIMITS['chunk'],item['length']-actual+1));require(decoded or inflater.eof,'truncated deflate stream');emit(decoded)
                        require(not inflater.unconsumed_tail and not inflater.unused_data,'trailing deflate stream')
                    require(actual==item['length']and actual_crc&0xffffffff==item['crc'],'ZIP CRC/length');output.flush();os.fsync(output.fileno())
                cursor=data_end
                if flags&8:
                    f.seek(cursor);marker=f.read(4);signed=marker==b'PK\x07\x08';descriptor=f.read(12)if signed else marker+f.read(8)
                    require(len(descriptor)==12 and struct.unpack('<3I',descriptor)==(item['crc'],item['compressed'],item['length']),'ZIP descriptor');cursor+=16 if signed else 12
            require(cursor==cd_offset,'ZIP unreferenced content');require(os.fstat(fd).st_size==size,'outer ZIP changed');f.seek(0);h=hashlib.sha256();count=0
            for chunk in iter(lambda:f.read(LIMITS['chunk']),b''):count+=len(chunk);require(count<=size,'outer ZIP grew');h.update(chunk)
            require(count==size and h.hexdigest()==digest,'outer ZIP changed during extraction')
        if single:
            os.link(out/next(iter(files)),dest,follow_symlinks=False)
        else:_rename_exclusive(out,dest)
        return dest
    finally:
        if fd is not None:os.close(fd)
        shutil.rmtree(stage)
class ArtifactTransient(Exception):pass
class ArtifactDeadline(TimeoutError):pass
@contextmanager
def _artifact_deadline(seconds):
    require(seconds>0,'artifact aggregate deadline');old_handler=signal.getsignal(signal.SIGALRM);old_timer=signal.getitimer(signal.ITIMER_REAL);started=time.monotonic()
    def expired(signum,frame):raise ArtifactDeadline('artifact HTTP deadline')
    signal.signal(signal.SIGALRM,expired);signal.setitimer(signal.ITIMER_REAL,min(seconds,old_timer[0])if old_timer[0]>0 else seconds)
    try:yield
    finally:
        signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,old_handler)
        if old_timer[0]>0:signal.setitimer(signal.ITIMER_REAL,max(0.000001,old_timer[0]-(time.monotonic()-started)),old_timer[1])
def transport_qualification():
    require(ARTIFACT_TRANSPORT['status']=='observed-host','artifact backend qualification pending')
    hosts=ARTIFACT_TRANSPORT['redirectHosts'];require(type(hosts)is list and hosts and len(hosts)<=16,'artifact backend qualification pending')
    require(all(type(h)is str and re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?',h)and h!='api.github.com'and '..'not in h for h in hosts),'invalid qualified artifact host')
    return hosts
class ArtifactHTTP:
    def __init__(self,token,hosts):
        require(type(token)is str and token,'artifact token absent');require(type(hosts)is list and hosts and len(hosts)<=16,'artifact backend qualification pending')
        require(all(type(h)is str and re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?',h)and h!='api.github.com'and '..'not in h for h in hosts),'invalid qualified artifact host')
        self.token=token;self.hosts=set(hosts);self.started=time.monotonic()
    def response(self,url):
        require(time.monotonic()-self.started<TRANSPORT['totalSeconds'],'artifact aggregate deadline');u=urllib.parse.urlsplit(url)
        require(u.scheme=='https'and not u.username and not u.password and u.port is None and not u.fragment and u.hostname in self.hosts|{'api.github.com'},'unqualified artifact URL')
        headers={'Accept':'application/vnd.github+json'if u.hostname=='api.github.com'else'application/octet-stream','Accept-Encoding':'identity','User-Agent':'release-workflows-pqc/1','X-GitHub-Api-Version':'2022-11-28'}
        if u.hostname=='api.github.com':headers['Authorization']='Bearer '+self.token
        conn=http.client.HTTPSConnection(u.hostname,443,timeout=TRANSPORT['inactivitySeconds'],context=ssl.create_default_context())
        try:conn.request('GET',u.path+('?'+u.query if u.query else''),headers=headers);return conn,conn.getresponse()
        except BaseException:conn.close();raise
    def get(self,path):
        require(path.startswith('/repos/'+REPO+'/actions/'),'unexpected artifact API path')
        for attempt in range(4):
            conn=response=None
            try:
                with _artifact_deadline(min(120,TRANSPORT['totalSeconds']-(time.monotonic()-self.started))):
                    conn,response=self.response('https://api.github.com'+path)
                    if 500<=response.status<=599:raise ArtifactTransient('artifact metadata HTTP5xx')
                    require(response.status==200,'artifact metadata HTTP status');raw=response.read(TRANSPORT['metadata']+1);require(len(raw)<=TRANSPORT['metadata'],'artifact metadata limit');return json.loads(raw,object_pairs_hook=pairs)
            except(ArtifactTransient,ArtifactDeadline,socket.timeout,ConnectionError,http.client.HTTPException):
                if attempt==3:raise
                time.sleep(2**attempt)
            finally:
                if conn is not None:conn.close()
    def archive(self,identity,path):
        """Stream authenticated ZIP bytes; never decompress an HTTP response."""
        for attempt in range(TRANSPORT['attempts']):
            conn=None;started=time.monotonic()
            try:
                with _artifact_deadline(min(TRANSPORT['attemptSeconds'],TRANSPORT['totalSeconds']-(time.monotonic()-self.started))):
                    url='https://api.github.com/repos/'+REPO+'/actions/artifacts/'+str(identity['id'])+'/zip'
                    for redirects in range(TRANSPORT['redirects']+1):
                        conn,response=self.response(url)
                        if 500<=response.status<=599:raise ArtifactTransient('artifact download HTTP5xx')
                        if response.status not in(301,302,303,307,308):break
                        location=response.getheader('Location');conn.close();conn=None;require(location and redirects<TRANSPORT['redirects'],'artifact redirect bound');url=urllib.parse.urljoin(url,location)
                    require(response.status==200 and urllib.parse.urlsplit(url).hostname in self.hosts,'artifact blob HTTP status/origin')
                    require(response.getheader('Content-Encoding','identity').lower()in('identity',''),'compressed HTTP representation')
                    lengths=response.headers.get_all('Content-Length',[]);require(not lengths or(len(set(lengths))==1 and re.fullmatch(r'[0-9]+',lengths[0])and int(lengths[0])==identity['size']),'artifact HTTP length')
                    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600);count=0;h=hashlib.sha256()
                    with os.fdopen(fd,'wb')as out:
                        while True:
                            require(time.monotonic()-started<TRANSPORT['attemptSeconds']and time.monotonic()-self.started<TRANSPORT['totalSeconds'],'artifact download deadline');chunk=response.read(min(LIMITS['chunk'],identity['size']-count+1))
                            if not chunk:break
                            count+=len(chunk);require(count<=identity['size'],'artifact body grew');h.update(chunk);out.write(chunk)
                        out.flush();os.fsync(out.fileno())
                    if count!=identity['size']:raise ArtifactTransient('truncated artifact body')
                    require('sha256:'+h.hexdigest()==identity['digest'],'artifact compressed digest');return
            except(ArtifactTransient,ArtifactDeadline,socket.timeout,ConnectionError,http.client.HTTPException):
                if Path(path).exists():Path(path).unlink()
                if attempt+1==TRANSPORT['attempts']:raise
                time.sleep(5)
            finally:
                if conn is not None:conn.close()
def acquire_artifact(kind,artifact_id,name,digest,destination,env,role=None):
    require(env['GITHUB_REPOSITORY']==REPO and int(env['GITHUB_REPOSITORY_ID'])==REPO_ID,'selected artifact repository only')
    client=ArtifactHTTP(env['PQC_ARTIFACT_TOKEN'],transport_qualification());api='/repos/'+REPO+'/actions/';artifact_path=api+'artifacts/'+str(decimal_id(artifact_id))
    identity=artifact_identity(client.get(artifact_path),kind,artifact_id,name,digest,env,role);attempt_path=api+'runs/'+str(identity['runId'])+'/attempts/'+str(identity['attempt'])
    run=client.get(attempt_path);jobs=[];page=1;total=None
    while True:
        data=client.get(attempt_path+'/jobs?per_page=100&page='+str(page));count=uint(data.get('total_count'))
        require(count<=TRANSPORT['jobs']and(total is None or total==count)and type(data.get('jobs'))is list and len(data['jobs'])<=100,'producer jobs bound/change');total=count;jobs.extend(data['jobs']);require(len(jobs)<=total,'producer jobs duplicated')
        if len(jobs)==total:break
        require(len(data['jobs'])==100 and page<TRANSPORT['jobs']//100,'producer jobs incomplete');page+=1
    artifact_producer(identity,run,jobs,env)
    dest=_transport_parent(destination)
    with tempfile.TemporaryDirectory(prefix='.pqc-download-',dir=dest.parent)as tmp:
        archive=Path(tmp)/'artifact.zip';client.archive(identity,archive)
        require(artifact_identity(client.get(artifact_path),kind,artifact_id,name,digest,env,role)==identity,'artifact replaced during download')
        _,_,files,single=transport_spec(kind,env,role);extract_artifact(archive,dest,files,digest,identity['size'],single)
def b64(raw):return base64.b64encode(raw).decode('ascii')
def unb64(s,n):
    require(type(s)is str and len(s)==4*((n+2)//3),'base64 length')
    raw=base64.b64decode(s,validate=True);require(len(raw)==n and b64(raw)==s,'noncanonical base64');return raw
def policy():
    raw=read_regular(HERE/'policy.json',16384);require(sha(raw)==POLICY_SHA256,'unreviewed public policy')
    p=json.loads(raw);require(canonical(p)==raw and p['signatureRequirement']=='ALL' and p['repository']=={'id':REPO_ID,'name':REPO} and p['channel']=='stable','public policy binding')
    require([x['algorithm']for x in p['keys']]==list(ALGORITHMS),'public key roles')
    for k in p['keys']:
        der=base64.b64decode(k['spkiDerBase64'],validate=True);require(sha(der)==k['spkiSha256'] and k['role']=='release-manifest-signature','SPKI role/hash')
        prefix=bytes.fromhex('30820a32300b060960864801650304031303820a2100') if k['algorithm']==ML else bytes.fromhex('3076301006072a8648ce3d020106052b81040022036200')
        require(der.startswith(prefix),'SPKI algorithm/curve');rawkey=der[len(prefix):]
        require(len(rawkey)==k['rawPublicBytes'] and sha(rawkey)==k['rawPublicSha256'],'SPKI encoding')
        require(hashlib.sha384(k['algorithm'].encode()+b'\0'+rawkey).hexdigest()==k['keyId'],'key ID')
    return p
def der_to_raw(der,normalize=False):
    require(len(der)>=8 and der[0]==48 and der[1]==len(der)-2 and der[1]<128,'ECDSA sequence')
    pos=2;values=[]
    for _ in range(2):
        require(pos+2<=len(der) and der[pos]==2,'ECDSA integer');n=der[pos+1];pos+=2
        require(1<=n<=49 and pos+n<=len(der),'ECDSA integer size');b=der[pos:pos+n];pos+=n
        require(not b[0]&128 and not(len(b)>1 and b[0]==0 and not b[1]&128),'ECDSA integer encoding')
        v=int.from_bytes(b,'big');require(1<=v<N,'ECDSA scalar range');values.append(v)
    require(pos==len(der),'ECDSA trailing bytes');r,s=values
    if normalize:s=min(s,N-s)
    require(s<=N//2,'ECDSA high-S');return r.to_bytes(48,'big')+s.to_bytes(48,'big')
def raw_to_der(raw):
    require(len(raw)==96,'ECDSA raw length');r=int.from_bytes(raw[:48],'big');s=int.from_bytes(raw[48:],'big');require(1<=r<N and 1<=s<=N//2,'ECDSA scalar/low-S')
    def enc(n):
        x=n.to_bytes((n.bit_length()+7)//8,'big');x=(b'\0'+x)if x[0]&128 else x;return b'\x02'+bytes([len(x)])+x
    body=enc(r)+enc(s);return b'\x30'+bytes([len(body)])+body
def file_limit(name):
    return {'appcast.xml':LIMITS['appcast'],'appcast-entry.json':LIMITS['entry'],'RELEASE-NOTES.md':LIMITS['notes'],'SIGNING-MANIFEST.json':LIMITS['signing'],MANIFEST:LIMITS['manifest'],SIGNATURES:LIMITS['signatures'],INVENTORY:LIMITS['controls']}.get(name,LIMITS['asset'])
def hashes(path,limit=None):
    path=Path(path);fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW);a=hashlib.sha256();b=hashlib.sha384();size=0
    try:
        s=os.fstat(fd);require(stat.S_ISREG(s.st_mode),'nonregular content');cap=file_limit(path.name) if limit is None else limit;require(s.st_size<=cap,'content size limit')
        with os.fdopen(fd,'rb',closefd=False)as f:
            while True:
                chunk=f.read(LIMITS['chunk'])
                if not chunk:break
                size+=len(chunk);require(size<=cap,'content grew');a.update(chunk);b.update(chunk)
        require(size==s.st_size,'content size changed')
        return dict(name=path.name,length=size,sha256=a.hexdigest(),sha384=b.hexdigest())
    finally:os.close(fd)
def directory(root):
    root=Path(root);require(root.is_dir() and not root.is_symlink(),'invalid content directory');paths=sorted(root.iterdir(),key=lambda p:p.name)
    require(0<len(paths)<=LIMITS['files']+4,'content count');names=[filename(p.name)for p in paths]
    require(len({n.casefold()for n in names})==len(names),'case collision')
    for p in paths:require(stat.S_ISREG(p.lstat().st_mode),'nonregular content')
    return paths
def expected_names(env):
    version=env['VERSION'];name=env['APP_NAME'];prefix=env.get('CLI_ARCHIVE_PREFIX','')
    require(re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)',version),'stable version required')
    names={filename(name+'-'+version+'.app.zip'),filename(name+'-'+version+'.dmg'),'appcast.xml','appcast-entry.json','RELEASE-NOTES.md','SIGNING-MANIFEST.json'}
    if env.get('CLI_BINARY_NAME'):names.update(filename(prefix+'-'+arch+'.tar.gz')for arch in ('universal','arm64','x86_64'))
    if env.get('NPM_PACK_SCRIPT'):names.add(filename('steipete-peekaboo-'+version+'.tgz'))
    return names
def content(root,env):
    checksum=filename(env['CHECKSUM_FILENAME']);excluded={MANIFEST,SIGNATURES,INVENTORY,checksum};require(len({n.casefold()for n in excluded})==4,'control collision')
    paths=directory(root);payload=[p for p in paths if p.name not in excluded]
    require({p.name for p in payload}==expected_names(env),'semantic content set');rows=[hashes(p)for p in payload]
    require(len(rows)<=LIMITS['files'] and sum(x['length']for x in rows)<=LIMITS['total'],'aggregate content limit');return rows
def context(env):
    e=env;require(e['GITHUB_REPOSITORY']==REPO and int(e['GITHUB_REPOSITORY_ID'])==REPO_ID,'selected repository only')
    version=e['VERSION'];expected_names(e);require(e['TAG']=='v'+version,'tag/version mismatch')
    runid=e['GITHUB_RUN_ID'];require(re.fullmatch('[1-9][0-9]*',runid),'run ID')
    caller=e['GITHUB_WORKFLOW_REF'];require(caller in (REPO+'/.github/workflows/release.yml@refs/heads/main',REPO+'/.github/workflows/release.yml@refs/tags/'+e['TAG']),'caller workflow identity')
    require(e['DRY_RUN']in('true','false'),'invalid rehearsal mode')
    mode=REHEARSAL if e['DRY_RUN']=='true' else DOMAIN;tag={'name':e['TAG']}
    if mode==DOMAIN:tag['object']=hexstr(e['TAG_OBJECT'],40)
    return dict(type=mode,schemaVersion=1,repository=dict(id=REPO_ID,name=REPO),sourceCommit=hexstr(e['TARGET_SHA'],40),tag=tag,version=version,workflow=dict(callerRef=caller,callerSha=hexstr(e['GITHUB_WORKFLOW_SHA'],40),calleeRepository='openclaw/release-workflows',calleePath='.github/workflows/release-sparkle-app-v2.yml',calleeSha=hexstr(e['PQC_CALLEE_SHA'],40),runId=runid,runAttempt=uint(int(e.get('PQC_PRODUCER_ATTEMPT',e['GITHUB_RUN_ATTEMPT'])),True),packageArtifactId=uint(int(e['PQC_PACKAGE_ID']),True),originalSignerArtifactId=uint(int(e['PQC_SIGNER_ID']),True),frozenInputsArtifactId=uint(int(e['PQC_INPUTS_ID']),True),publicPolicySha256=POLICY_SHA256,signingProviderLockSha256=hexstr(e.get('PQC_SIGNING_LOCK',sha(read_regular(HERE/'provider-lock.json',65536))),64)))
def validate_manifest(raw,env):
    m=parse(raw,LIMITS['manifest']);exact(m,('type','schemaVersion','repository','sourceCommit','tag','version','workflow','signedAt','files'))
    checked=dict(env);lockraw=read_regular(HERE/'provider-lock.json',65536);lock=json.loads(lockraw);signing=hexstr(m['workflow']['signingProviderLockSha256'],64)
    require(signing in [sha(lockraw),*lock.get('acceptedSigningLocks',[])],'unaccepted signing provider provenance')
    checked.setdefault('PQC_SIGNING_LOCK',signing);expected=context(checked)
    for k,v in expected.items():require(m[k]==v,'manifest context mismatch: '+k)
    uint(m['signedAt']);require(type(m['files'])is list and 1<=len(m['files'])<=LIMITS['files'],'manifest file count');names=[];total=0
    for x in m['files']:
        exact(x,('name','length','sha256','sha384'));filename(x['name']);uint(x['length']);require(x['length']<=file_limit(x['name']),'manifest asset limit');hexstr(x['sha256'],64);hexstr(x['sha384'],96);names.append(x['name']);total+=x['length']
    require(names==sorted(names) and len(set(n.casefold()for n in names))==len(names) and set(names)==expected_names(env) and total<=LIMITS['total'],'manifest content identity');return m
def provider_source_requests(lock):
    s=lock['source'];base='https://github.com/openssl/openssl/releases/download/openssl-3.5.10/openssl-3.5.10.tar.gz'
    require(lock['version']=='3.5.10'and s['archive']['digest']=='sha256:'+SOURCE_SHA256,'provider source pin')
    result=[]
    for kind,suffix in(('archive',''),('signature','.asc')):
        x=s[kind];require(x['browser_download_url']==base+suffix and 0<x['size']<=67108864,'official source URL/size');result.append((x['browser_download_url'],'openssl-3.5.10.tar.gz'+suffix,x['size'],hexstr(x['digest'].removeprefix('sha256:'),64)))
    require(s['publicKeysURL']=='https://openssl-library.org/source/pubkeys.asc'and 0<s['publicKeysBytes']<=1048576,'official public-key URL/size');result.append((s['publicKeysURL'],'pubkeys.asc',s['publicKeysBytes'],hexstr(s['publicKeysSha256'],64)))
    return result
def provider_resource_guard(output):
    """Observe real available space before the bounded provider stage writes."""
    root=Path(output);required=5368709120
    require(root.is_absolute()and '..'not in root.parts and not os.path.lexists(root),'exclusive provider output')
    fd=os.open(root.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        before=os.fstat(fd);require(stat.S_ISDIR(before.st_mode)and before.st_uid==os.geteuid(),'provider resource directory owner')
        space=os.fstatvfs(fd);available=space.f_bavail*space.f_frsize
        require(available>=required,'provider requires 5 GiB available space')
        after=root.parent.lstat();require((before.st_dev,before.st_ino)==(after.st_dev,after.st_ino),'provider resource directory replaced')
        return dict(directory=str(root.parent),device=before.st_dev,inode=before.st_ino,availableBytes=available,requiredBytes=required)
    finally:os.close(fd)
def provider_acquire(lock,output):
    """Bounded public source acquisition; the builder separately verifies its signature."""
    requests=provider_source_requests(lock);root=Path(output);gpg=lock['build']['toolchain']['gpg']
    require((lock['build']['status'],lock['qualification']['status'])in(('ready','pending'),('built','reproduction-pending'),('qualified','qualified')),'provider acquisition state')
    require(root.is_absolute()and '..'not in root.parts and root.parent.is_dir()and not root.parent.is_symlink()and not os.path.lexists(root),'exclusive source directory')
    resource=provider_resource_guard(output)
    require(Path(gpg['path']).is_absolute()and hashes(gpg['path'],134217728)['sha256']==gpg['sha256'],'public-key tool identity');root.mkdir(mode=0o700)
    class Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,req,fp,code,msg,headers,newurl):
            u=urllib.parse.urlsplit(newurl);require(u.scheme=='https'and not u.username and not u.password and u.port is None and not u.fragment and u.hostname in('github.com','release-assets.githubusercontent.com','objects.githubusercontent.com','openssl-library.org'),'unexpected source redirect');return super().redirect_request(req,fp,code,msg,headers,newurl)
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),Redirect());receipts=[]
    with _artifact_deadline(480):
        for url,name,size,digest in requests:
            dest=root/name;h=hashlib.sha256();n=0
            with _artifact_deadline(120),opener.open(urllib.request.Request(url,headers={'User-Agent':'release-workflows-pqc-source/1','Accept-Encoding':'identity'}),timeout=120)as response,dest.open('xb')as out:
                require(response.status==200 and response.headers.get('Content-Encoding','identity')=='identity','official source response')
                for data in iter(lambda:response.read(1048576),b''):
                    n+=len(data);require(n<=size,'official source length');h.update(data);out.write(data)
            require(n==size and h.hexdigest()==digest,'official source identity');receipts.append(dict(url=url,name=name,bytes=n,sha256=digest))
        gnupg=root/'gnupg';gnupg.mkdir(mode=0o700)
        subprocess.run([gpg['path'],'--no-options','--homedir',str(gnupg),'--batch','--yes','--dearmor','--output',str(root/'pubkeys.gpg'),str(root/'pubkeys.asc')],check=True,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120,env={'PATH':'/usr/bin:/bin','HOME':str(root),'GNUPGHOME':str(gnupg)})
    require(hashes(root/'pubkeys.gpg',1048576)['sha256']==lock['source']['publicKeyringSha256'],'public keyring identity');write_new(root/'source-receipt.json',canonical(dict(schemaVersion=1,requests=receipts,publicKeyringSha256=lock['source']['publicKeyringSha256'],resourceObservation=resource)))
def provider_build_plan(lock,bootstrap,current_platform,output):
    """Pure plan shared by the credential-free builder and owning tests."""
    b=lock['build'];q=lock['qualification'];t=b['toolchain'];r=b['reproducibility'];out=Path(output)
    require(lock['version']=='3.5.10'and lock['providerName']=='default'and lock['source']['archive']['digest']=='sha256:'+SOURCE_SHA256,'provider source pin')
    require((b['status'],q['status'])in((('ready','pending'),)if bootstrap else(('built','reproduction-pending'),('qualified','qualified'))),'provider build/platform qualification pending')
    require(q['platform']==current_platform,'build platform mismatch')
    require(q['delivery']=='reproducible-source-build-and-same-run-artifact','provider delivery contract')
    if bootstrap:require(all(q[k]is None for k in('binarySha256','libcryptoSha256','buildReceiptSha256')),'bootstrap cannot replace qualified output')
    else:
        for k in('binarySha256','libcryptoSha256','buildReceiptSha256'):hexstr(q[k],64)
    require(out.is_absolute()and '..'not in out.parts,'absolute build output required')
    require(b['target']=='darwin64-arm64'and b['deploymentTarget']=='15.0'and b['options']==['no-shared','no-module','no-tests','no-docs','no-autoload-config'],'reviewed build configuration')
    require(type(r['sourceDateEpoch'])is int and r['sourceDateEpoch']>0,'source epoch')
    require(r['archiveTimestampPolicy']=='ar-member-date-source-epoch-v1','reviewed archive timestamp policy')
    require(Path(r['prefix']).is_absolute()and '..'not in Path(r['prefix']).parts,'reviewed install prefix')
    paths=dict(sourcePath=str(out/'source'),buildPath=str(out/'build'))
    require(all(r[k]is None for k in paths)if bootstrap else all(r[k]==v for k,v in paths.items()),'reviewed reproducible build paths')
    for k in('perl','make','cc','gpg','gpgv'):
        require(Path(t[k]['path']).is_absolute(),'reviewed tool path');hexstr(t[k]['sha256'],64)
    require(all(Path(t[k]).is_absolute()for k in('sdkroot','developerDir')),'reviewed SDK paths')
    return dict(paths=paths,environment={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','LC_ALL':'C','TZ':'UTC','OPENSSL_CONF':'/dev/null','OPENSSL_MODULES':'/nonexistent/pqc-modules','CC':t['cc']['path'],'SDKROOT':t['sdkroot'],'DEVELOPER_DIR':t['developerDir'],'TMPDIR':str(out/'tmp'),'SOURCE_DATE_EPOCH':str(r['sourceDateEpoch']),'MACOSX_DEPLOYMENT_TARGET':b['deploymentTarget'],'CFLAGS':'-mmacosx-version-min='+b['deploymentTarget'],'LDFLAGS':'-mmacosx-version-min='+b['deploymentTarget']})
def provider_archive_timestamps(path,epoch,expected=None,deadline=None):
    """Normalize only ar member dates; retain and authenticate every other byte."""
    require(type(epoch)is int and 0<epoch<10**12,'archive source epoch')
    if expected is not None:hexstr(expected,64)
    path=Path(path);require(path.is_absolute()and '..'not in path.parts,'absolute archive path')
    parent=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    fd=None
    def timely():require(deadline is None or time.monotonic()<=deadline,'archive normalization deadline')
    def identity(s):return(s.st_dev,s.st_ino,s.st_size)
    try:
        directory=os.fstat(parent)
        require(directory.st_uid==os.geteuid()and not directory.st_mode&0o022,'archive directory owner/mode')
        fd=os.open(path.name,os.O_RDWR|os.O_NOFOLLOW,dir_fd=parent);before=os.fstat(fd)
        require(stat.S_ISREG(before.st_mode)and before.st_uid==os.geteuid()and before.st_nlink==1 and 8<before.st_size<=134217728,'archive file type/size/owner')
        def stable():
            timely();current=os.stat(path.name,dir_fd=parent,follow_symlinks=False)
            require(identity(current)==identity(before)and current.st_nlink==1,'archive file replaced')
            p=path.parent.lstat();require((p.st_dev,p.st_ino)==(directory.st_dev,directory.st_ino),'archive directory replaced')
        def read():
            with os.fdopen(os.dup(fd),'rb')as stream:
                stream.seek(0);body=stream.read(before.st_size+1)
            require(len(body)==before.st_size,'archive length changed');return body
        stable();raw=read();require(raw[:8]==b'!<arch>\n','regular ar archive required')
        canonical=bytearray(raw);offset=8;dates=[];date=str(epoch).encode().ljust(12,b' ')
        while offset<len(raw):
            timely();require(len(dates)<20000 and offset+60<=len(raw),'archive member/header bound')
            header=raw[offset:offset+60]
            require(header[58:]==b'`\n'and all(32<=c<=126 for c in header[:58]),'archive header encoding')
            for field,pattern in((header[16:28],rb'[0-9]+ *'),(header[28:34],rb'[0-9]+ *'),(header[34:40],rb'[0-9]+ *'),(header[40:48],rb'[0-7]+ *'),(header[48:58],rb'[0-9]+ *')):
                require(re.fullmatch(pattern,field),'archive numeric header')
            size=int(header[48:58]);end=offset+60+size
            require(end<=len(raw)and end+(size%2)<=len(raw),'archive member length')
            name=header[:16].rstrip(b' ');require(name,'archive member name')
            if name.startswith(b'#1/'):
                require(re.fullmatch(rb'#1/[1-9][0-9]*',name),'archive extended name')
                n=int(name[3:]);require(n<=4096 and n<=size,'archive extended name length')
                value=raw[offset+60:offset+60+n].rstrip(b'\0')
                require(value and all(32<=c<=126 for c in value),'archive extended name encoding')
            require(size%2==0 or raw[end:end+1]==b'\n','archive member padding')
            dates.append(offset+16);canonical[offset+16:offset+28]=date;offset=end+(size%2)
        require(offset==len(raw)and dates,'complete archive required')
        digest=sha(canonical);require(expected is None or digest==expected,'qualified archive output mismatch')
        # Validate the entire input before touching it. Writes use only the held
        # descriptor; a replaced path is never followed or overwritten.
        stable();now=os.fstat(fd)
        require((now.st_mtime_ns,now.st_ctime_ns)==(before.st_mtime_ns,before.st_ctime_ns),'archive changed during validation')
        for position in dates:
            stable();written=0
            while written<len(date):
                n=os.pwrite(fd,date[written:],position+written);require(n>0,'archive timestamp write');written+=n
        os.fsync(fd);stable();require(sha(read())==digest,'archive normalization identity');stable()
        return dict(policy='ar-member-date-source-epoch-v1',sourceDateEpoch=epoch,bytes=len(raw),members=len(dates),rawSha256=sha(raw),sha256=digest)
    finally:
        if fd is not None:os.close(fd)
        os.close(parent)
def provider_macho(path):
    """Read the real binary's architecture/deployment/linkage without executing it."""
    raw=read_regular(path,134217728);require(len(raw)>=32,'Mach-O header');magic,cpu,subtype,kind,ncmds,size,flags,reserved=struct.unpack_from('<8I',raw)
    require(magic==0xfeedfacf and cpu==0x0100000c and kind==2 and ncmds<=4096 and size<=1048576 and 32+size<=len(raw),'arm64 executable required');pos=32;end=32+size;versions=[];dylibs=[]
    for _ in range(ncmds):
        require(pos+8<=end,'truncated load command');cmd,n=struct.unpack_from('<II',raw,pos);require(n>=8 and n%4==0 and pos+n<=end,'load command bounds');body=raw[pos:pos+n]
        if cmd==0x32:
            require(n>=24,'build-version command');plat,minimum,sdk,tools=struct.unpack_from('<4I',body,8);require(plat==1 and n==24+tools*8,'macOS build-version command');versions.append((minimum,sdk))
        elif cmd==0x24:
            require(n==16,'minimum-version command');versions.append(struct.unpack_from('<II',body,8))
        elif cmd in(0xc,0x80000018,0x8000001f,0x20,0x80000023):
            require(n>=24,'dylib command');offset=struct.unpack_from('<I',body,8)[0];require(24<=offset<n and b'\0'in body[offset:],'dylib path');dylibs.append(body[offset:].split(b'\0',1)[0].decode('ascii'))
        pos+=n
    require(pos==end and len(versions)==1 and versions[0][0]<=0x000f0000 and versions[0][1]>=versions[0][0],'macOS15 deployment target')
    require(dylibs==['/usr/lib/libSystem.B.dylib'],'unexpected provider dynamic linkage')
    def version(n):return '%d.%d.%d'%(n>>16,(n>>8)&255,n&255)
    return dict(architecture='arm64',minimumSystemVersion=version(versions[0][0]),sdk=version(versions[0][1]),dylibs=dylibs)
class Provider:
    def __init__(self,binary):
        self.lockraw=read_regular(HERE/'provider-lock.json',65536);self.lock=json.loads(self.lockraw);self.locksha=sha(self.lockraw);q=self.lock['qualification']
        require(self.lock['version']=='3.5.10' and self.lock['providerName']=='default' and self.lock['source']['archive']['digest']=='sha256:'+SOURCE_SHA256,'provider source pin')
        require(q['status']=='qualified' and self.lock['build']['status']=='qualified','provider qualification pending')
        require(q['platform']=={'system':platform.system(),'machine':platform.machine(),'version':platform.mac_ver()[0]},'provider platform mismatch')
        require(q['delivery']=='reproducible-source-build-and-same-run-artifact','provider delivery contract');hexstr(q['buildReceiptSha256'],64);hexstr(q['libcryptoSha256'],64)
        self.binary=Path(binary);require(self.binary.is_absolute() and not self.binary.is_symlink(),'absolute pinned provider required');require(hashes(self.binary,134217728)['sha256']==hexstr(q['binarySha256'],64),'provider binary mismatch')
    def call(self,args):
        environment={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','HOME':os.environ.get('RUNNER_TEMP','/tmp'),'LC_ALL':'C','TZ':'UTC','OPENSSL_CONF':'/dev/null','OPENSSL_MODULES':'/nonexistent/pqc-modules'}
        result=subprocess.run([str(self.binary),*map(str,args)],env=environment,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120)
        require(result.returncode==0,'provider operation failed');return result.stdout
    def verify(self,alg,spki,message,signature):
        with tempfile.TemporaryDirectory(prefix='pqc-verify-',dir=os.environ.get('RUNNER_TEMP'))as tmp:
            d=Path(tmp);write_new(d/'key.der',spki);write_new(d/'message',message);write_new(d/'signature',signature if alg==ML else raw_to_der(signature))
            args=['pkeyutl','-provider','default','-verify','-rawin']
            if alg==EC:args+=['-digest','sha384']
            self.call(args+['-pubin','-keyform','DER','-inkey',d/'key.der','-in',d/'message','-sigfile',d/'signature'])
    def sign(self,alg,key,message):
        require(Path(key).is_absolute() and stat.S_ISREG(Path(key).lstat().st_mode),'signer key file')
        with tempfile.TemporaryDirectory(prefix='pqc-sign-',dir=os.environ.get('RUNNER_TEMP'))as tmp:
            d=Path(tmp);write_new(d/'message',message);args=['pkeyutl','-provider','default','-sign','-rawin']
            if alg==EC:args+=['-digest','sha384']
            self.call(args+['-inkey',key,'-in',d/'message','-out',d/'signature']);sig=read_regular(d/'signature',8192)
            if alg==EC:sig=der_to_raw(sig,normalize=True)
            require(len(sig)==(4627 if alg==ML else 96),'provider signature length');return sig
def signatures(raw,message,provider):
    s=parse(raw,LIMITS['signatures']);exact(s,('type','schemaVersion','manifestSha384','signatures'))
    require(s['type']=='openclaw.release-boundary-signatures.v1' and s['schemaVersion']==1 and s['manifestSha384']==hashlib.sha384(message).hexdigest(),'signature document identity');require(len(s['signatures'])==2,'both signatures required')
    for k,x in zip(policy()['keys'],s['signatures']):
        exact(x,('algorithm','keyId','signature'));require(x['algorithm']==k['algorithm'] and x['keyId']==k['keyId'],'signature role/key mismatch');sig=unb64(x['signature'],4627 if k['algorithm']==ML else 96)
        provider.verify(k['algorithm'],base64.b64decode(k['spkiDerBase64'],validate=True),message,sig)
def outer(root,env,write=False):
    root=Path(root);checksum=filename(env['CHECKSUM_FILENAME']);rows=[hashes(p)for p in directory(root)if p.name not in (INVENTORY,checksum)]
    inv=dict(schemaVersion=1,repository=REPO,tag=env['TAG'],commit=env['TARGET_SHA'],payloads=[dict(name=x['name'],size=x['length'],sha256=x['sha256'])for x in rows]);ib=(json.dumps(inv,indent=2)+'\n').encode()
    allrows=sorted(rows+[dict(name=INVENTORY,sha256=sha(ib))],key=lambda x:x['name']);sums=''.join(x['sha256']+'  '+x['name']+'\n'for x in allrows).encode()
    require(len(ib)+len(sums)<=LIMITS['controls'],'outer control limit')
    for name,data in ((INVENTORY,ib),(checksum,sums)):
        path=root/name
        if write and not path.exists():write_new(path,data)
        else:require(read_regular(path,LIMITS['controls'])==data,'outer control differs: '+name)
def freeze(root,env,provider):
    root=Path(root);require(not(root/MANIFEST).exists()and not(root/SIGNATURES).exists(),'existing signed controls')
    outer(root,env);rows=content(root,env);ctx=context(env);require(ctx['workflow']['signingProviderLockSha256']==provider.locksha,'signing provider lock')
    for n in (INVENTORY,env['CHECKSUM_FILENAME']):(root/n).unlink()
    msg=canonical(dict(ctx,signedAt=int(time.time()),files=rows));validate_manifest(msg,env);write_new(root/MANIFEST,msg);return msg
def sign(root,env,provider,mlkey,eckey):
    root=Path(root);msg=read_regular(root/MANIFEST,LIMITS['manifest']);validate_manifest(msg,env)
    if(root/SIGNATURES).exists():
        signatures(read_regular(root/SIGNATURES,LIMITS['signatures']),msg,provider);require(content(root,env)==json.loads(msg)['files'],'content changed during reuse');outer(root,env,write=True);return
    require(json.loads(msg)['workflow']['signingProviderLockSha256']==provider.locksha,'new signature must name actual provider');require(content(root,env)==json.loads(msg)['files'],'content changed before signing');entries=[]
    for k,key in zip(policy()['keys'],(mlkey,eckey)):
        sig=provider.sign(k['algorithm'],key,msg);provider.verify(k['algorithm'],base64.b64decode(k['spkiDerBase64']),msg,sig);entries.append(dict(algorithm=k['algorithm'],keyId=k['keyId'],signature=b64(sig)))
    raw=canonical(dict(type='openclaw.release-boundary-signatures.v1',schemaVersion=1,manifestSha384=hashlib.sha384(msg).hexdigest(),signatures=entries));parse(raw,LIMITS['signatures']);write_new(root/SIGNATURES,raw);outer(root,env,write=True)
def authenticate(root,env,provider):
    root=Path(root);raw=read_regular(root/MANIFEST,LIMITS['manifest']);m=validate_manifest(raw,env);sig=read_regular(root/SIGNATURES,LIMITS['signatures']);signatures(sig,raw,provider)
    require(m['files']==content(root,env),'actual content differs');outer(root,env)
    require(m['workflow']['signingProviderLockSha256']in [provider.locksha,*provider.lock.get('acceptedSigningLocks',[])],'unaccepted signing provider')
    return dict(schemaVersion=2,producerRunId=m['workflow']['runId'],producerRunAttempt=m['workflow']['runAttempt'],verificationRunId=env['GITHUB_RUN_ID'],verificationRunAttempt=uint(int(env['GITHUB_RUN_ATTEMPT']),True),finalArtifactId=uint(int(env['PQC_FINAL_ID']),True),manifestSha384=hashlib.sha384(raw).hexdigest(),signatureFileSha256=sha(sig),publicPolicySha256=POLICY_SHA256,signingProviderLockSha256=m['workflow']['signingProviderLockSha256'],verificationProviderLockSha256=provider.locksha,verificationPolicySha256=VERIFICATION_POLICY_SHA256,tagObject=m['tag'].get('object',''),calleeSha=m['workflow']['calleeSha'],manifest=raw.decode(),signatureFile=sig.decode())
def finish(attestation,state,env):
    old=json.loads(read_regular(attestation,LIMITS['receipt']));require(old['schemaVersion']==1 and old['verdict']=='verified','native verification incomplete')
    state=parse(read_regular(state,LIMITS['state']),LIMITS['state']);require(state['verificationRunId']==env['GITHUB_RUN_ID'] and state['verificationRunAttempt']==int(env['GITHUB_RUN_ATTEMPT']),'stale verification state');old.update(state)
    Path(attestation).write_text(json.dumps(old,sort_keys=True,indent=2)+'\n')
def unpack(archive,destination):
    """Bounded streaming flat tar reader, including bounded PAX/GNU long names."""
    archive=Path(archive);require(stat.S_ISREG(archive.lstat().st_mode) and archive.stat().st_size<=LIMITS['compressed'],'transport file/size');dest=Path(destination);dest.mkdir(mode=0o700,parents=False,exist_ok=False);root=dest/'release-assets';root.mkdir(mode=0o700);seen=set();pending={};total=0;headers=0;expanded=0
    try:
        with gzip.open(archive,'rb')as f:
            def read(n):
                nonlocal expanded
                b=f.read(n);expanded+=len(b);require(expanded<=LIMITS['total']+LIMITS['controls']+LIMITS['headers']*(512+LIMITS['extended'])+1048576,'expanded transport limit');require(len(b)==n,'truncated transport');return b
            while True:
                h=read(512)
                if h==b'\0'*512:
                    require(read(512)==b'\0'*512,'tar terminator');tail=f.read(1048577);require(len(tail)<=1048576 and not any(tail),'tar trailing data');break
                headers+=1;require(headers<=LIMITS['headers'],'tar header count');m=tarfile.TarInfo.frombuf(h,'utf-8','strict');size=m.size;require(size>=0,'tar negative size')
                if m.type in (tarfile.XHDTYPE,tarfile.XGLTYPE,tarfile.GNUTYPE_LONGNAME):
                    require(size<=LIMITS['extended'],'extended header limit');data=read(size);read((-size)%512)
                    if m.type==tarfile.GNUTYPE_LONGNAME:pending['path']=data.rstrip(b'\0').decode('utf-8');continue
                    pos=0;attrs={}
                    while pos<len(data):
                        space=data.find(b' ',pos);require(space>pos,'PAX length');n=int(data[pos:space]);require(n>space-pos+2 and pos+n<=len(data)and data[pos+n-1:pos+n]==b'\n','PAX record');k,v=data[space+1:pos+n-1].decode('utf-8').split('=',1);require(k not in attrs and k in ('path','size','mtime','atime','ctime','uid','gid','uname','gname','hdrcharset'),'PAX attribute');attrs[k]=v;pos+=n
                    if m.type==tarfile.XGLTYPE:require(not({'path','size'}&set(attrs)),'global identity override')
                    else:pending.update(attrs)
                    continue
                name=pending.get('path',m.name).rstrip('/');size=int(pending.get('size',str(size)));pending={};require(size>=0,'tar size')
                if name=='release-assets'and m.isdir():require(size==0,'root dir data');continue
                parts=name.split('/');require(len(parts)==2 and parts[0]=='release-assets' and m.isreg()and not m.sparse,'unsafe transport member');n=filename(parts[1]);require(n.casefold()not in seen and len(seen)<LIMITS['files']+4,'duplicate/count transport');seen.add(n.casefold());require(size<=file_limit(n),'transport member limit');total+=size;require(total<=LIMITS['total']+LIMITS['controls'],'transport total')
                fd=os.open(root/n,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                with os.fdopen(fd,'wb')as out:
                    left=size
                    while left:chunk=read(min(left,LIMITS['chunk']));out.write(chunk);left-=len(chunk)
                read((-size)%512)
            require(seen and not pending,'empty/pending transport')
    except BaseException:shutil.rmtree(dest);raise
    return root
def publish_check(root,receipts,env):
    """Non-network publisher gate after independent authenticated receipt checks."""
    require(env['DRY_RUN']=='false','rehearsal cannot publish');ctx=context(env);require(ctx['type']==DOMAIN,'release domain');data=[json.loads(read_regular(p,LIMITS['receipt']))for p in receipts];require(len(data)==3 and {x['verifier']for x in data}=={'arm64','x86_64','runtime-audit'},'three independent receipts')
    policy();lockraw=read_regular(HERE/'provider-lock.json',65536);lock=json.loads(lockraw);require(lock['build']['status']==lock['qualification']['status']=='qualified','publisher provider qualification pending');locksha=sha(lockraw);base=data[0]
    fields=('producerRunId','producerRunAttempt','finalArtifactId','manifestSha384','signatureFileSha256','publicPolicySha256','signingProviderLockSha256','verificationProviderLockSha256','verificationPolicySha256','tagObject','calleeSha','manifest','signatureFile','assetInventory','sha256sums','releaseNotes')
    for x in data:
        require(x['schemaVersion']==2 and x['verdict']=='verified' and x['verificationRunId']==env['GITHUB_RUN_ID'] and x['producerRunId']==env['GITHUB_RUN_ID'],'receipt run/verdict');uint(x['verificationRunAttempt'],True);require(x['verificationRunAttempt']<=int(env['GITHUB_RUN_ATTEMPT']),'future verifier attempt')
        require(all(x[k]==base[k]for k in fields),'receipt disagreement');require(x['verificationProviderLockSha256']==locksha and x['verificationPolicySha256']==VERIFICATION_POLICY_SHA256,'stale verifier policy/provider');require(x['finalArtifactId']==int(env['PQC_FINAL_ID']),'final artifact identity');require(x['publicPolicySha256']==POLICY_SHA256 and x['signingProviderLockSha256']in[locksha,*lock.get('acceptedSigningLocks',[])],'receipt signing policy/provenance')
    raw=read_regular(Path(root)/MANIFEST,LIMITS['manifest']);m=validate_manifest(raw,env);require(raw.decode()==base['manifest'] and hashlib.sha384(raw).hexdigest()==base['manifestSha384'],'publisher manifest');sig=read_regular(Path(root)/SIGNATURES,LIMITS['signatures']);require(sig.decode()==base['signatureFile']and sha(sig)==base['signatureFileSha256'],'publisher signatures');require(m['files']==content(root,env),'publisher actual content');outer(root,env)
    for name,field in ((INVENTORY,'assetInventory'),(env['CHECKSUM_FILENAME'],'sha256sums'),('RELEASE-NOTES.md','releaseNotes')):require(read_regular(Path(root)/name,1048576).decode()==base[field],'publisher control mismatch')
def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=('limits','transport-check','artifact','provider-check','context','freeze','sign','authenticate','finish','unpack','publish-check'));p.add_argument('--root');p.add_argument('--openssl',default=os.environ.get('PQC_OPENSSL'));p.add_argument('--out');p.add_argument('--ml-key');p.add_argument('--ec-key');p.add_argument('--state');p.add_argument('--attestation');p.add_argument('--archive');p.add_argument('--destination');p.add_argument('--receipts',nargs=3);p.add_argument('--kind');p.add_argument('--artifact-id');p.add_argument('--artifact-name');p.add_argument('--artifact-digest');p.add_argument('--role');a=p.parse_args();e=os.environ
    if a.command=='limits':sys.stdout.buffer.write(canonical(LIMITS));return
    if a.command=='transport-check':transport_qualification();return
    if a.command=='artifact':acquire_artifact(a.kind,a.artifact_id,a.artifact_name,a.artifact_digest,a.destination,e,a.role);return
    if a.command=='unpack':unpack(a.archive,a.destination);return
    if a.command=='context':write_new(a.out,canonical(context(e)));return
    if a.command=='finish':finish(a.attestation,a.state,e);return
    if a.command=='publish-check':publish_check(a.root,a.receipts,e);return
    provider=Provider(a.openssl)
    if a.command=='provider-check':policy();return
    if a.command=='freeze':freeze(a.root,e,provider)
    elif a.command=='sign':sign(a.root,e,provider,a.ml_key,a.ec_key)
    elif a.command=='authenticate':write_new(a.out,canonical(authenticate(a.root,e,provider)))
if __name__=='__main__':main()
