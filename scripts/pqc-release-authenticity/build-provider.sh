#!/usr/bin/env bash
# Credential-free, offline source build. The reviewed lock must be qualified first.
set -euo pipefail
[[ $# == 3 ]] || { echo 'usage: build-provider.sh ARCHIVE PUBLIC_KEYRING EMPTY_OUTPUT_DIR' >&2; exit 2; }
tool_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
export PQC_BUILD_ARCHIVE=$1 PQC_BUILD_KEYRING=$2 PQC_BUILD_OUTPUT=$3 PQC_TOOL_DIR=$tool_dir
exec /usr/bin/python3 - <<'PY'
import hashlib,json,os,pathlib,platform,signal,stat,subprocess,tarfile,time
e=os.environ;tools=pathlib.Path(e['PQC_TOOL_DIR']);raw=(tools/'provider-lock.json').read_bytes();lock=json.loads(raw);b=lock['build'];q=lock['qualification']
def require(x,m):
    if not x:raise SystemExit(m)
def sha(p):
    h=hashlib.sha256()
    with pathlib.Path(p).open('rb')as f:
        for x in iter(lambda:f.read(1048576),b''):h.update(x)
    return h.hexdigest()
require(b['status']=='qualified' and q['status']=='qualified','provider build/platform qualification pending')
require(q['platform']==dict(system=platform.system(),machine=platform.machine(),version=platform.mac_ver()[0]),'build platform mismatch')
t=b['toolchain'];required=('perl','make','cc','sdkroot','developerDir','gpg','gpgv')
require(all(t.get(k)for k in required),'incomplete reviewed toolchain')
for k in ('perl','make','cc','gpg','gpgv'):
    require(pathlib.Path(t[k]['path']).is_absolute()and sha(t[k]['path'])==t[k]['sha256'],'tool hash mismatch: '+k)
archive=pathlib.Path(e['PQC_BUILD_ARCHIVE']);keyring=pathlib.Path(e['PQC_BUILD_KEYRING']);out=pathlib.Path(e['PQC_BUILD_OUTPUT'])
require(archive.is_file()and not archive.is_symlink()and archive.stat().st_size==lock['source']['archive']['size'] and sha(archive)==lock['source']['archive']['digest'].split(':')[1],'archive identity')
signature=pathlib.Path(str(archive)+'.asc')
require(sha(keyring)==lock['source']['publicKeyringSha256']and sha(signature)==lock['source']['signature']['digest'].split(':')[1],'source signature/keyring identity')
repro=b['reproducibility'];require(type(repro['sourceDateEpoch'])is int and repro['sourceDateEpoch']>0 and str(out/'source')==repro['sourcePath']and str(out/'build')==repro['buildPath'],'reviewed reproducible build paths/epoch')
out.mkdir(mode=0o700,exist_ok=False);src=out/'source';src.mkdir();build=out/'build';build.mkdir();tmp=out/'tmp';tmp.mkdir();started=time.monotonic();env={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','LC_ALL':'C','TZ':'UTC','OPENSSL_CONF':'/dev/null','OPENSSL_MODULES':'/nonexistent/pqc-modules','CC':t['cc']['path'],'SDKROOT':t['sdkroot'],'DEVELOPER_DIR':t['developerDir'],'TMPDIR':str(tmp),'SOURCE_DATE_EPOCH':str(repro['sourceDateEpoch'])}
gnupg=tmp/'gnupg';gnupg.mkdir(mode=0o700)
commands=[]
def call(argv,cwd):
    remaining=b['maximumSeconds']-(time.monotonic()-started);require(remaining>0,'build deadline');log=out/('command-%02d.log'%len(commands))
    with log.open('xb')as f:
        proc=subprocess.Popen(argv,cwd=cwd,env=env,stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            while proc.poll()is None:
                require(time.monotonic()-started<=b['maximumSeconds'],'build deadline')
                require(sum(p.stat().st_size for p in out.rglob('*')if p.is_file())<=b['maximumBuildBytes'],'build output bound')
                time.sleep(1)
            status=proc.returncode
        except BaseException:
            os.killpg(proc.pid,signal.SIGTERM)
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
            raise
    commands.append(dict(argv=argv,cwd=str(cwd),status=status,log=log.name,sha256=sha(log)));require(status==0,'provider command failed')
call([t['gpgv']['path'],'--homedir',str(gnupg),'--status-fd','1','--keyring',str(keyring),str(signature),str(archive)],out)
status=(out/'command-00.log').read_text();records=[x.split()for x in status.splitlines()if x.startswith('[GNUPG:] VALIDSIG ')]
require(len(records)==1 and records[0][2]==lock['source']['signingSubkeyFingerprint'] and records[0][-1]==lock['source']['signingPrimaryFingerprint'],'source signing fingerprint')
count=total=0
with tarfile.open(archive)as tar:
    for m in tar:
        p=pathlib.PurePosixPath(m.name);require(p.parts and p.parts[0]=='openssl-3.5.10'and '..'not in p.parts and not p.is_absolute(),'source path');dest=src.joinpath(*p.parts)
        if m.isdir():dest.mkdir(parents=True,exist_ok=True);continue
        require(m.isfile()and not m.issym()and not m.islnk(),'source entry type');count+=1;total+=m.size;require(count<=b['maximumSourceFiles']and total<=b['maximumSourceBytes'],'source extraction bound');dest.parent.mkdir(parents=True,exist_ok=True)
        with tar.extractfile(m)as f,dest.open('xb')as o:
            left=m.size
            while left:
                data=f.read(min(left,1048576));require(data,'source truncated');o.write(data);left-=len(data)
        dest.chmod(0o700 if m.mode&0o111 else 0o600)
prefix=pathlib.Path(repro['prefix']);require(prefix.is_absolute(),'reviewed install prefix')
call([t['perl']['path'],str(src/'openssl-3.5.10/Configure'),b['target'],*b['options'],'--prefix='+str(prefix),'--openssldir='+str(prefix/'ssl')],build)
call([t['make']['path'],'-j'+str(b['makeJobs']),'build_sw'],build)
require(sum(p.stat().st_size for p in out.rglob('*')if p.is_file())<=b['maximumBuildBytes'],'build output bound')
require(sha(build/'apps/openssl')==q['binarySha256']and sha(build/'libcrypto.a')==q['libcryptoSha256'],'qualified output mismatch')
receipt=dict(schemaVersion=1,providerLockSha256=hashlib.sha256(raw).hexdigest(),sourceArchiveSha256=sha(archive),sourceFiles=count,sourceBytes=total,binarySha256=sha(build/'apps/openssl'),libcryptoSha256=sha(build/'libcrypto.a'),platform=q['platform'],commands=commands)
(out/'build-receipt.json').write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n')
PY
