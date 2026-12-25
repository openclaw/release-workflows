#!/usr/bin/env node

import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { loadWorkflow, workflowStep } from './workflow-source.cjs';
import { fileURLToPath } from 'node:url';

const workflow = readFileSync(
  fileURLToPath(new URL('../.github/workflows/release-electron.yml', import.meta.url)),
  'utf8',
);
const section = (start, end) => workflow.split(`\n  ${start}:\n`, 2)[1].split(`\n  ${end}:\n`, 1)[0];

for (const job of [
  'validate',
  'tag',
  'build-server',
  'build-desktop',
  'build-macos',
  'sign',
  'assemble',
  'draft',
  'verify',
  'publish',
  'closeout',
]) {
  assert.match(workflow, new RegExp(`^  ${job}:$`, 'm'), `missing job ${job}`);
}

const validate = section('validate', 'tag');
const tag = section('tag', 'build-server');
const server = section('build-server', 'build-desktop');
const desktop = section('build-desktop', 'build-macos');
const macos = section('build-macos', 'sign');
const sign = section('sign', 'assemble');
const assemble = section('assemble', 'draft');
const verify = section('verify', 'publish');
const publish = section('publish', 'closeout');

assert.match(validate, /Validate signing credentials/);
assert.match(validate, /missing required release secret\(s\)/);
assert.match(validate, /tag-object-sha/);
assert.match(tag, /EXPECTED_TAG_OBJECT/);

for (const unprivileged of [server, desktop, macos, verify]) {
  assert.doesNotMatch(unprivileged, /secrets\./, 'credential-free job references a release secret');
}
const electron = loadWorkflow('release-electron.yml');
const qualifiedTag = 'refs/tags/${{ needs.validate.outputs.tag }}';
const frozenTarget = '${{ needs.validate.outputs.target-sha }}';
const frozenTagObject = '${{ needs.tag.outputs.tag-object-sha }}';
assert.equal(electron.jobs.tag.outputs?.['tag-object-sha'], '${{ steps.freeze.outputs.tag-object-sha }}');
const guards = [];
for (const job of ['build-server', 'build-desktop', 'build-macos']) {
  const [checkout, guard] = electron.jobs[job].steps;
  assert.match(checkout.uses, /^actions\/checkout@/);
  assert.equal(checkout.with.ref, job === 'build-server' ? frozenTarget : qualifiedTag);
  assert.equal(guard.name, 'Verify frozen release tag');
  assert.equal(guard.env.TAG, '${{ needs.validate.outputs.tag }}');
  assert.equal(guard.env.TAG_OBJECT_SHA, frozenTagObject);
  assert.equal(guard.env.TARGET_SHA, frozenTarget);
  guards.push(guard.run);
}

const fixture = mkdtempSync(join(tmpdir(), 'electron-release-tag-'));
try {
  const source = join(fixture, 'source');
  const checkout = join(fixture, 'checkout');
  const env = { PATH: process.env.PATH, HOME: fixture, GIT_CONFIG_GLOBAL: '/dev/null', GIT_CONFIG_NOSYSTEM: '1', LANG: 'C' };
  const git = (cwd, ...args) => execFileSync('git', [
    '-c', 'user.name=Release Test', '-c', 'user.email=release@example.com',
    '-c', 'commit.gpgsign=false', '-c', 'tag.gpgsign=false', ...args,
  ], { cwd, env, encoding: 'utf8', stdio: 'pipe' }).trim();
  mkdirSync(source);
  mkdirSync(checkout);
  git(source, 'init', '-q', '-b', 'main');
  git(source, 'commit', '-q', '--allow-empty', '-m', 'release');
  const targetSha = git(source, 'rev-parse', 'HEAD');
  git(source, 'tag', '-a', '-m', 'release', 'v1.2.3');
  const tagObject = git(source, 'rev-parse', 'refs/tags/v1.2.3');
  git(source, 'checkout', '-q', '-b', 'v1.2.3');
  git(source, 'commit', '-q', '--allow-empty', '-m', 'shadow branch');
  git(checkout, 'init', '-q');
  git(checkout, 'fetch', '-q', '--no-tags', '--depth=1', source, '+refs/tags/v1.2.3:refs/tags/v1.2.3');
  git(checkout, 'checkout', '-q', '--detach', 'refs/tags/v1.2.3');
  assert.equal(git(checkout, 'describe', '--tags', '--exact-match'), 'v1.2.3');
  for (const script of guards) {
    const runGuard = (overrides = {}) => execFileSync('/bin/bash', ['-e', '-c', script], {
      cwd: checkout, env: { ...env, TAG: 'v1.2.3', TAG_OBJECT_SHA: tagObject, TARGET_SHA: targetSha, ...overrides },
      stdio: 'pipe',
    });
    runGuard();
    assert.throws(() => runGuard({ TARGET_SHA: '0'.repeat(40) }));
    assert.throws(() => runGuard({ TAG_OBJECT_SHA: '0'.repeat(40) }));
  }
  const freeze = workflowStep(electron, 'tag', 'id', 'freeze');
  const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
  const execute = new AsyncFunction('github', 'context', 'core', 'process', freeze.with.script);
  for (const existing of [false, true]) {
    const outputs = {};
    const github = { rest: { git: {
      getRef: async () => {
        if (!existing) throw Object.assign(new Error('missing'), { status: 404 });
        return { data: { object: { type: 'tag', sha: tagObject } } };
      },
      getTag: async () => ({ data: { object: { type: 'commit', sha: targetSha } } }),
      createTag: async () => ({ data: { sha: tagObject } }),
      createRef: async () => {},
    } } };
    await execute(github, { repo: { owner: 'fixture', repo: 'electron' } }, {
      setOutput: (name, value) => { outputs[name] = value; },
    }, { env: { TAG: 'v1.2.3', TARGET_SHA: targetSha, EXPECTED_TAG_OBJECT: existing ? tagObject : '' } });
    assert.deepEqual(outputs, { 'tag-object-sha': tagObject });
  }
} finally {
  rmSync(fixture, { recursive: true, force: true });
}
assert.match(server, /goreleaser\/goreleaser-action/);
assert.match(desktop, /--win nsis zip --x64/);
assert.match(desktop, /--linux AppImage deb --x64/);

assert.match(macos, /CSC_IDENTITY_AUTO_DISCOVERY: 'false'/);
assert.match(macos, /pnpm install --frozen-lockfile/);
assert.match(macos, /electron-builder --mac dir --x64 --arm64/);
assert.match(macos, /mac\.identity=null/);
assert.match(macos, /raw-electron-macos-\$\{\{ github\.run_id \}\}/);
assert.doesNotMatch(macos, /notarytool submit/);
assert.doesNotMatch(macos, /MACOS_SIGNING_P12/);

assert.match(sign, /needs: \[validate, build-macos\]/);
assert.match(sign, /permissions:\n      actions: read/);
assert.doesNotMatch(sign, /actions\/checkout@/);
assert.doesNotMatch(sign, /pnpm/);
assert.doesNotMatch(sign, /electron-builder/);
assert.doesNotMatch(sign, /release-artifacts\.mjs/);
assert.match(sign, /raw-electron-macos-\$\{\{ github\.run_id \}\}/);
for (const secret of [
  'MACOS_SIGNING_P12',
  'MACOS_SIGNING_P12_PASSWORD',
  'ASC_KEY_ID',
  'ASC_ISSUER_ID',
  'ASC_PRIVATE_KEY_P8',
]) {
  assert.match(sign, new RegExp(`secrets\\.${secret}`));
}
assert.match(sign, /notarytool submit/);
assert.match(sign, /stapler staple/);
assert.match(sign, /stapler_validate "\$app"/);
assert.match(sign, /stapler_validate "\$dmg"/);
assert.match(sign, /codesign --force/);
assert.match(sign, /hdiutil create/);
assert.match(sign, /ditto -c -k --sequesterRsrc --keepParent/);
assert.match(sign, /electron-desktop-mac-\$\{\{ github\.run_id \}\}/);

assert.match(assemble, /needs: \[validate, build-server, build-desktop, sign\]/);
assert.doesNotMatch(assemble, /raw-electron-macos/);

assert.match(verify, /runner: xcode-27/);
assert.match(verify, /arch -x86_64 \/usr\/bin\/true/);
assert.match(verify, /stapler_validate "\$app"/);
assert.match(verify, /stapler_validate "\$mount\/\$PRODUCT_NAME\.app"/);
assert.match(verify, /\.AppImage/);
assert.match(verify, /PE32\|MS Windows/);
assert.match(publish, /listReleaseAssets/);
assert.match(publish, /status >= 500 && status <= 599/);
assert.match(publish, /attempt === maxAttempts/);
assert.match(publish, /retrying in \$\{delayMs\}ms/);
assert.match(publish, /crypto\.createHash\('sha256'\)/);
assert.match(publish, /draft asset inventory mismatch/);

console.log('Electron workflow contract tests passed');
