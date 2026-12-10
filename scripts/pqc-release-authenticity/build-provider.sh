#!/usr/bin/env bash
# Credential-free offline build. Bootstrap emits evidence, never release authority.
set -euo pipefail
bootstrap=false
tool_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [[ ${1:-} == --acquire-inputs ]]; then
  [[ $# == 2 ]] || exit 2
  export PQC_TOOL_DIR=$tool_dir PQC_SOURCE_OUTPUT=$2
  exec /usr/bin/python3 -B - <<'ACQUIRE'
import importlib.util,json,os,pathlib
tools=pathlib.Path(os.environ['PQC_TOOL_DIR']);spec=importlib.util.spec_from_file_location('pqc_release',tools/'release.py');r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
r.provider_acquire(json.loads((tools/'provider-lock.json').read_text()),os.environ['PQC_SOURCE_OUTPUT'])
ACQUIRE
fi
if [[ ${1:-} == --bootstrap ]]; then bootstrap=true; shift; fi
[[ $# == 3 ]] || { echo 'usage: build-provider.sh [--bootstrap] ARCHIVE PUBLIC_KEYRING EMPTY_OUTPUT_DIR | --acquire-inputs EMPTY_INPUT_DIR' >&2; exit 2; }
export PQC_BUILD_ARCHIVE=$1 PQC_BUILD_KEYRING=$2 PQC_BUILD_OUTPUT=$3 PQC_TOOL_DIR=$tool_dir PQC_BUILD_BOOTSTRAP=$bootstrap
exec /usr/bin/python3 -B - <<'PY'
import copy,hashlib,importlib.util,json,os,pathlib,platform,signal,stat,subprocess,tarfile,time
e=os.environ;tools=pathlib.Path(e['PQC_TOOL_DIR']);raw=(tools/'provider-lock.json').read_bytes();lock=json.loads(raw);b=lock['build'];q=lock['qualification']
spec=importlib.util.spec_from_file_location('pqc_release',tools/'release.py');release=importlib.util.module_from_spec(spec);spec.loader.exec_module(release)
bootstrap=e['PQC_BUILD_BOOTSTRAP']=='true';current=dict(system=platform.system(),machine=platform.machine(),version=platform.mac_ver()[0]);plan=release.provider_build_plan(lock,bootstrap,current,e['PQC_BUILD_OUTPUT']);resource=release.provider_resource_guard(e['PQC_BUILD_OUTPUT'])
def require(x,m):
    if not x:raise SystemExit(m)
def sha(p):
    h=hashlib.sha256()
    with pathlib.Path(p).open('rb')as f:
        for x in iter(lambda:f.read(1048576),b''):h.update(x)
    return h.hexdigest()
t=b['toolchain'];required=('perl','make','cc','sdkroot','developerDir','gpg','gpgv')
require(all(t.get(k)for k in required),'incomplete reviewed toolchain')
for k in ('perl','make','cc','gpg','gpgv'):
    require(pathlib.Path(t[k]['path']).is_absolute()and sha(t[k]['path'])==t[k]['sha256'],'tool hash mismatch: '+k)
sdk=t['sdkSettings'];require(sha(sdk['path'])==sdk['sha256']and pathlib.Path(sdk['path']).stat().st_size==sdk['bytes'],'SDK settings identity')
archive=pathlib.Path(e['PQC_BUILD_ARCHIVE']);keyring=pathlib.Path(e['PQC_BUILD_KEYRING']);out=pathlib.Path(e['PQC_BUILD_OUTPUT'])
require(archive.is_file()and not archive.is_symlink()and archive.stat().st_size==lock['source']['archive']['size'] and sha(archive)==lock['source']['archive']['digest'].split(':')[1],'archive identity')
signature=pathlib.Path(str(archive)+'.asc')
require(sha(keyring)==lock['source']['publicKeyringSha256']and sha(signature)==lock['source']['signature']['digest'].split(':')[1],'source signature/keyring identity')
repro=b['reproducibility'];require(out.parent.is_dir()and not out.parent.is_symlink()and not os.path.lexists(out),'exclusive build output')
out.mkdir(mode=0o700,exist_ok=False);src=out/'source';src.mkdir();build=out/'build';build.mkdir();tmp=out/'tmp';tmp.mkdir();started=time.monotonic();env=plan['environment']
gnupg=tmp/'gnupg';gnupg.mkdir(mode=0o700)
commands=[]
def call(argv,cwd):
    remaining=b['maximumSeconds']-(time.monotonic()-started);require(remaining>0,'build deadline');log=out/('command-%02d.log'%len(commands))
    with log.open('xb')as f:
        proc=subprocess.Popen(argv,cwd=cwd,env=env,stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            while proc.poll()is None:
                require(time.monotonic()-started<=b['maximumSeconds'],'build deadline')
                require(sum(p.stat().st_size for p in out.glob('command-*.log'))<=b['maximumLogBytes'],'build log bound')
                require(sum(p.stat().st_size for p in out.rglob('*')if p.is_file())<=b['maximumBuildBytes'],'build output bound')
                time.sleep(1)
            status=proc.returncode
        except BaseException:
            os.killpg(proc.pid,signal.SIGTERM)
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
            raise
    require(sum(p.stat().st_size for p in out.glob('command-*.log'))<=b['maximumLogBytes'],'build log bound');commands.append(dict(argv=argv,cwd=str(cwd),status=status,log=log.name,sha256=sha(log)));require(status==0,'provider command failed')
call([t['gpgv']['path'],'--homedir',str(gnupg),'--status-fd','1','--keyring',str(keyring),str(signature),str(archive)],out)
status=(out/'command-00.log').read_text();records=[x.split()for x in status.splitlines()if x.startswith('[GNUPG:] VALIDSIG ')]
require(len(records)==1 and records[0][2]==lock['source']['signingSubkeyFingerprint'] and records[0][-1]==lock['source']['signingPrimaryFingerprint'],'source signing fingerprint')
count=total=0;seen=set()
with tarfile.open(archive)as tar:
    for m in tar:
        require(time.monotonic()-started<=b['maximumSeconds'],'source extraction deadline')
        p=pathlib.PurePosixPath(m.name);require(p.parts and p.parts[0]=='openssl-3.5.10'and '..'not in p.parts and not p.is_absolute()and p not in seen,'source path');seen.add(p);dest=src.joinpath(*p.parts)
        if m.isdir():dest.mkdir(parents=True,exist_ok=True);continue
        require(m.isfile()and not m.issym()and not m.islnk(),'source entry type');count+=1;total+=m.size;require(count<=b['maximumSourceFiles']and total<=b['maximumSourceBytes'],'source extraction bound');dest.parent.mkdir(parents=True,exist_ok=True)
        with tar.extractfile(m)as f,dest.open('xb')as o:
            left=m.size
            while left:
                data=f.read(min(left,1048576));require(data,'source truncated');o.write(data);left-=len(data)
        dest.chmod(0o700 if m.mode&0o111 else 0o600)
require(count==b['sourceRegularFiles']and total==b['sourceRegularBytes'],'complete official source inventory')
prefix=pathlib.Path(repro['prefix']);require(prefix.is_absolute(),'reviewed install prefix')
call([t['perl']['path'],str(src/'openssl-3.5.10/Configure'),b['target'],*b['options'],'--prefix='+str(prefix),'--openssldir='+str(prefix/'ssl')],build)
call([t['make']['path'],'-j'+str(b['makeJobs']),'build_sw'],build)
require(sum(p.stat().st_size for p in out.rglob('*')if p.is_file())<=b['maximumBuildBytes'],'build output bound')
binary=build/'apps/openssl';binary_hash=sha(binary)
archive_timestamps=release.provider_archive_timestamps(build/'libcrypto.a',repro['sourceDateEpoch'],None if bootstrap else q['libcryptoSha256'],started+b['maximumSeconds'])
libcrypto_hash=sha(build/'libcrypto.a');require(libcrypto_hash==archive_timestamps['sha256'],'normalized archive identity');linkage=release.provider_macho(binary)
if not bootstrap:require(binary_hash==q['binarySha256']and libcrypto_hash==q['libcryptoSha256'],'qualified output mismatch')
call([str(binary),'version','-a'],build);version=(out/('command-%02d.log'%(len(commands)-1))).read_text()
call([str(binary),'list','-providers','-verbose'],build);providers=(out/('command-%02d.log'%(len(commands)-1))).read_text()
call([str(binary),'list','-signature-algorithms'],build);algorithms=(out/('command-%02d.log'%(len(commands)-1))).read_text()
require(version.startswith('OpenSSL 3.5.10 ')and 'default'in providers and 'ML-DSA-87'in algorithms and 'ECDSA'in algorithms,'selected provider capability')
receipt=dict(schemaVersion=1,mode='bootstrap'if bootstrap else'reproduction',providerLockSha256=hashlib.sha256(raw).hexdigest(),sourceArchiveSha256=sha(archive),sourceFiles=count,sourceBytes=total,binarySha256=binary_hash,libcryptoSha256=libcrypto_hash,archiveTimestamps=archive_timestamps,platform=current,linkage=linkage,resourceObservation=resource,configuration=dict(configdataSha256=sha(build/'configdata.pm'),makefileSha256=sha(build/'Makefile'),toolchain=t,environment=env,paths=plan['paths']),commands=commands)
(out/'build-receipt.json').write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n')
if bootstrap or q['status']=='reproduction-pending':
    candidate=copy.deepcopy(lock);candidate['build']['status']='qualified';candidate['build']['reproducibility'].update(plan['paths']);candidate['qualification'].update(status='qualified',binarySha256=binary_hash,libcryptoSha256=libcrypto_hash,buildReceiptSha256=sha(out/'build-receipt.json'))
    (out/'provider-lock.candidate.json').write_text(json.dumps(candidate,sort_keys=True,indent=2)+'\n')
PY
