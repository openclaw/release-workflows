#!/usr/bin/env python3
"""Source-owned parser tests; --openssl additionally runs genuine synthetic-key crypto."""
import argparse
import base64
import copy
import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import struct
import tarfile
import tempfile
import unittest
from unittest import mock
import warnings
import zipfile
import zlib

ROOT=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('pqc_release',ROOT/'pqc-release-authenticity/release.py')
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
args=argparse.ArgumentParser();args.add_argument('--openssl');args.add_argument('--provider-lock');args.add_argument('--scratch');args.add_argument('--public-fixtures');args.add_argument('--provider-archive-fixtures');OPTIONS,REST=args.parse_known_args()
if OPTIONS.provider_lock and not OPTIONS.openssl:args.error('--provider-lock requires --openssl')

def rejected(call):
    try:call()
    except (ValueError,AssertionError,OSError,KeyError,TypeError,json.JSONDecodeError,tarfile.TarError,RecursionError,struct.error,zlib.error):return
    raise AssertionError('invalid input accepted')
def synthetic_raw_public_key(key,der):
    # Derive the complete algorithm prefix from the accepted public-policy SPKI.
    # ML-DSA-87 has a 22-byte prefix; the P-384 SPKI has a 23-byte prefix.
    original=base64.b64decode(key['spkiDerBase64'],validate=True);size=key['rawPublicBytes'];prefix=original[:-size]
    r.require(der.startswith(prefix)and len(der)==len(prefix)+size,'synthetic SPKI encoding')
    return der[len(prefix):]
def env():
    return dict(VERSION='4.9.11',TAG='v4.9.11',TARGET_SHA='96905c52e4231e8ee3b004500ffbafeb5ca3e7c0',DRY_RUN='false',TAG_OBJECT='05bd677778c68e4e37959d7030a1d0e2d31422a5',APP_NAME='Peekaboo',CLI_ARCHIVE_PREFIX='peekaboo-macos',CLI_BINARY_NAME='peekaboo',NPM_PACK_SCRIPT='scripts/build-npm-package.sh',CHECKSUM_FILENAME='checksums.txt',GITHUB_REPOSITORY=r.REPO,GITHUB_REPOSITORY_ID=str(r.REPO_ID),GITHUB_WORKFLOW_REF=r.REPO+'/.github/workflows/release.yml@refs/heads/main',GITHUB_WORKFLOW_SHA='a'*40,GITHUB_RUN_ID='101',GITHUB_RUN_ATTEMPT='3',PQC_CALLEE_SHA='b'*40,PQC_PRODUCER_ATTEMPT='1',PQC_PACKAGE_ID='201',PQC_SIGNER_ID='202',PQC_INPUTS_ID='203',PQC_FINAL_ID='204')
def rows(e):return [dict(name=n,length=0,sha256=hashlib.sha256(b'').hexdigest(),sha384=hashlib.sha384(b'').hexdigest())for n in sorted(r.expected_names(e))]
def manifest(e):return dict(r.context(e),signedAt=1,files=rows(e))
def archive(path,entries,fmt=tarfile.PAX_FORMAT):
    with tarfile.open(path,'w:gz',format=fmt)as tf:
        for name,data,kind in entries:
            t=tarfile.TarInfo(name);t.type=kind;t.size=len(data)if kind==tarfile.REGTYPE else 0;t.mode=0o600
            if kind==tarfile.SYMTYPE:t.linkname='/tmp/escape'
            tf.addfile(t,io.BytesIO(data)if t.size else None)

class ParserTests(unittest.TestCase):
    def test_real_selected_public_policy(self):
        p=r.policy();self.assertEqual(p['signatureRequirement'],'ALL');self.assertEqual([x['algorithm']for x in p['keys']],list(r.ALGORITHMS));self.assertEqual(hashlib.sha256((r.HERE/'policy.json').read_bytes()).hexdigest(),'74f1f1782a28a6d23cf9ec1d8dbac0c1207ce4bc10c4af1c3dce3ac7647c0651')
    def test_synthetic_spki_uses_the_complete_real_prefix(self):
        for key,prefix_bytes in zip(r.policy()['keys'],(22,23)):
            der=base64.b64decode(key['spkiDerBase64']);raw=synthetic_raw_public_key(key,der)
            self.assertEqual(len(der)-len(raw),prefix_bytes);self.assertEqual(r.sha(raw),key['rawPublicSha256'])
            for bad in(der[:-1],der+b'\0',bytes([der[0]^1])+der[1:]):rejected(lambda:synthetic_raw_public_key(key,bad))
    def test_canonical_parser(self):
        self.assertEqual(r.parse(b'{"a":1}',32),{'a':1})
        for raw in (b'{"a":1,"a":2}',b'{ "a":1}',b'{"a":1.0}',b'{"a":true}',b'{"a":null}',b'{"a":-1}',b'{"a":9007199254740992}',b'\xef\xbb\xbf{}',b'{"a":"\\u0061"}',b'{"a":"\\n"}',b'['*12+b'0'+b']'*12):
            with self.subTest(raw=raw):rejected(lambda:r.parse(raw,65536))
        rejected(lambda:r.parse(b'{"a":1}',6))
        for n in (4095,4096):r.parse(r.canonical({'a':'x'*n}),5000)
        rejected(lambda:r.parse(r.canonical({'a':'x'*4097}),5000))
        r.parse(r.canonical({'signature':'A'*6172}),16384)
        rejected(lambda:r.parse(r.canonical({'signature':'A'*6173}),16384))
    def test_manifest_identity_and_limits(self):
        e=env();m=manifest(e);r.validate_manifest(r.canonical(m),e)
        for key,value in [('sourceCommit','c'*40),('version','4.9.12'),('type',r.REHEARSAL),('signedAt',-1)]:
            bad=copy.deepcopy(m);bad[key]=value;rejected(lambda:r.validate_manifest(r.canonical(bad),e))
        for key,value in [('repository',{'id':1,'name':r.REPO}),('tag',{'name':e['TAG'],'object':'c'*40}),('files',list(reversed(m['files'])) )]:
            bad=copy.deepcopy(m);bad[key]=value;rejected(lambda:r.validate_manifest(r.canonical(bad),e))
        bad=copy.deepcopy(m);bad['workflow']['runAttempt']=3;rejected(lambda:r.validate_manifest(r.canonical(bad),e))
        bad=copy.deepcopy(m);bad['files'][0]['length']=r.file_limit(bad['files'][0]['name'])+1;rejected(lambda:r.validate_manifest(r.canonical(bad),e))
        e['DRY_RUN']='true';rehearsal=manifest(e);self.assertNotIn('object',rehearsal['tag']);r.validate_manifest(r.canonical(rehearsal),e)
        rejected(lambda:r.validate_manifest(r.canonical(m),e))
    def test_exact_parser_byte_and_manifest_aggregate_boundaries(self):
        for cap in (r.LIMITS['manifest'],r.LIMITS['signatures']):
            obj={str(i):'x'*4000 for i in range(cap//4000)};obj['last']='';room=cap-len(r.canonical(obj));obj['last']='x'*room
            self.assertEqual(len(r.canonical(obj)),cap);r.parse(r.canonical(obj),cap)
            obj['last']+='x';rejected(lambda:r.parse(r.canonical(obj),cap))
        e=env();m=manifest(e);binary=[x for x in m['files']if r.file_limit(x['name'])==r.LIMITS['asset']]
        self.assertGreaterEqual(len(binary),5)
        for x in binary[:4]:x['length']=r.LIMITS['asset']
        r.validate_manifest(r.canonical(m),e)
        binary[4]['length']=1;rejected(lambda:r.validate_manifest(r.canonical(m),e));binary[4]['length']=0
        binary[0]['length']+=1;rejected(lambda:r.validate_manifest(r.canonical(m),e))
        bad=manifest(e);bad['files']*=4;rejected(lambda:r.validate_manifest(r.canonical(bad),e))
    def test_streaming_file_boundary(self):
        with tempfile.TemporaryDirectory()as td:
            p=Path(td)/'payload';p.write_bytes(b'123');self.assertEqual(r.hashes(p,3)['length'],3)
            p.write_bytes(b'1234');rejected(lambda:r.hashes(p,3))
            p.unlink();p.symlink_to('/dev/null');rejected(lambda:r.hashes(p,3))
    def test_filename_and_exact_roles(self):
        r.filename('a'*255)
        for n in ('a'*256,'../a','a/b','a.','a\\b','é','a\x00b'):rejected(lambda:r.filename(n))
        self.assertEqual(len(r.expected_names(env())),10)
        e=env();e['CLI_BINARY_NAME']='';e['NPM_PACK_SCRIPT']='';self.assertEqual(len(r.expected_names(e)),6)
    def test_ecdsa_encoding(self):
        for x,y in ((1,1),(r.N-1,r.N//2)):
            raw=x.to_bytes(48,'big')+y.to_bytes(48,'big');self.assertEqual(r.der_to_raw(r.raw_to_der(raw)),raw)
        for raw in (b'\0'*96,b'\1'*95,(1).to_bytes(48,'big')+(r.N//2+1).to_bytes(48,'big')):rejected(lambda:r.raw_to_der(raw))
        good=r.raw_to_der((1).to_bytes(48,'big')+(2).to_bytes(48,'big'))
        for der in (good+b'\0',b'\x30\x81'+good[1:],b'\x30\x07\x02\x02\x00\x01\x02\x01\x02'):rejected(lambda:r.der_to_raw(der))
    def test_bounded_flat_transport(self):
        with tempfile.TemporaryDirectory()as td:
            p=Path(td);a=p/'a.tgz';archive(a,[('release-assets/'+'a'*255,b'x',tarfile.REGTYPE)]);out=r.unpack(a,p/'ok');self.assertEqual((out/('a'*255)).read_bytes(),b'x')
            for i,entries in enumerate(([('release-assets/../escape',b'x',tarfile.REGTYPE)],[('release-assets/a',b'',tarfile.SYMTYPE)],[('release-assets/A',b'a',tarfile.REGTYPE),('release-assets/a',b'b',tarfile.REGTYPE)],[('other/a',b'x',tarfile.REGTYPE)])):
                bad=p/('bad%d.tgz'%i);archive(bad,entries);dest=p/('bad%d'%i);rejected(lambda:r.unpack(bad,dest));self.assertFalse(dest.exists())
            old=r.LIMITS['asset'];r.LIMITS['asset']=3
            try:archive(p/'size.tgz',[('release-assets/a',b'1234',tarfile.REGTYPE)]);rejected(lambda:r.unpack(p/'size.tgz',p/'oversize'))
            finally:r.LIMITS['asset']=old
    def test_real_release_headroom(self):
        # Accepted official Peekaboo v4.9.11 metadata, not a generated workload.
        self.assertGreaterEqual(r.LIMITS['asset'],49590389*10);self.assertGreaterEqual(r.LIMITS['total'],192183343*10)
        self.assertGreaterEqual(r.LIMITS['appcast'],43179*90);self.assertEqual(r.LIMITS['filename'],255)
    def test_unqualified_provider_fails_before_execution(self):
        lock=json.loads((r.HERE/'provider-lock.json').read_text())
        for build,status in(('ready','pending'),('built','reproduction-pending'),('qualified','pending'),('built','qualified')):
            pending=copy.deepcopy(lock);pending['build']['status']=build;pending['qualification']['status']=status
            with self.subTest(build=build,status=status),mock.patch.object(r,'read_regular',return_value=r.canonical(pending)),mock.patch.object(r,'hashes',side_effect=AssertionError('binary accessed before qualification')),mock.patch.object(r.subprocess,'run',side_effect=AssertionError('provider executed before qualification')):
                with self.assertRaisesRegex(ValueError,'provider qualification pending'):r.Provider('/does/not/exist')

def zip_bytes(entries,descriptor=False):
    class Sink(io.BytesIO):
        def seek(self,*args):raise io.UnsupportedOperation('streaming ZIP')
    out=Sink()if descriptor else io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore',UserWarning)
        with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED)as z:
            for name,data,mode in entries:
                info=zipfile.ZipInfo(name);info.create_system=3;info.external_attr=mode<<16;info.compress_type=zipfile.ZIP_DEFLATED;z.writestr(info,data)
    return out.getvalue()
def mutate_zip(raw,local=None,central=None):
    b=bytearray(raw);c=b.index(b'PK\x01\x02')
    for offset,fmt,value in local or():struct.pack_into(fmt,b,offset,value)
    for offset,fmt,value in central or():struct.pack_into(fmt,b,c+offset,value)
    return bytes(b)

class TransportTests(unittest.TestCase):
    def test_exact_zip_digest_stream_crc_and_atomic_promotion(self):
        for descriptor in(False,True):
            with self.subTest(descriptor=descriptor),tempfile.TemporaryDirectory()as td:
                p=Path(td);data=zip_bytes([('a',b'payload',stat.S_IFREG|0o644),('b',b'',stat.S_IFREG|0o600)],descriptor);archive=p/'body.zip';archive.write_bytes(data)
                r.extract_artifact(archive,p/'out',{'a':7,'b':1},r.sha(data),len(data));self.assertEqual((p/'out/a').read_bytes(),b'payload');self.assertEqual((p/'out/b').read_bytes(),b'');self.assertTrue(stat.S_ISREG((p/'out/a').lstat().st_mode));self.assertEqual(stat.S_IMODE((p/'out/a').stat().st_mode),0o600)
                rejected(lambda:r.extract_artifact(archive,p/'out',{'a':7,'b':1},r.sha(data),len(data)));self.assertEqual((p/'out/a').read_bytes(),b'payload');self.assertEqual(list(p.glob('.pqc-artifact-*')),[])
    def test_compressed_digest_precedes_zip_parsing(self):
        with tempfile.TemporaryDirectory()as td:
            p=Path(td);a=p/'body.zip';a.write_bytes(b'not a ZIP')
            with self.assertRaisesRegex(ValueError,'compressed artifact digest'):r.extract_artifact(a,p/'out',{'a':10},'0'*64,a.stat().st_size)
            self.assertFalse((p/'out').exists())
    def test_malformed_zip_rejected_without_destination(self):
        regular=stat.S_IFREG|0o600;good=zip_bytes([('a',b'123',regular)])
        cases={
            'traversal':zip_bytes([('../escape',b'x',regular)]),'absolute':zip_bytes([('/a',b'x',regular)]),'nested':zip_bytes([('a/b',b'x',regular)]),'backslash':zip_bytes([('a\\b',b'x',regular)]),'trailing-dot':zip_bytes([('a.',b'x',regular)]),
            'duplicate':zip_bytes([('a',b'x',regular),('a',b'y',regular)]),'case':zip_bytes([('a',b'x',regular),('A',b'y',regular)]),'extra':zip_bytes([('a',b'x',regular),('b',b'y',regular)]),'missing':zip_bytes([]),
            'link':zip_bytes([('a',b'target',stat.S_IFLNK|0o777)]),'fifo':zip_bytes([('a',b'x',stat.S_IFIFO|0o600)]),'directory':zip_bytes([('a/',b'',stat.S_IFDIR|0o700)]),
            'crc':mutate_zip(good,[(14,'<I',0)],[(16,'<I',0)]),'length':mutate_zip(good,[(22,'<I',4)],[(24,'<I',4)]),'encrypted':mutate_zip(good,[(6,'<H',1)],[(8,'<H',1)]),'method':mutate_zip(good,[(8,'<H',12)],[(10,'<H',12)]),'zip64':mutate_zip(good,[(4,'<H',45)],[(6,'<H',45)]),
            'declared-bomb':mutate_zip(good,[(22,'<I',0xffffffff)],[(24,'<I',0xffffffff)]),'prefix':b'junk'+good,'trailing':good+b'junk','truncated':good[:-1],'truncated-descriptor':zip_bytes([('a',b'123',regular)],True)[:-25]}
        with tempfile.TemporaryDirectory()as td:
            p=Path(td)
            for label,data in cases.items():
                with self.subTest(label=label):
                    a=p/(label+'.zip');a.write_bytes(data);dest=p/(label+'-out');rejected(lambda:r.extract_artifact(a,dest,{'a':16},r.sha(data),len(data)));self.assertFalse(dest.exists());self.assertFalse((p/'escape').exists());self.assertEqual(list(p.glob('.pqc-artifact-*')),[])
    def test_compressed_and_expanded_resource_limits(self):
        with tempfile.TemporaryDirectory()as td:
            p=Path(td);a=p/'body.zip';data=zip_bytes([('a',b'\0'*1048576,stat.S_IFREG|0o600)]);a.write_bytes(data);rejected(lambda:r.extract_artifact(a,p/'out',{'a':16},r.sha(data),len(data)));self.assertFalse((p/'out').exists())
            data=zip_bytes([('a',b'1234',stat.S_IFREG|0o600)]);a.write_bytes(data);r.extract_artifact(a,p/'single',{'a':4},r.sha(data),len(data),True);self.assertEqual((p/'single').read_bytes(),b'1234');rejected(lambda:r.extract_artifact(a,p/'single',{'a':4},r.sha(data),len(data),True));rejected(lambda:r.extract_artifact(a,p/'wrong-size',{'a':4},r.sha(data),len(data)+1,True))
    def test_exact_identity_replacement_and_successful_earlier_attempt(self):
        e={**env(), 'PQC_RUN_HEAD_SHA':'c'*40,'CLI_BUILD_SCRIPT':'build-cli.sh'};name='sparkle-release-assets-101-1';digest='d'*64;data=dict(id=201,name=name,expired=False,digest='sha256:'+digest,size_in_bytes=123,workflow_run=dict(id=101,head_sha=e['PQC_RUN_HEAD_SHA']))
        identity=r.artifact_identity(data,'package','201',name,digest,e);self.assertEqual(identity['attempt'],1)
        run=dict(id=101,run_attempt=1,head_sha=e['PQC_RUN_HEAD_SHA'],referenced_workflows=[dict(path=r.CALLEE+'@'+e['PQC_CALLEE_SHA'],sha=e['PQC_CALLEE_SHA'])]);jobs=[dict(name='Caller / '+identity['job'],status='completed',conclusion='success',run_attempt=1)];r.artifact_producer(identity,run,jobs,e)
        for field,value in [('id',202),('name','sparkle-release-assets-101-2'),('expired',True),('digest','sha256:'+'e'*64),('size_in_bytes',10**15),('workflow_run',dict(id=102,head_sha=e['PQC_RUN_HEAD_SHA']))]:
            bad=copy.deepcopy(data);bad[field]=value;rejected(lambda:r.artifact_identity(bad,'package','201',name,digest,e))
        for value in ('0','-1','201x','0201','9007199254740992'):rejected(lambda:r.artifact_identity(data,'package',value,name,digest,e))
        bad=copy.deepcopy(run);bad['referenced_workflows'][0]['path']=r.CALLEE+'@main';rejected(lambda:r.artifact_producer(identity,bad,jobs,e));rejected(lambda:r.artifact_producer(identity,run,jobs*2,e));badjobs=copy.deepcopy(jobs);badjobs[0]['conclusion']='failure';rejected(lambda:r.artifact_producer(identity,run,badjobs,e))
        self.assertEqual(set(r.transport_spec('raw',e)[2]),{'app.zip','cli.tar.gz','build-toolchain.json'});self.assertIn('LICENSE',r.transport_spec('inputs',e)[2]);e['CLI_BUILD_SCRIPT']='';self.assertNotIn('LICENSE',r.transport_spec('inputs',e)[2])
    def test_observed_host_policy_and_credential_boundary(self):
        host='productionresultssa3.blob.core.windows.net';self.assertEqual(r.transport_qualification(),[host]);self.assertFalse(r.ARTIFACT_TRANSPORT['strictCollectorComplete'])
        calls=[]
        class Connection:
            def __init__(self,hostname,*args,**kwargs):self.hostname=hostname
            def request(self,method,path,headers):calls.append((self.hostname,method,path,headers))
            def getresponse(self):return object()
            def close(self):pass
        with mock.patch.object(r.http.client,'HTTPSConnection',Connection):
            client=r.ArtifactHTTP('synthetic-token',[host]);client.response('https://api.github.com/repos/openclaw/Peekaboo/actions/artifacts/1/zip');client.response('https://'+host+'/public?opaque=fixture')
            for url in('http://'+host+'/a','https://unobserved.blob.core.windows.net/a','https://'+host+':443/a','https://user@'+host+'/a','https://'+host+'/a#fragment'):
                rejected(lambda:client.response(url))
        self.assertEqual(len(calls),2);self.assertEqual(calls[0][3]['Authorization'],'Bearer synthetic-token');self.assertNotIn('Authorization',calls[1][3]);self.assertEqual(calls[1][3]['Accept-Encoding'],'identity')
        with mock.patch.dict(r.ARTIFACT_TRANSPORT,{'status':'pending'}):
            with self.assertRaisesRegex(ValueError,'qualification pending'):r.transport_qualification()

class ProviderBootstrapTests(unittest.TestCase):
    def test_actual_resource_boundary_precedes_acquisition(self):
        required=5368709120
        with tempfile.TemporaryDirectory()as td:
            parent=Path(td).resolve();out=parent/'provider';s=parent.stat();lock=json.loads((r.HERE/'provider-lock.json').read_text())
            def space(n):return mock.Mock(f_bavail=n//4096,f_frsize=4096)
            with mock.patch.object(r.os,'fstatvfs',return_value=space(required))as observed:
                receipt=r.provider_resource_guard(out);self.assertEqual(receipt,dict(directory=str(parent),device=s.st_dev,inode=s.st_ino,availableBytes=required,requiredBytes=required));observed.assert_called_once();self.assertFalse(out.exists())
            with mock.patch.object(r.os,'fstatvfs',return_value=space(required-4096)),mock.patch.object(r.urllib.request,'build_opener')as network:
                with self.assertRaisesRegex(ValueError,'5 GiB available'):r.provider_acquire(lock,out)
                network.assert_not_called();self.assertFalse(out.exists())
            out.mkdir();rejected(lambda:r.provider_resource_guard(out));out.rmdir();link=parent/'alias';link.symlink_to(parent,target_is_directory=True);rejected(lambda:r.provider_resource_guard(link/'provider'))
    def test_exact_source_acquisition_plan(self):
        lock=json.loads((r.HERE/'provider-lock.json').read_text());plan=r.provider_source_requests(lock);self.assertEqual(len(plan),3);self.assertEqual(plan[0][2],53337293)
        for field,value in(('browser_download_url','https://example.invalid/source'),('size',67108865),('digest','sha256:'+'0'*64)):
            bad=copy.deepcopy(lock);bad['source']['archive'][field]=value;rejected(lambda:r.provider_source_requests(bad))
    def test_bootstrap_is_distinct_from_release_use(self):
        lock=json.loads((r.HERE/'provider-lock.json').read_text());lock['build']['status']='ready';lock['build']['reproducibility'].update(sourcePath=None,buildPath=None);lock['qualification'].update(status='pending',binarySha256=None,libcryptoSha256=None,buildReceiptSha256=None);out='/tmp/pqc-provider-plan';current=lock['qualification']['platform'];plan=r.provider_build_plan(lock,True,current,out)
        self.assertEqual(plan['paths'],dict(sourcePath=out+'/source',buildPath=out+'/build'));self.assertEqual(plan['environment']['MACOSX_DEPLOYMENT_TARGET'],'15.0');self.assertEqual(plan['environment']['CC'],lock['build']['toolchain']['cc']['path'])
        rejected(lambda:r.provider_build_plan(lock,False,current,out));rejected(lambda:r.Provider('/does/not/exist'))
        bad=copy.deepcopy(lock);bad['qualification']['binarySha256']='a'*64;rejected(lambda:r.provider_build_plan(bad,True,current,out))
        bad=copy.deepcopy(lock);bad['build']['deploymentTarget']='27.0';rejected(lambda:r.provider_build_plan(bad,True,current,out))
        bad=copy.deepcopy(lock);bad['build']['options'].append('shared');rejected(lambda:r.provider_build_plan(bad,True,current,out))
        rejected(lambda:r.provider_build_plan(lock,True,{**current,'machine':'x86_64'},out))
        qualified=copy.deepcopy(lock);qualified['build']['status']='qualified';qualified['build']['reproducibility'].update(plan['paths']);qualified['qualification'].update(status='qualified',binarySha256='a'*64,libcryptoSha256='b'*64,buildReceiptSha256='c'*64)
        r.provider_build_plan(qualified,False,current,out);rejected(lambda:r.provider_build_plan(qualified,True,current,out));rejected(lambda:r.provider_build_plan(qualified,False,current,out+'-other'))
        awaiting=copy.deepcopy(qualified);awaiting['build']['status']='built';awaiting['qualification']['status']='reproduction-pending';r.provider_build_plan(awaiting,False,current,out);rejected(lambda:r.provider_build_plan(awaiting,True,current,out))
    def test_macho_deployment_and_linkage_parser(self):
        def image(minimum=0x000f0000,cpu=0x0100000c,library=b'/usr/lib/libSystem.B.dylib',duplicate=False):
            version=struct.pack('<6I',0x32,24,1,minimum,0x001b0000,0);name=library+b'\0';size=(24+len(name)+7)&~7;dylib=struct.pack('<6I',0xc,size,24,0,0,0)+name+b'\0'*(size-24-len(name));commands=version*(2 if duplicate else 1)+dylib
            return struct.pack('<8I',0xfeedfacf,cpu,0,2,3 if duplicate else 2,len(commands),0,0)+commands
        with tempfile.TemporaryDirectory()as td:
            p=Path(td)/'binary';p.write_bytes(image());self.assertEqual(r.provider_macho(p)['minimumSystemVersion'],'15.0.0')
            for body in(image(minimum=0x00100000),image(cpu=0x01000007),image(library=b'/tmp/hostile.dylib'),image(duplicate=True),image()[:-1]):
                p.write_bytes(body);rejected(lambda:r.provider_macho(p))

class ProviderArchiveTests(unittest.TestCase):
    epoch=1796135111
    @staticmethod
    def member(name,payload,date=1):
        name=name.encode()+b'\0';body=name+payload
        header=(('#1/'+str(len(name))).ljust(16)+str(date).ljust(12)+'501'.ljust(6)+'20'.ljust(6)+'100644'.ljust(8)+str(len(body)).ljust(10)+'`\n').encode()
        return header+body+(b'\n'if len(body)%2 else b'')
    def archive(self,date=1):return b'!<arch>\n'+self.member('__.SYMDEF SORTED',b'symbols',date)+self.member('object.o',b'object payload',date)
    def test_timestamp_only_normalization_and_full_hash(self):
        raw=self.archive();expected=self.archive(self.epoch)
        with tempfile.TemporaryDirectory()as td:
            p=Path(td).resolve()/'libcrypto.a';p.write_bytes(raw)
            receipt=r.provider_archive_timestamps(p,self.epoch,r.sha(expected))
            self.assertEqual(p.read_bytes(),expected);self.assertEqual(receipt,dict(policy='ar-member-date-source-epoch-v1',sourceDateEpoch=self.epoch,bytes=len(raw),members=2,rawSha256=r.sha(raw),sha256=r.sha(expected)))
            self.assertEqual(r.provider_archive_timestamps(p,self.epoch,r.sha(expected))['sha256'],r.sha(expected))
            changed=raw.replace(b'object payload',b'changedpayload');p.write_bytes(changed)
            with self.assertRaisesRegex(ValueError,'qualified archive output mismatch'):r.provider_archive_timestamps(p,self.epoch,r.sha(expected))
            self.assertEqual(p.read_bytes(),changed)
    def test_complete_archive_validation_before_write(self):
        raw=self.archive();bad=[b'!<thin>\n'+raw[8:],raw[:30],raw[:-1],raw+b'x',raw[:24]+b'x'+raw[25:],raw[:66]+b'xx'+raw[68:],raw[:56]+b'9999999999'+raw[66:],raw[:8]+b'#1/4097'.ljust(16)+raw[24:]]
        odd=b'!<arch>\n'+self.member('x',b'y');self.assertEqual(odd[-1:],b'\n');bad.append(odd[:-1]+b'x')
        with tempfile.TemporaryDirectory()as td:
            p=Path(td).resolve()/'libcrypto.a'
            for body in bad:
                with self.subTest(length=len(body),sha=r.sha(body)):
                    p.write_bytes(body);rejected(lambda:r.provider_archive_timestamps(p,self.epoch));self.assertEqual(p.read_bytes(),body)
            p.write_bytes(raw)
            for epoch in(0,-1,10**12,'1',True):rejected(lambda:r.provider_archive_timestamps(p,epoch))
            rejected(lambda:r.provider_archive_timestamps(p,self.epoch,deadline=0));self.assertEqual(p.read_bytes(),raw)
    def test_archive_replacement_and_links_fail_closed(self):
        raw=self.archive();expected=r.sha(self.archive(self.epoch));real_write=os.pwrite
        with tempfile.TemporaryDirectory()as td:
            root=Path(td).resolve();p=root/'libcrypto.a';p.write_bytes(raw);alias=root/'alias.a';alias.symlink_to(p)
            rejected(lambda:r.provider_archive_timestamps(alias,self.epoch,expected));alias.unlink();os.link(p,alias);rejected(lambda:r.provider_archive_timestamps(p,self.epoch,expected));alias.unlink()
            moved=root/'original.a';replacement=b'replacement must survive';swapped=False
            def replace(fd,data,offset):
                nonlocal swapped
                if not swapped:p.rename(moved);p.write_bytes(replacement);swapped=True
                return real_write(fd,data,offset)
            with mock.patch.object(r.os,'pwrite',side_effect=replace):
                with self.assertRaisesRegex(ValueError,'archive file replaced'):r.provider_archive_timestamps(p,self.epoch,expected)
            self.assertTrue(swapped);self.assertEqual(p.read_bytes(),replacement)
    @unittest.skipUnless(OPTIONS.provider_archive_fixtures,'retained authentic provider archives explicitly required')
    def test_retained_whole_libraries_and_changed_object(self):
        fixtures=json.loads(Path(OPTIONS.provider_archive_fixtures).read_text());lock=json.loads((r.HERE/'provider-lock.json').read_text());expected=lock['qualification']['libcryptoSha256'];epoch=lock['build']['reproducibility']['sourceDateEpoch'];date=str(epoch).encode().ljust(12,b' ')
        self.assertEqual(fixtures['canonicalSha256'],expected);self.assertEqual(fixtures['sourceDateEpoch'],epoch);self.assertEqual(len(fixtures['archives']),2)
        with tempfile.TemporaryDirectory()as td:
            p=Path(td).resolve()/'libcrypto.a'
            for item in fixtures['archives']:
                raw=Path(item['path']).read_bytes();self.assertEqual(len(raw),item['bytes']);self.assertEqual(r.sha(raw),item['sha256']);self.assertNotEqual(r.sha(raw),expected)
                p.write_bytes(raw);receipt=r.provider_archive_timestamps(p,epoch,expected);normalized=p.read_bytes();self.assertEqual(r.sha(normalized),expected);self.assertEqual(receipt['members'],len(fixtures['dateOffsets']))
                restored=bytearray(normalized)
                for offset in fixtures['dateOffsets']:
                    self.assertTrue(raw[offset:offset+12].strip().isdigit());self.assertEqual(normalized[offset:offset+12],date);restored[offset:offset+12]=raw[offset:offset+12]
                self.assertEqual(bytes(restored),raw,'every non-timestamp byte is preserved')
                mutation=fixtures['objectPayloadMutationOffset'];self.assertNotIn(mutation,{x+i for x in fixtures['dateOffsets']for i in range(12)});changed=bytearray(raw);changed[mutation]^=1;p.write_bytes(changed)
                with self.assertRaisesRegex(ValueError,'qualified archive output mismatch'):r.provider_archive_timestamps(p,epoch,expected)
                self.assertEqual(p.read_bytes(),changed,'rejected whole-library mismatch is not rewritten')

@unittest.skipUnless(OPTIONS.openssl,'genuine provider explicitly required')
class RealProviderTests(unittest.TestCase):
    def test_both_algorithms_and_actual_content(self):
        parent=Path(OPTIONS.scratch).resolve()if OPTIONS.scratch else None
        if parent:parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='pqc-secretless-',dir=parent)as td:
            d=Path(td);keys=[];public=copy.deepcopy(r.policy());original_here=r.HERE
            if OPTIONS.provider_lock:
                raw=Path(OPTIONS.provider_lock).read_bytes();candidate=json.loads(raw);base=json.loads((r.HERE/'provider-lock.json').read_bytes());expected=copy.deepcopy(base)
                expected['build']['status']='qualified';expected['build']['reproducibility'].update({k:candidate['build']['reproducibility'][k]for k in('sourcePath','buildPath')})
                expected['qualification'].update({k:candidate['qualification'][k]for k in('status','binarySha256','libcryptoSha256','buildReceiptSha256')})
                self.assertEqual(candidate,expected,'candidate changes only actual qualification outputs')
                output=str(Path(candidate['build']['reproducibility']['buildPath']).parent);r.provider_build_plan(candidate,False,dict(system=r.platform.system(),machine=r.platform.machine(),version=r.platform.mac_ver()[0]),output)
                controls=d/'provider-controls';controls.mkdir();(controls/'provider-lock.json').write_bytes(raw);(controls/'policy.json').write_bytes((r.HERE/'policy.json').read_bytes());r.HERE=controls
            try:provider=r.Provider(str(Path(OPTIONS.openssl).resolve()))
            finally:r.HERE=original_here
            for k,alg in zip(public['keys'],r.ALGORITHMS):
                key=d/('ml.pem'if alg==r.ML else 'ec.pem')
                command=['genpkey','-provider','default','-algorithm','ML-DSA-87']if alg==r.ML else ['genpkey','-provider','default','-algorithm','EC','-pkeyopt','ec_paramgen_curve:P-384']
                provider.call(command+['-out',key]);key.chmod(0o600);der=provider.call(['pkey','-provider','default','-in',key,'-pubout','-outform','DER']);raw=synthetic_raw_public_key(k,der)
                k.update(spkiDerBase64=r.b64(der),spkiSha256=r.sha(der),rawPublicSha256=r.sha(raw),keyId=hashlib.sha384(alg.encode()+b'\0'+raw).hexdigest());keys.append(key)
                message=b'actual source-owned dual-provider test';sig=provider.sign(alg,key,message);provider.verify(alg,der,message,sig)
                rejected(lambda:provider.verify(alg,der,message+b'!',sig));bad=bytearray(sig);bad[-1]^=1;rejected(lambda:provider.verify(alg,der,message,bytes(bad)))
            # A test-local public-policy binding permits genuine synthetic signatures;
            # the production file/constant and actual custody public identities stay unchanged.
            previous=(r.HERE,r.POLICY_SHA256);policyraw=r.canonical(public);(d/'policy.json').write_bytes(policyraw);(d/'provider-lock.json').write_bytes(provider.lockraw);r.HERE=d;r.POLICY_SHA256=r.sha(policyraw)
            try:
                r.policy();e=env();e['PQC_SIGNING_LOCK']=provider.locksha;root=d/'release-assets';root.mkdir()
                for name in r.expected_names(e):(root/name).write_bytes(('synthetic content '+name).encode())
                r.outer(root,e,write=True);message=r.freeze(root,e,provider);r.sign(root,e,provider,*keys);state=r.authenticate(root,e,provider)
                self.assertEqual(state['producerRunAttempt'],1);self.assertEqual(state['verificationRunAttempt'],3)
                # Exercise each independent role's upgraded receipt and the real
                # publisher rehash. Native Apple/Sparkle verification remains its
                # separate existing suite; this supplies that suite's verdict input.
                receipts=[]
                for role in('arm64','x86_64','runtime-audit'):
                    statefile=d/(role+'-state.json');statefile.write_bytes(r.canonical(r.authenticate(root,e,provider)))
                    attestation=d/(role+'-receipt.json');attestation.write_text(json.dumps(dict(schemaVersion=1,verdict='verified',verifier=role,assetInventory=(root/r.INVENTORY).read_text(),sha256sums=(root/e['CHECKSUM_FILENAME']).read_text(),releaseNotes=(root/'RELEASE-NOTES.md').read_text())))
                    r.finish(attestation,statefile,e);receipts.append(attestation)
                r.publish_check(root,receipts,e)
                rejected(lambda:r.publish_check(root,receipts[:2],e))
                changed=json.loads(receipts[0].read_text());changed['finalArtifactId']+=1;receipts[0].write_text(json.dumps(changed));rejected(lambda:r.publish_check(root,receipts,e));changed['finalArtifactId']-=1;receipts[0].write_text(json.dumps(changed))
                before=(root/r.SIGNATURES).read_bytes();(root/e['CHECKSUM_FILENAME']).unlink();r.sign(root,e,provider,*keys);self.assertEqual(before,(root/r.SIGNATURES).read_bytes());self.assertEqual(message,(root/r.MANIFEST).read_bytes())
                target=root/'RELEASE-NOTES.md';original=target.read_bytes();target.write_bytes(original+b'!');rejected(lambda:r.authenticate(root,e,provider));rejected(lambda:r.publish_check(root,receipts,e));target.write_bytes(original)
                sig=json.loads(before);sig['signatures'].pop();(root/r.SIGNATURES).write_bytes(r.canonical(sig));rejected(lambda:r.authenticate(root,e,provider));(root/r.SIGNATURES).write_bytes(before)
                e['DRY_RUN']='true';rejected(lambda:r.authenticate(root,e,provider));rejected(lambda:r.publish_check(root,receipts,e))
            finally:r.HERE,r.POLICY_SHA256=previous

if __name__=='__main__':unittest.main(argv=[__file__,*REST])
