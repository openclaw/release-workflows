#!/usr/bin/env node
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { readFileSync, mkdtempSync, mkdirSync, writeFileSync, rmSync, symlinkSync, chmodSync, unlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { loadWorkflow, workflowStep } from './workflow-source.cjs';
const require=createRequire(import.meta.url);
const v1=loadWorkflow('release-sparkle-app.yml'),v2=loadWorkflow('release-sparkle-app-v2.yml');
const step=(w,job,name)=>workflowStep(w,job,'name',name);
const call=v2.on?.workflow_call??v2.true.workflow_call;
const AsyncFunction=Object.getPrototypeOf(async function(){}).constructor;
const sha=b=>createHash('sha256').update(b).digest('hex');

test('provider bootstrap is a separate credential-free manual CI route',()=>{
  const ci=loadWorkflow('ci.yml'),dispatch=(ci.on??ci.true).workflow_dispatch.inputs;
  assert.deepEqual(dispatch['pqc-provider-proof'].options,['none','bootstrap','reproduce']);
  for(const name of ['validate','action-integration','swift-keychain-lifecycle','macos-architecture','homebrew-preflight-integration'])assert.match(ci.jobs[name].if,/github.event_name != 'workflow_dispatch'/);
  for(const name of ['pqc-qualification-fixture','pqc-qualification-transport'])assert.match(ci.jobs[name].if,/pqc-provider-proof == 'none'/);
  const job=ci.jobs['pqc-qualification-native-arm64'];assert.equal(job['runs-on'],'xcode-27');assert.deepEqual(job.permissions,{contents:'read'});assert.equal(job.environment,undefined);assert.doesNotMatch(JSON.stringify(job),/secrets\./);
  assert.match(job.if,/!inputs.pqc-qualification/);assert.match(job.if,/pqc-source-sha == github.sha/);assert.match(job.if,/github.repository == 'openclaw\/release-workflows'/);
  assert.equal(job.steps.find(s=>s.id==='source-checkout').with['persist-credentials'],false);
  const acquire=step(ci,'pqc-qualification-native-arm64','Acquire pinned public provider inputs').run;
  assert.match(acquire,/build-provider\.sh --acquire-inputs/);
  assert.match(step(v2,'provider-build','Acquire exact public source and reproduce qualified provider').run,/build-provider\.sh" --acquire-inputs/);
  const proof=step(ci,'pqc-qualification-native-arm64','Prove both signatures and actual release content with disposable keys').run;assert.match(proof,/--provider-lock/);assert.match(proof,/test-pqc-release-authenticity\.py --openssl/);
  const upload=step(ci,'pqc-qualification-native-arm64','Retain exact public provider outputs');assert.doesNotMatch(upload.with.path,/pqc-secretless|\.pem/);assert.match(upload.with.path,/build-receipt\.json/);assert.match(upload.with.path,/provider-lock\.candidate\.json/);
});

test('provider CI passes optional arguments on the native Bash',()=>{
  const ci=loadWorkflow('ci.yml'),job='pqc-qualification-native-arm64';
  const build=step(ci,job,'Build the selected credential-free provider proof').run;
  const proof=step(ci,job,'Prove both signatures and actual release content with disposable keys').run;
  for(const [kind,mode,candidate] of [['build','bootstrap',false],['build','reproduce',false],['proof','bootstrap',true],['proof','reproduce',true],['proof','reproduce',false],['build','invalid',false],['proof','invalid',false]]){
    const dir=mkdtempSync(path.join(tmpdir(),'pqc-provider-args '));
    try{
      const runner=path.join(dir,'runner temp'),capture=path.join(dir,'argv');
      mkdirSync(path.join(dir,'scripts/pqc-release-authenticity'),{recursive:true});
      mkdirSync(path.join(dir,'bin'));mkdirSync(path.join(runner,'pqc-build'),{recursive:true});
      const recorder='#!/bin/bash\nset -euo pipefail\nprintf \'%s\\0\' "$@" > "$PQC_CAPTURE"\n';
      writeFileSync(path.join(dir,'scripts/pqc-release-authenticity/build-provider.sh'),recorder);
      writeFileSync(path.join(dir,'bin/python3'),recorder,{mode:0o700});
      const lock=path.join(runner,'pqc-build/provider-lock.candidate.json');
      if(candidate)writeFileSync(lock,'{}\n');
      const result=spawnSync('/bin/bash',['--noprofile','--norc','-c',kind==='build'?build:proof],{cwd:dir,encoding:'utf8',timeout:10000,env:{...process.env,PATH:path.join(dir,'bin')+':/usr/bin:/bin',BASH_ENV:'/dev/null',ENV:'/dev/null',RUNNER_TEMP:runner,PQC_PROVIDER_MODE:mode,PQC_CAPTURE:capture}});
      assert.ifError(result.error);
      if(mode==='invalid'){assert.equal(result.status,2);assert.throws(()=>readFileSync(capture),{code:'ENOENT'});continue;}
      assert.equal(result.status,0,result.stderr);
      const actual=readFileSync(capture,'utf8').split('\0');assert.equal(actual.pop(),'');
      const expected=kind==='build'?[...(mode==='bootstrap'?['--bootstrap']:[]),path.join(runner,'pqc-source-input/openssl-3.5.10.tar.gz'),path.join(runner,'pqc-source-input/pubkeys.gpg'),path.join(runner,'pqc-build')]:['-B','scripts/test-pqc-release-authenticity.py','--openssl',path.join(runner,'pqc-build/build/apps/openssl'),...(candidate?['--provider-lock',lock]:[]),'--scratch',path.join(runner,'pqc-secretless')];
      assert.deepEqual(actual,expected,kind+' '+mode+' candidate='+candidate);
    }finally{rmSync(dir,{recursive:true,force:true});}
  }
});

test('v2 remains opt-in and preserves native release boundaries',()=>{
  assert.equal(v2.permissions&&Object.keys(v2.permissions).length,0);
  assert.deepEqual(v2.jobs.verify.strategy,v1.jobs.verify.strategy);
  for(const job of ['sign','pqc-sign','verify'])assert.deepEqual(v2.jobs[job].permissions,{actions:'read'});
  for(const job of ['sign','pqc-sign'])assert.equal(v2.jobs[job].environment,'${{ inputs.signing-environment }}');
  for(const [name,job]of Object.entries(v2.jobs)){
    if(!['sign','pqc-sign'].includes(name))assert.doesNotMatch(JSON.stringify(job),/secrets\./);
    if(['sign','pqc-sign','verify','provider-build'].includes(name))assert.doesNotMatch(JSON.stringify(job),/actions\/checkout@/);
    for(const s of job.steps)if(s.uses)assert.match(s.uses,/@[a-f0-9]{40}$/);
  }
  assert.deepEqual(Object.keys(call.secrets).sort(),[...Object.keys((v1.on??v1.true).workflow_call.secrets),'PQC_RELEASE_MLDSA87_PRIVATE_KEY_PEM','PQC_RELEASE_P384_PRIVATE_KEY_PEM'].sort());
  for(const [job,name]of [['validate','Resolve protected release target'],['validate','Verify release tag signature'],['sign','Sign app inside out and notarize release payload'],['sign','Restore signing keychain'],['handoff','Dispatch and await downstream workflows']])assert.deepEqual(step(v2,job,name),step(v1,job,name));
  for(const job of ['tag','draft','publish','handoff','closeout'])assert.match(v2.jobs[job].if,/!inputs.dry-run/);
  assert.match(v2.jobs['pqc-sign'].if,/always\(\).*inputs.dry-run/);
  assert.match(step(v2,'validate','Require reviewed provider qualification and selected caller').run,/qualification pending/);
  assert.match(step(v2,'validate','Require reviewed provider qualification and selected caller').run,/REQUIRE_SIGNED_TAG.*true/);
});

test('provider path is bound only where the runner context is available',()=>{
  for(const job of Object.values(v2.jobs)){
    assert.equal(job.env?.PQC_OPENSSL,undefined);
    assert.doesNotMatch(JSON.stringify(job.env??{}),/\$\{\{\s*runner\./);
  }
  for(const[job,name,command]of[
    ['pqc-sign','Bound and freeze canonical manifest before keys','freeze'],
    ['pqc-sign','Sign identical canonical bytes with both selected keys','sign'],
    ['verify','Verify inventory, Sparkle signature, sealed app, DMG, and CLI','authenticate'],
  ])assert.ok(step(v2,job,name).run.includes('release.py" '+command+' --openssl "$RUNNER_TEMP/pqc-provider/openssl" --root'));
  for(const job of ['pqc-sign','verify'])assert.match(step(v2,job,'Check complete same-run provider identity').run,/provider-check --openssl "\$RUNNER_TEMP\/pqc-provider\/openssl"/);
});

test('v2 uses only the bounded release payload reader while v1 retains its reader',()=>{
  for(const job of Object.values(v2.jobs)){
    assert.doesNotMatch(JSON.stringify(job),/payload\.py/);
    assert.ok(!job.steps.some(s=>s.name==='Prepare safe release transport reader'));
  }
  for(const job of ['draft','verify','closeout']){
    const legacy=v1.jobs[job].steps.map(s=>s.run??'').join('\n');
    assert.equal([...legacy.matchAll(/# BEGIN payload\.py/g)].length,1);
    assert.match(legacy,/python3 "\$RUNNER_TEMP\/sparkle-tools\/payload\.py"/);
    const steps=v2.jobs[job].steps;
    const reader=steps.findIndex(s=>s.run?.includes('release.py" unpack --archive sparkle-release-assets.tar.gz --destination "$RUNNER_TEMP/sparkle-payload"'));
    const transport=steps.findIndex(s=>s.run?.includes('release.py" artifact --kind final '));
    const tools=steps.findIndex(s=>s.name==='Prepare complete reviewed PQ release tools');
    assert.ok(tools>=0&&tools<transport&&transport<reader,job+' authenticates before bounded unpack');
  }
});

test('all native roles authenticate content before archive execution and bind upgraded receipts',()=>{
  const body=step(v2,'verify','Verify inventory, Sparkle signature, sealed app, DMG, and CLI').run;
  assert.ok(body.indexOf('release.py" authenticate')<body.indexOf('tar -xzf'));
  assert.ok(body.indexOf('release.py" authenticate')<body.indexOf('sparkle.cjs" verify'));
  assert.ok(body.indexOf('release.py" finish')>body.indexOf("verdict='verified'"));
  assert.match(JSON.stringify(v2.jobs.verify),/needs\.pqc-sign\.outputs\.artifact-id/);
  assert.match(JSON.stringify(v2.jobs.verify),/verified-sparkle-.*github\.run_attempt/);
  const sign=step(v2,'pqc-sign','Sign identical canonical bytes with both selected keys');
  assert.match(sign.run,/trap .*rm -rf.* EXIT/);assert.match(sign.run,/unset PQC_ML_KEY PQC_EC_KEY/);
  assert.match(step(v2,'pqc-sign','Bind original package and producer identities').with.script,/sparkle-release-inputs-/);
  assert.match(step(v2,'publish','Resolve exact successful verification receipt artifacts').with.script,/listJobsForWorkflowRunAttempt/);
});

test('v2 authenticates every outer artifact before extraction or key access',()=>{
 const transfers=[];
 for(const[job,j]of Object.entries(v2.jobs))for(const[index,s]of j.steps.entries()){
  assert.doesNotMatch(s.uses??'',/^actions\/download-artifact@/);
  if(s.run?.includes('release.py" artifact --kind ')){
   transfers.push({job,index,s});assert.equal(j.permissions.actions,'read');
   assert.equal(s.env.PQC_ARTIFACT_TOKEN,'${{ github.token }}');
   for(const key of ['PQC_ARTIFACT_ID','PQC_ARTIFACT_NAME','PQC_ARTIFACT_DIGEST','PQC_ARTIFACT_DESTINATION'])assert.ok(s.env[key]);
   assert.match(s.run,/--artifact-id "\$PQC_ARTIFACT_ID" --artifact-name "\$PQC_ARTIFACT_NAME" --artifact-digest "\$PQC_ARTIFACT_DIGEST"/);
   assert.ok(j.steps.findIndex(x=>x.name==='Prepare complete reviewed PQ release tools')<index);
  }
 }
 assert.equal(transfers.length,15);
 for(const job of ['sign','pqc-sign']){
  const firstSecret=v2.jobs[job].steps.findIndex(s=>JSON.stringify(s).includes('secrets.'));assert.ok(firstSecret>=0);
  for(const x of transfers.filter(x=>x.job===job))assert.ok(x.index<firstSecret,'artifact accepted before '+job+' keys');
 }
 for(const job of ['build','provider-build','sign','package','pqc-sign']){
  assert.match(v2.jobs[job].outputs['artifact-id'],/steps\..+\.outputs\.artifact-id/);
  assert.match(v2.jobs[job].outputs['artifact-digest'],/steps\..+\.outputs\.artifact-digest/);
  assert.ok(v2.jobs[job].outputs['artifact-name']);
 }
 assert.match(v2.jobs.validate.outputs['frozen-inputs-digest'],/frozen-upload\.outputs\.artifact-digest/);
 assert.match(step(v2,'validate','Require reviewed provider qualification and selected caller').run,/release\.py" transport-check/);
});

test('receipt transport binds exact successful attempt name ID and digest',async()=>{
 const code=step(v2,'publish','Resolve exact successful verification receipt artifacts').with.script;
 const execute=new AsyncFunction('github','context','core','process',code);
 for(const scenario of ['ok','missing-digest','replacement-head','failed-attempt']){
  const env={VERIFICATION_ARTIFACT:'pqc-release-assets-11-1',PQC_RUN_HEAD_SHA:'a'.repeat(40),GITHUB_RUN_ATTEMPT:'3'};const output={};
  const artifacts=['arm64','x86_64','runtime-audit'].map((role,i)=>({id:20+i,name:'verified-sparkle-'+role+'-'+env.VERIFICATION_ARTIFACT+'-1',expired:false,digest:'sha256:'+'b'.repeat(64),workflow_run:{id:11,head_sha:scenario==='replacement-head'?'c'.repeat(40):env.PQC_RUN_HEAD_SHA}}));
  if(scenario==='missing-digest')delete artifacts[0].digest;
  const methods={listWorkflowRunArtifacts(){},listJobsForWorkflowRunAttempt(){}};
  const github={rest:{actions:methods},paginate:async(method,params)=>{assert.equal(params.run_id,11);if(method===methods.listWorkflowRunArtifacts)return artifacts;assert.equal(method,methods.listJobsForWorkflowRunAttempt);assert.equal(params.attempt_number,1);return['arm64','x86_64','runtime-audit'].map(role=>({name:'Caller / 7 · Independent Sparkle verify ('+role+')',status:'completed',conclusion:scenario==='failed-attempt'?'failure':'success',run_attempt:1}));}};
  const run=()=>execute(github,{repo:{owner:'openclaw',repo:'Peekaboo'},runId:11},{setOutput:(k,v)=>output[k]=v},{env});
  if(scenario==='ok'){await run();assert.equal(output.arm64,'20');assert.equal(output['arm64-name'],artifacts[0].name);assert.equal(output['arm64-digest'],'b'.repeat(64));}else await assert.rejects(run);
 }
});

test('pinned callee is derived from authenticated current run metadata',async()=>{
 const code=step(v2,'validate','Bind immutable v2 reusable workflow identity').with.script;
 const execute=new AsyncFunction('github','context','core','process',code);const sha='a'.repeat(40);const context={repo:{owner:'openclaw',repo:'Peekaboo'},runId:11,sha:'b'.repeat(40)};
 for(const ref of [sha,'main','v2']){
  const outputs={};const github={rest:{actions:{getWorkflowRun:async()=>({data:{id:11,head_sha:context.sha,referenced_workflows:[{path:'openclaw/release-workflows/.github/workflows/release-sparkle-app-v2.yml@'+ref,sha,ref:'refs/heads/main'}]}})}}};
  const run=()=>execute(github,context,{setOutput:(k,v)=>outputs[k]=v},{env:{PQC_BOOTSTRAP_SHA:sha}});
  if(ref===sha){await run();assert.equal(outputs.sha,sha);}else await assert.rejects(run,/callee/);
 }
});

test('publisher streams, retains 5xx-only retry, and gates undraft on actual files',async()=>{
 const code=step(v2,'publish','Bind draft bytes and publish').with.script;
 const execute=new AsyncFunction('github','context','core','process','require','fetch','AbortSignal','setTimeout',code);
 for(const scenario of ['ok','503','403','content-change','wrong-tag','missing-role']){
  const dir=mkdtempSync(path.join(tmpdir(),'pqc-publisher-unit-'));const cwd=process.cwd();let publication=0,checks=0,requests=0;const delays=[];
  try{
   process.chdir(dir);const bytes=Buffer.from('{"native":"fixture"}');const digest=sha(bytes);const manifest=JSON.stringify({files:[{name:'SIGNING-MANIFEST.json',length:bytes.length,sha256:digest,sha384:createHash('sha384').update(bytes).digest('hex')}]});
   const control=Buffer.from(digest+'  SIGNING-MANIFEST.json\n');const files=new Map([['SIGNING-MANIFEST.json',bytes],['checksums.txt',control]]);
   const base={schemaVersion:2,repository:'openclaw/Peekaboo',runId:'11',payloadArtifact:'pqc-release-assets-11-1',tag:'v4.9.11',commit:'a'.repeat(40),runner:'xcode-27',verdict:'verified',manifest,signatureFile:'fixture',assetInventory:'fixture',sha256sums:control.toString(),releaseNotes:'notes'};
   for(const role of ['arm64','x86_64','runtime-audit']){mkdirSync('attestations/'+role,{recursive:true});writeFileSync('attestations/'+role+'/verified-sparkle-attestation.json',JSON.stringify({...base,architecture:role==='x86_64'?'x86_64':'arm64',verifier:scenario==='missing-role'?'arm64':role}));}
   const env={...process.env,RUNNER_TEMP:dir,GH_TOKEN:'unit-token',RELEASE_ID:'5',VERIFICATION_ARTIFACT:base.payloadArtifact,TAG:base.tag,TARGET_SHA:base.commit,TAG_OBJECT:'b'.repeat(40),CHECKSUM_FILENAME:'checksums.txt'};
   const assets=[...files].map(([name,b],i)=>({id:i+1,name,size:b.length}));
   const github={paginate:async()=>assets,rest:{repos:{getRelease:async()=>({data:{draft:true,tag_name:base.tag,prerelease:false}}),listReleaseAssets(){},updateRelease:async()=>{publication++;assert.equal(checks,1);return{data:{draft:false,published_at:'now',html_url:'url'}};}},git:{getRef:async()=>({data:{object:{type:'tag',sha:(scenario==='wrong-tag'?'c':'b').repeat(40)}}}),getTag:async()=>({data:{object:{type:'commit',sha:base.commit}}})}}};
   const realRequire=require;const customRequire=n=>n==='node:child_process'?{execFileSync:(command,argv)=>{assert.equal(command,'python3');if(argv[1]==='limits')return JSON.stringify({receipt:8388608,files:32,asset:536870912,total:2147483648,controls:262144,manifest:65536,signatures:16384,notes:1048576,appcast:4194304,entry:65536,signing:262144});assert.equal(argv[1],'publish-check');checks++;for(const[name,b]of files)assert.deepEqual(readFileSync(path.join(dir,'pqc-publisher-assets',name)),b);return '';}}:realRequire(n);
   const fetch=async(url,options)=>{requests++;assert.equal(options.redirect,'manual');assert.equal(options.headers.authorization,'Bearer unit-token');const id=Number(url.split('/').at(-1));let b=files.get(assets[id-1].name);if(scenario==='503'&&requests===1)return{status:503,body:{cancel:async()=>{}}};if(scenario==='403')return{status:403,body:{cancel:async()=>{}}};if(scenario==='content-change'&&id===1)b=Buffer.from('x'.repeat(b.length));return{status:200,headers:{get:()=>String(b.length)},body:(async function*(){yield b.subarray(0,2);yield b.subarray(2);})()};};
   const run=()=>execute(github,{repo:{owner:'openclaw',repo:'Peekaboo'},runId:11},{warning(){},setOutput(){}},{env},customRequire,fetch,{timeout:()=>undefined},(fn,ms)=>{delays.push(ms);fn();});
   if(['ok','503'].includes(scenario)){await run();assert.equal(publication,1);assert.deepEqual(delays,scenario==='503'?[1000]:[]);}else{await assert.rejects(run);assert.equal(publication,0);if(scenario==='403')assert.equal(requests,1);}
  }finally{process.chdir(cwd);rmSync(dir,{recursive:true,force:true});}
 }
});

test('reviewed source bootstrap binds whole canonical files before any keys',async()=>{
 const jobs=['validate','provider-build','sign','package','pqc-sign','draft','verify','publish','closeout'];
 const code=step(v2,'validate','Prepare complete reviewed PQ release tools').with.script;
 for(const job of jobs){const s=step(v2,job,'Prepare complete reviewed PQ release tools');assert.equal(s.with.script,code);assert.equal(v2.jobs[job].steps[0],s);assert.equal(s.id,'pqc-tools');assert.equal(s.uses,'actions/github-script@3a2844b7e9c422d3c10d287c895573f7108da1b3');assert.equal(s.env.PQC_SOURCE_FIRST_JOB,job==='validate'?'true':'false');assert.equal(s.env.PQC_EXPECTED_CALLEE_SHA,job==='validate'?'':'${{ needs.validate.outputs.pqc-callee-sha }}');}
 assert.match(step(v2,'validate','Bind immutable v2 reusable workflow identity').with.script,/PQC_BOOTSTRAP_SHA/);
 const execute=new AsyncFunction('github','context','core','process','require','fetch','AbortSignal','setTimeout',code);
 const commit='a'.repeat(40),context={repo:{owner:'openclaw',repo:'Peekaboo'},runId:11};
 const source=new Map(['release.py','policy.json','provider-lock.json','build-provider.sh'].map(name=>[name,readFileSync(new URL('./pqc-release-authenticity/'+name,import.meta.url))]));
 for(const scenario of ['ok','reuse','callee-change','branch','wrong-repository','content-change','oversized','redirect','503','directory-link','file-link','changed-source']){
  const dir=mkdtempSync(path.join(tmpdir(),'pqc-source-unit-'));const outputs={};let requests=0;const delays=[];
  try{
   const env={RUNNER_TEMP:dir,PQC_SOURCE_FIRST_JOB:'false',PQC_EXPECTED_CALLEE_SHA:scenario==='callee-change'?'c'.repeat(40):commit};
   const run={id:11,repository:{full_name:scenario==='wrong-repository'?'other/repo':'openclaw/Peekaboo'},referenced_workflows:[{path:'openclaw/release-workflows/.github/workflows/release-sparkle-app-v2.yml@'+(scenario==='branch'?'main':commit),sha:commit}]};
   const github={rest:{actions:{getWorkflowRun:async p=>{assert.equal(p.run_id,11);return{data:run};}}}};
   const fetch=async(url,options)=>{requests++;assert.equal(options.redirect,'error');assert.deepEqual(options.headers,{'Accept-Encoding':'identity'});assert.ok(url.startsWith('https://raw.githubusercontent.com/openclaw/release-workflows/'+commit+'/scripts/pqc-release-authenticity/'));let raw=source.get(url.split('/').at(-1));assert.ok(raw);if(scenario==='503'&&requests===1)return{status:503,body:{cancel:async()=>{}}};if(scenario==='redirect')return{status:302,url};if(scenario==='content-change')raw=Buffer.from('x'.repeat(raw.length));if(scenario==='oversized')raw=Buffer.concat([raw,Buffer.from('x')]);return{status:200,url,headers:{get:k=>k==='content-length'?null:null},body:(async function*(){yield raw.subarray(0,2);yield raw.subarray(2);})()};};
   const call=()=>execute(github,context,{setOutput:(k,v)=>outputs[k]=v},{env,getuid:()=>process.getuid()},require,fetch,{timeout:()=>undefined},(f,ms)=>{delays.push(ms);f();});
   if(scenario==='directory-link')symlinkSync(dir,path.join(dir,'pqc-tools'));
   if(['ok','reuse','503','file-link','changed-source'].includes(scenario)){
    await call();assert.equal(outputs.sha,commit);for(const[name,raw]of source)assert.deepEqual(readFileSync(path.join(dir,'pqc-tools',name)),raw);
    if(scenario==='reuse'){const before=requests;await call();assert.equal(requests,before);}
    if(['file-link','changed-source'].includes(scenario)){const dest=path.join(dir,'pqc-tools');chmodSync(dest,0o700);const f=path.join(dest,'release.py');chmodSync(f,0o600);if(scenario==='file-link'){unlinkSync(f);symlinkSync(new URL('./pqc-release-authenticity/release.py',import.meta.url),f);}else writeFileSync(f,'changed');chmodSync(dest,0o500);await assert.rejects(call);}
    if(scenario==='503')assert.deepEqual(delays,[1000]);
   }else{await assert.rejects(call);if(['callee-change','branch','wrong-repository','directory-link'].includes(scenario))assert.equal(requests,0);}
  }finally{const dest=path.join(dir,'pqc-tools');try{chmodSync(dest,0o700);}catch{}rmSync(dir,{recursive:true,force:true});}
 }
});
