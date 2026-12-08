#!/usr/bin/env node
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { readFileSync, mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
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
  const run=()=>execute(github,context,{setOutput:(k,v)=>outputs[k]=v},{env:{}});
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
