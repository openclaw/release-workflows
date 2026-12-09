#!/usr/bin/env node
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {execFileSync, spawnSync} from 'node:child_process';
import {mkdtempSync, mkdirSync, readFileSync, writeFileSync, readdirSync, lstatSync, symlinkSync, linkSync, unlinkSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import test from 'node:test';
import {loadWorkflow, workflowStep, extractMarkedSource} from './workflow-source.cjs';

const workflow=loadWorkflow('release-sparkle-app-v2.yml');
const ci=loadWorkflow('ci.yml');
const sources=Object.fromEntries([['PREPARE','prepare-checkout-credentials.py'],['CLEANUP','remove-checkout-credentials.py']].map(([mode,name])=>[mode,readFileSync(new URL('./'+name,import.meta.url),'utf8').trim()]));
const pin='actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1';
const credential=()=>`git-credentials-${randomUUID()}.config`;
const step=(job,id)=>workflowStep(workflow,job,'id',id);
const cleanup=job=>workflowStep(workflow,job,'name','Remove exact owned checkout credentials');
const cleanEnv=extra=>({PATH:process.env.PATH,HOME:extra.HOME,LC_ALL:'C',TZ:'UTC',
  GIT_CONFIG_NOSYSTEM:'1',GIT_CONFIG_SYSTEM:'/dev/null',GIT_CONFIG_GLOBAL:'/dev/null',
  GIT_TERMINAL_PROMPT:'0',GIT_ALLOW_PROTOCOL:'file',...extra});
function fixture(fn){
 const root=mkdtempSync(path.join(tmpdir(),'pqc-checkout-test-'));
 const output=path.join(root,'outputs');writeFileSync(output,'',{mode:0o600});
 const env=cleanEnv({HOME:root,RUNNER_TEMP:root,GITHUB_OUTPUT:output});
 try{return fn(root,env,output);}finally{rmSync(root,{recursive:true,force:true});}
}
function run(step,env,okay=true){
 const r=spawnSync('/bin/bash',['-e','-o','pipefail','-c',step.run],{env,encoding:'utf8',timeout:30000,maxBuffer:1048576});
 if(okay)assert.equal(r.status,0,r.stderr);else assert.notEqual(r.status,0);
 return r;
}
function prepare(env,output){
 run(step('validate','checkout-scope'),env);
 const values=Object.fromEntries(readFileSync(output,'utf8').trim().split('\n').map(x=>{const i=x.indexOf('=');return[x.slice(0,i),x.slice(i+1)];}));
 assert.equal(lstatSync(values.path).mode&0o777,0o700);
 return {...values,env:{...env,PQC_CHECKOUT_RECEIPT:values.receipt}};
}

test('all six new checkout consumers have exact-owned, whole-source cleanup',()=>{
 const consumers=[[workflow,'validate'],[workflow,'build'],[workflow,'package'],
  ...['pqc-qualification-fixture','pqc-qualification-transport','pqc-qualification-native-arm64'].map(j=>[ci,j])];
 for(const [owner,job] of consumers){
  const p=workflowStep(owner,job,'id','checkout-scope'),c=workflowStep(owner,job,'id','source-checkout'),d=workflowStep(owner,job,'name','Remove exact owned checkout credentials');
  assert.equal(c.uses,pin);assert.equal(c.with['persist-credentials'],false);
  assert.equal(c.env.RUNNER_TEMP,'${{ steps.checkout-scope.outputs.path }}');
  assert.equal(d.if,"${{ always() && steps.checkout-scope.outcome == 'success' }}");
  assert.equal(d.env.PQC_CHECKOUT_RECEIPT,'${{ steps.checkout-scope.outputs.receipt }}');
  for(const [s,mode]of [[p,'PREPARE'],[d,'CLEANUP']])assert.equal(extractMarkedSource(s.run,'# BEGIN CHECKOUT-CREDENTIAL-'+mode,'# END CHECKOUT-CREDENTIAL-'+mode).trim(),sources[mode]);
  const steps=owner.jobs[job].steps;assert.equal(steps.indexOf(c),steps.indexOf(p)+1);assert.equal(steps.indexOf(d),steps.indexOf(c)+1);
 }
 assert.equal(step('package','checkout-scope').if,step('package','source-checkout').if);
});

test('cleanup removes only files from its own receipt-bound namespace',()=>fixture((root,env,out)=>{
 const a=prepare(env,out),name=credential(),outside=path.join(root,credential());
 writeFileSync(path.join(a.path,name),'harmless fixture',{mode:0o600});writeFileSync(outside,'unrelated',{mode:0o600});
 mkdirSync(path.join(a.path,randomUUID()),{mode:0o700});
 run(cleanup('validate'),a.env);assert.ok(!readdirSync(a.path).includes(name));assert.equal(readFileSync(outside,'utf8'),'unrelated');
 run(cleanup('validate'),a.env);assert.ok(lstatSync(a.path).isDirectory());
}));

test('forged ownership, replacement, symlink and hardlink fail closed',()=>fixture((root,env,out)=>{
 const a=prepare(env,out),outside=path.join(root,'unrelated');writeFileSync(outside,'preserve',{mode:0o600});
 const bad={...JSON.parse(a.receipt),directoryId:[0,0]};run(cleanup('validate'),{...a.env,PQC_CHECKOUT_RECEIPT:JSON.stringify(bad)},false);
 const name=credential(),target=path.join(a.path,name);symlinkSync(outside,target);run(cleanup('validate'),a.env,false);assert.equal(readFileSync(outside,'utf8'),'preserve');unlinkSync(target);
 linkSync(outside,target);run(cleanup('validate'),a.env,false);unlinkSync(target);assert.equal(readFileSync(outside,'utf8'),'preserve');
}));

// Separately admitted, network-isolated qualification of the genuine immutable
// checkout entrypoint. No package install, reconstructed source, or fake supplier.
test('genuine checkout first includeIf failure leaves a file that owning cleanup removes',
 {skip:!process.argv.includes('--genuine-checkout')},()=>fixture((root,env,out)=>{
 assert.equal(process.env.PQC_CHECKOUT_NETWORK_ISOLATED,'1','requires separately admitted network isolation');
 assert.ok(process.versions.node.startsWith('24.'),'checkout requires Node24');
 const dist=path.resolve(process.env.PQC_CHECKOUT_DIST||'');
 assert.equal(createHash('sha256').update(readFileSync(dist)).digest('hex'),'b604bf1c08a471aedf51ddddbd3e8d03041683db270692d66cd1b4b097457818');
 const workspace=path.join(root,'workspace'),repo=path.join(workspace,'repo'),hooks=path.join(root,'empty-hooks');
 mkdirSync(repo,{recursive:true});mkdirSync(hooks);const git=(...args)=>execFileSync('git',['-c',`core.hooksPath=${hooks}`,'-c','commit.gpgsign=false',...args],{cwd:repo,env,encoding:'utf8',timeout:30000}).trim();
 git('init','-q');git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-q','--allow-empty','-m','fixture');
 const sha=git('rev-parse','HEAD'),branch=git('symbolic-ref','--short','HEAD');git('checkout','--detach','-q',sha);git('branch','-D',branch);git('remote','add','origin','https://github.com/pqc-fixture/pqc-fixture');
 const lock=path.join(repo,'.git/config.lock');writeFileSync(lock,'held by regression',{flag:'wx',mode:0o600});
 const a=prepare(env,out),state=path.join(root,'state'),event=path.join(root,'event.json');writeFileSync(state,'');writeFileSync(event,'{}');
 const token='pqc-harmless-first-registration-fixture';
 const actionEnv={...env,RUNNER_TEMP:a.path,RUNNER_OS:process.platform==='darwin'?'macOS':'Linux',GITHUB_WORKSPACE:workspace,GITHUB_REPOSITORY:'pqc-fixture/pqc-fixture',GITHUB_SHA:sha,GITHUB_REF:'refs/heads/main',GITHUB_EVENT_NAME:'workflow_dispatch',GITHUB_EVENT_PATH:event,GITHUB_STATE:state,GITHUB_SERVER_URL:'https://github.com',GITHUB_API_URL:'https://api.github.com',GITHUB_GRAPHQL_URL:'https://api.github.com/graphql',INPUT_REPOSITORY:'pqc-fixture/pqc-fixture',INPUT_PATH:'repo',INPUT_REF:sha,INPUT_TOKEN:token,INPUT_CLEAN:'false','INPUT_PERSIST-CREDENTIALS':'false','INPUT_SET-SAFE-DIRECTORY':'true'};
 const result=spawnSync(process.execPath,[dist],{cwd:workspace,env:actionEnv,encoding:'utf8',timeout:60000,maxBuffer:2097152});
 assert.notEqual(result.status,0);assert.match(result.stdout+result.stderr,/config\.lock|includeIf/);
 const owned=readdirSync(a.path).filter(n=>/^git-credentials-.*\.config$/.test(n));assert.equal(owned.length,1,'must reach real first-registration failure');
 assert.ok(readFileSync(path.join(a.path,owned[0]),'utf8').includes(Buffer.from('x-access-token:'+token).toString('base64')),'real harmless authorization value was written');
 const registered=spawnSync('git',['config','--local','--get-regexp','^includeIf\\.gitdir:'],{cwd:repo,env,encoding:'utf8',timeout:30000});
 assert.equal(registered.status,1);assert.equal(registered.stdout,'');
 run(cleanup('validate'),a.env);assert.equal(readdirSync(a.path).filter(n=>n.startsWith('git-credentials-')).length,0);assert.equal(readFileSync(lock,'utf8'),'held by regression');
}));
