#!/usr/bin/env python3
"""Sync shared Sparkle pins, the reviewed runtime source loader and checkout helpers."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat

ROOT=Path(__file__).resolve().parent.parent
FILES=('release.py','policy.json','provider-lock.json','build-provider.sh')
EXPECTED_COPIES=9
SPARKLE_ARCHIVES = {
    '2.10.0': 'c2bf58aa8387266ac179357b1415d6f2635f044da8be41042af32425dae6da0c',
    '2.10.1': '1a856d2a9edb8e628de88121d7be04cf0e2167f8641650b78fca00b14244cf27',
    '2.11.1': 'd1ab0b72bb04127d1bc3c530a65521a69399149c772d18937e4b5a18a73ade98',
}
BOOTSTRAP_TEMPLATE=r'''// BEGIN PQC-SOURCE-BOOTSTRAP
const crypto=require('node:crypto'),{execFileSync}=require('node:child_process');
const files=__SOURCE_MANIFEST__;
const check=(ok,message)=>{if(!ok)throw new Error(message);};
const hash=(algorithm,bytes)=>crypto.createHash(algorithm).update(bytes).digest('hex');
const {data:run}=await github.rest.actions.getWorkflowRun({...context.repo,run_id:context.runId});
const prefix='openclaw/release-workflows/.github/workflows/release-sparkle-app-v2.yml@';
const refs=(run.referenced_workflows||[]).filter(x=>x.path?.startsWith(prefix));
check(String(run.id)===String(context.runId)&&run.repository?.full_name===context.repo.owner+'/'+context.repo.repo,'source run identity');
check(refs.length===1&&/^[0-9a-f]{40}$/.test(refs[0].sha)&&refs[0].path===prefix+refs[0].sha,'source callee must be immutable');
const commit=refs[0].sha,expected=process.env.PQC_EXPECTED_CALLEE_SHA||'';
check(process.env.PQC_SOURCE_FIRST_JOB==='true'?expected==='':/^[0-9a-f]{40}$/.test(expected)&&commit===expected,'validated source callee changed');
const receipt=JSON.stringify({repository:'openclaw/release-workflows',commit,files})+'\n';
// Open every directory/file relative to an already-open, no-follow directory.
// The interpreter runs only this reviewed inline installer, never fetched code.
const installer=String.raw`
import base64,hashlib,json,os,re,stat,sys
def require(ok,message):
    if not ok:raise RuntimeError(message)
raw=sys.stdin.buffer.read(6291457);require(len(raw)<=6291456,'source installer input bound');q=json.loads(raw)
files=q['files'];require(len(files)==4 and len({x['name']for x in files})==4,'source file set')
for x in files:require(re.fullmatch(r'[A-Za-z0-9.-]+',x['name']) and 0<x['bytes']<=1048576,'source manifest bounds')
receipt=q['receipt'].encode();require(len(receipt)<=8192,'source receipt bound')
root=os.path.realpath(os.environ['RUNNER_TEMP']);rfd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW);rs=os.fstat(rfd)
def same(a,b):return(a.st_dev,a.st_ino)==(b.st_dev,b.st_ino)
def stable():
    s=os.stat(root,follow_symlinks=False);require(stat.S_ISDIR(s.st_mode)and same(s,rs),'source root replaced')
require(stat.S_ISDIR(rs.st_mode)and rs.st_uid==os.geteuid()and not rs.st_mode&0o022,'unsafe runner temporary directory')
def directory():
    fd=os.open('pqc-tools',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=rfd);s=os.fstat(fd)
    require(s.st_uid==os.geteuid()and not s.st_mode&0o222,'unsafe reviewed source directory');return fd,s
def read(fd,name,length):
    f=os.open(name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=fd)
    try:
        s=os.fstat(f);require(stat.S_ISREG(s.st_mode)and s.st_uid==os.geteuid()and s.st_nlink==1 and not s.st_mode&0o222 and s.st_size==length,'unsafe reviewed source file')
        with os.fdopen(f,'rb',closefd=False)as stream:b=stream.read(length+1)
        require(len(b)==length and same(s,os.stat(name,dir_fd=fd,follow_symlinks=False)),'source file replaced');return b
    finally:os.close(f)
def verified(x,b):
    return len(b)==x['bytes']and hashlib.sha256(b).hexdigest()==x['sha256']and hashlib.sha1(b'blob '+str(len(b)).encode()+bytes([0])+b).hexdigest()==x['gitBlob']
def inspect():
    fd,ds=directory()
    try:
        require(sorted(os.listdir(fd))==sorted([x['name']for x in files]+['.source-identity.json']),'unexpected reviewed source files')
        for x in files:require(verified(x,read(fd,x['name'],x['bytes'])),'reviewed source digest')
        require(read(fd,'.source-identity.json',len(receipt))==receipt,'reviewed source receipt')
        stable();require(same(ds,os.stat('pqc-tools',dir_fd=rfd,follow_symlinks=False)),'source directory replaced')
    finally:os.close(fd)
try:
    stable()
    try:os.stat('pqc-tools',dir_fd=rfd,follow_symlinks=False);exists=True
    except FileNotFoundError:exists=False
    if exists:inspect()
    elif q['mode']=='install':
        bodies={x['name']:base64.b64decode(q['contents'][x['name']],validate=True)for x in files}
        for x in files:require(verified(x,bodies[x['name']]),'reviewed source digest')
        os.mkdir('pqc-tools',0o700,dir_fd=rfd);d=os.open('pqc-tools',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=rfd);ds=os.fstat(d)
        try:
            for name,b in list(bodies.items())+[('.source-identity.json',receipt)]:
                stable();require(same(ds,os.stat('pqc-tools',dir_fd=rfd,follow_symlinks=False)),'source directory replaced')
                f=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400,dir_fd=d)
                try:
                    with os.fdopen(f,'wb',closefd=False)as stream:stream.write(b);stream.flush();os.fsync(f)
                finally:os.close(f)
            os.fchmod(d,0o500)
        finally:os.close(d)
        inspect();exists=True
    else:require(q['mode']=='inspect','source installer mode')
    print(json.dumps({'present':exists}))
finally:os.close(rfd)
`;
function installed(mode,contents){return JSON.parse(execFileSync('python3',['-I','-c',installer],{input:JSON.stringify({mode,files,receipt,contents}),encoding:'utf8',timeout:60000,maxBuffer:65536,env:{PATH:'/usr/bin:/bin:/usr/sbin:/sbin',RUNNER_TEMP:process.env.RUNNER_TEMP,LC_ALL:'C',TZ:'UTC'}})).present;}
if(installed('inspect')){core.setOutput('sha',commit);return;}
const contents=new Map();
for(const f of files){
  check(/^[A-Za-z0-9.-]+$/.test(f.name)&&Number.isSafeInteger(f.bytes)&&f.bytes>0&&f.bytes<=1048576,'source manifest bounds');
  const url='https://raw.githubusercontent.com/openclaw/release-workflows/'+commit+'/scripts/pqc-release-authenticity/'+f.name;
  let response;
  for(let attempt=0;attempt<3;attempt++){
    response=await fetch(url,{redirect:'error',headers:{'Accept-Encoding':'identity'},signal:AbortSignal.timeout(60000)});
    if(![500,502,503,504].includes(response.status)||attempt===2)break;
    await response.body?.cancel();await new Promise(resolve=>setTimeout(resolve,[1000,3000][attempt]));
  }
  check(response.status===200&&response.url===url,'reviewed public source response');
  const encoded=response.headers.get('content-encoding'),length=response.headers.get('content-length');
  check(!encoded||encoded==='identity','encoded reviewed source');check(length===null||(/^[0-9]+$/.test(length)&&Number(length)===f.bytes),'reviewed source declared length');
  const chunks=[];let size=0;
  for await(const chunk of response.body){const b=Buffer.from(chunk);size+=b.length;check(size<=f.bytes,'reviewed source exceeds bound');chunks.push(b);}
  const raw=Buffer.concat(chunks);check(size===f.bytes&&hash('sha256',raw)===f.sha256&&hash('sha1',Buffer.concat([Buffer.from('blob '+size+'\0'),raw]))===f.gitBlob,'reviewed source digest');contents.set(f.name,raw);
}
check(installed('install',Object.fromEntries([...contents].map(([name,raw])=>[name,raw.toString('base64')]))),'reviewed source installation');core.setOutput('sha',commit);
// END PQC-SOURCE-BOOTSTRAP'''

def manifest():
    result=[]
    for name in FILES:
        path=ROOT/'scripts/pqc-release-authenticity'/name
        assert stat.S_ISREG(path.lstat().st_mode),'nonregular canonical source: '+name
        raw=path.read_bytes();assert 0<len(raw)<=1048576,'canonical source size: '+name
        result.append(dict(name=name,bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),gitBlob=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()))
    return result

def bootstrap():
    return BOOTSTRAP_TEMPLATE.replace('__SOURCE_MANIFEST__',json.dumps(manifest(),separators=(',',':')))

def synchronize(text,check=False):
    pattern=re.compile(r'(?m)^( *)// BEGIN PQC-SOURCE-BOOTSTRAP\n.*?^\1// END PQC-SOURCE-BOOTSTRAP$',re.S)
    matches=list(pattern.finditer(text));assert len(matches)==EXPECTED_COPIES,'unexpected source bootstrap count'
    def replacement(m):
        indent=m.group(1);return '\n'.join(indent+x if x else '' for x in bootstrap().splitlines())
    updated=pattern.sub(replacement,text)
    updated=synchronize_credentials(updated,6)
    if check:assert updated==text,'stale reviewed source bootstrap'
    return updated

def synchronize_credentials(text,expected):
    for mode,name in [('PREPARE','prepare-checkout-credentials.py'),('CLEANUP','remove-checkout-credentials.py')]:
        credential=ROOT/'scripts'/name
        assert stat.S_ISREG(credential.lstat().st_mode),'nonregular checkout lifecycle source'
        body=credential.read_text().rstrip('\n')
        assert 0<len(body.encode())<=32768,'checkout lifecycle source bound'
        begin='# BEGIN CHECKOUT-CREDENTIAL-'+mode;end='# END CHECKOUT-CREDENTIAL-'+mode
        lifecycle=re.compile(r'(?m)^( *)'+begin+r'\n.*?^\1'+end+r'$',re.S)
        assert len(list(lifecycle.finditer(text)))==expected//2,'unexpected checkout lifecycle count'
        def credential_replacement(m):
            return '\n'.join(m.group(1)+line if line else '' for line in (begin+'\n'+body+'\n'+end).splitlines())
        text=lifecycle.sub(credential_replacement,text)
    return text

def synchronize_sparkle_pins(text):
    versions = ','.join(map(repr, SPARKLE_ARCHIVES))
    gate = r"require\(e\['SPARKLE_VERSION'\] in \([^)\n]+\), 'unsupported checksum-pinned Sparkle version'\)"
    text, count = re.subn(gate, f"require(e['SPARKLE_VERSION'] in ({versions}), 'unsupported checksum-pinned Sparkle version')", text)
    if count != 5:
        raise ValueError('unexpected Sparkle contract count')

    cases = r'(?m)^( +)case "\$SPARKLE_VERSION" in\n(?:\1  [0-9.]+\) sha=[a-f0-9]{64} ;;\n)+(?=\1  \*\) )'
    def render(match):
        indent = match[1]
        return indent + 'case "$SPARKLE_VERSION" in\n' + ''.join(
            f'{indent}  {version}) sha={digest} ;;\n' for version, digest in SPARKLE_ARCHIVES.items())
    text, count = re.subn(cases, render, text)
    if count != 1:
        raise ValueError('unexpected Sparkle archive case count')
    return text

def main():
    p=argparse.ArgumentParser();p.add_argument('--check',action='store_true');a=p.parse_args()
    for name in ('release-sparkle-app.yml', 'release-sparkle-app-v2.yml'):
        path = ROOT / '.github/workflows' / name
        old = path.read_text()
        new = synchronize_sparkle_pins(old)
        if name == 'release-sparkle-app-v2.yml':
            new = synchronize(new, a.check)
        if old != new:
            if a.check:
                raise SystemExit('stale Sparkle tools in ' + name)
            path.write_text(new)
    path=ROOT/'.github/workflows/ci.yml';old=path.read_text();new=synchronize_credentials(old,6)
    if a.check:assert new==old,'stale CI checkout lifecycle source'
    elif new!=old:path.write_text(new)
if __name__=='__main__':main()
