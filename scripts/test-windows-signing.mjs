#!/usr/bin/env node

import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import * as fs from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { extractMarkedSource, loadWorkflow, workflowStep } from './workflow-source.cjs';

const workflow = loadWorkflow();
const signing = loadWorkflow('sign-go-cli-windows.yml');
const step = (job, name) => workflowStep(job === 'sign-windows' ? signing : workflow, job, 'name', name);
const { inputs } = (workflow.on ?? workflow.true).workflow_call;
const { secrets } = (signing.on ?? signing.true).workflow_call;
const signer = signing.jobs['sign-windows'];
const config = step('sign-windows', 'Check signing configuration');
const verifySignatures = step('verify-windows', 'Verify embedded Authenticode signatures and timestamps');
const freeze = step('merge-builds', 'Freeze unsigned Windows executables');
const bind = step('sign', 'Bind signed Windows executables to the frozen matrix');
const azure = ['AZURE_CLIENT_ID', 'AZURE_TENANT_ID', 'AZURE_SUBSCRIPTION_ID'];
assert.equal(inputs['sign-windows'].type, 'string');
assert.equal(inputs['sign-windows'].default, 'disabled');
assert.equal(signer.environment, 'release-signing');
assert.deepEqual(signer.permissions, { 'id-token': 'write' });
assert.deepEqual(workflow.jobs['verify-windows'].permissions, { actions: 'read' });
assert.match(signer.if, /!inputs.dry-run && github.ref_protected/);
assert.doesNotMatch(JSON.stringify(signer), /actions\/checkout|secrets\.(MACOS|TAP|ASC)_/);
assert.equal(step('sign-windows', 'Azure login for release signing').uses,
  'azure/login@a641126d1b8aa4d1fa005f4f92df94a3a4c4c906');
assert.equal(step('sign-windows', 'Sign Windows executables').uses,
  'azure/artifact-signing-action@c7ab2a863ab5f9a846ddb8265964877ef296ee82');
assert.equal(step('sign-windows', 'Sign Windows executables').with['cache-dependencies'], false);
for (const upload of [step('merge-builds', 'Upload immutable merged matrix'), step('rebuild', 'Upload raw independent rebuild')]) {
  assert.equal(upload.with['retention-days'], "${{ inputs.sign-windows == 'prepare' && 7 || 1 }}");
}
for (const name of azure) {
  assert.equal(secrets[name].required, true);
  assert.equal(config.env[name], '${{ secrets.' + name + ' }}');
}
for (const job of Object.values(workflow.jobs)) {
  assert.equal(job.permissions['id-token'], undefined);
  assert.notEqual(job.environment, 'release-signing');
  assert.doesNotMatch(JSON.stringify(job), /secrets\.AZURE_/);
}
for (const action of [freeze, step('merge-builds', 'Upload frozen Windows executables')]) {
  assert.equal(action.if, "inputs.sign-windows == 'prepare'");
}
for (const action of [workflow.jobs['verify-windows'], step('sign', 'Download verified Windows executables'), bind]) {
  assert.equal(action.if, "inputs.sign-windows == 'required' && !inputs.dry-run");
}
assert.match(workflow.jobs.sign.if, /inputs.sign-windows != 'prepare'/);
assert.match(workflow.jobs.sign.if, /inputs.sign-windows == 'disabled' \|\| inputs.dry-run/);
assert.match(workflow.jobs.sign.if, /needs.verify-windows.result == 'success' &&\s+needs.verify-windows.outputs.verified-id != ''/);
for (const [job, name, id] of [
  ['sign-windows', 'Download frozen Windows executables', 'inputs.unsigned-id'],
  ['verify-windows', 'Download signed Windows executables', 'inputs.windows-signed-id'],
  ['sign', 'Download verified Windows executables', 'needs.verify-windows.outputs.verified-id'],
  ['sign', 'Download frozen matrix for Windows signing', 'fromJSON(inputs.windows-build).matrixId'],
  ['compare', 'Download frozen unsigned Windows executables', 'fromJSON(inputs.windows-build).unsignedId'],
]) {
  assert.equal(step(job, name).with['artifact-ids'], '${{ ' + id + ' }}');
  assert.equal(step(job, name).with['digest-mismatch'], 'error');
}
console.log('PASS signing is opt-in, gated on live runs and isolated from callers and verifiers');

// Exercise the production PowerShell checks without Windows, Azure or a real certificate.
const subject = 'CN=OpenClaw Foundation, O=OpenClaw Foundation, L=Mill Valley, S=California, C=US';
const timestampThumbprint = 'B'.repeat(40);
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const readJson = file => JSON.parse(fs.readFileSync(file, 'utf8'));
const writeJson = (file, data) => fs.writeFileSync(file, JSON.stringify(data));
const root = fs.mkdtempSync(join(tmpdir(), 'windows-signing-'));
const run = (command, args, env = {}, cwd = root) =>
  execFileSync(command, args, { cwd, env: { ...process.env, ...env }, stdio: 'pipe' });
const shell = (script, env, cwd) => run('bash', ['-euo', 'pipefail', '-c', script], env, cwd);
const nodeBlock = (script, begin, end, env, cwd) => run('node', ['-e', extractMarkedSource(script, begin, end)], env, cwd);
const pwsh = source => run('pwsh', ['-NoProfile', '-NonInteractive', '-Command', "$ErrorActionPreference = 'Stop'\n" + source]);

function checkHandoff() {
  const policy = step('validate', 'Check Windows signing policy').run;
  const base = { MODE: 'disabled', POLICY: 'personal', DRY_RUN: 'false', RECEIPT: '', SIGNED_ID: '' };
  shell(policy, base);
  const live = { ...base, MODE: 'required', POLICY: 'openclaw' };
  shell(policy, { ...live, DRY_RUN: 'true' });
  shell(policy, { ...live, MODE: 'prepare' });
  for (const invalid of [live, { ...live, SIGNED_ID: '42' }, { ...live, RECEIPT: '{}' },
    { ...live, MODE: 'unknown' }, { ...live, MODE: 'prepare', DRY_RUN: 'true' },
    { ...base, MODE: 'prepare' }, { ...base, SIGNED_ID: '42' }]) {
    assert.throws(() => shell(policy, invalid));
  }
  for (const split of ['', '.goreleaser-linux-windows.yaml']) {
    const settings = {
      'sign-windows': 'prepare', 'windows-build': '', 'windows-signed-id': '',
      'split-goreleaser-config': split, 'reproducible-rebuild': 'non-darwin',
    };
    const frozen = {
      SETTINGS: JSON.stringify(settings), GITHUB_RUN_ID: '42', GITHUB_OUTPUT: join(root, 'output'),
      COMMIT: 'a'.repeat(40), TAG_OBJECT: 'b'.repeat(40), MATRIX_ID: '123', UNSIGNED_ID: '124',
      GO_VERSION: 'go1.27.5', GORELEASER_VERSION: 'v2.18.2', NFPM_ENABLED: 'false', REBUILD: 'rebuild-42',
    };
    fs.writeFileSync(frozen.GITHUB_OUTPUT, '');
    shell(step('windows-build', 'Record artifact IDs and frozen release identity').run, frozen);
    const receipt = fs.readFileSync(frozen.GITHUB_OUTPUT, 'utf8').trim().slice('receipt='.length);
    shell(policy, { ...live, RECEIPT: receipt, SIGNED_ID: '125' });
    const final = { ...settings, 'sign-windows': 'required', 'windows-build': receipt, 'windows-signed-id': '125' };
    const match = step('validate', 'Match frozen Windows build to the release').run;
    const current = { ...frozen, SETTINGS: JSON.stringify(final) };
    shell(match, current);
    for (const mutation of [{ COMMIT: 'changed' }, { TAG_OBJECT: '' }, { TAG_OBJECT: 'changed' },
      { GITHUB_RUN_ID: '43' }, { SETTINGS: JSON.stringify({ ...final, 'reproducible-rebuild': 'disabled' }) }]) {
      assert.throws(() => shell(match, { ...current, ...mutation }));
    }
  }
  console.log('PASS primary and split receipts require the same run, frozen tag, commit and release settings');
}

function checkPowerShell() {
  const settings = azure.map(name => `$env:${name} = 'fixture'`).join('\n') + "\n$env:UNSIGNED_ID = '123'\n";
  pwsh(settings + config.run);
  for (const name of azure) {
    assert.throws(() => pwsh(settings + `$env:${name} = ' '\n` + config.run), new RegExp('Missing ' + name));
  }
  const mock = `function Get-AuthenticodeSignature($LiteralPath) {
    [PSCustomObject]@{Status='Valid';SignatureType='Authenticode';SignerCertificate=@{Subject='${subject}'};
      TimeStamperCertificate=@{Thumbprint='${timestampThumbprint}'}}
  }\n`;
  for (const source of [mock.replace('Valid', 'HashMismatch'), mock.replace("Type='Authenticode'", "Type='Catalog'"),
    mock.replace(subject, 'Other publisher'), mock.replace(/@\{Thumbprint=.*?\}/, '$null')]) {
    assert.throws(() => pwsh(source + verifySignatures.run), /valid embedded timestamped/);
  }
  pwsh(mock + verifySignatures.run);
  console.log('PASS empty Azure settings and invalid, catalog, wrong publisher or untimestamped signatures stop signing');
}

// Synthetic PE32+ structure and WIN_CERTIFICATE envelope. This does not establish Windows trust.
const optional = 0x80 + 24;
const directory = optional + 144;
const raw = Buffer.alloc(515);
raw.write('MZ');
raw.writeUInt32LE(0x80, 0x3c);
raw.write('PE', 0x80);
raw.writeUInt16LE(0x8664, 0x84);
raw.writeUInt16LE(240, 0x94);
raw.writeUInt16LE(0x20b, optional);
raw.writeUInt32LE(16, optional + 108);
raw.write('Go payload', 480);
const signed = Buffer.concat([raw, Buffer.alloc(21)]);
signed.writeUInt32LE(1234, optional + 64);
signed.writeUInt32LE(520, directory);
signed.writeUInt32LE(16, directory + 4);
signed.writeUInt32LE(16, 520);
signed.writeUInt16LE(0x200, 524);
signed.writeUInt16LE(2, 526);
signed.write('test-sig', 528);
const binary = 'dist/cli_windows_amd64_v1/cli.exe';
const archive = 'cli_1.2.3_windows_amd64.zip';
const attributes = { goos: 'windows', goarch: 'amd64' };
const records = [
  { ...attributes, type: 'Binary', name: 'cli.exe', path: binary },
  { ...attributes, type: 'Archive', name: archive, path: 'dist/' + archive, extra: { Format: 'zip' } },
];
const env = {
  ARCHIVE_FILES: '[]', RELEASE_VERSION: '1.2.3', REPOSITORY_NAME: 'cli', NFPM_ENABLED: 'false',
  SIGN_WINDOWS: 'true', REPRODUCIBLE_REBUILD: 'non-darwin', TAG: 'v1.2.3', TARGET_SHA: 'a'.repeat(40),
  GITHUB_REPOSITORY: 'openclaw/cli', GO_VERSION: 'go1.27.5', GORELEASER_VERSION: '2.18.2',
  REPRODUCIBLE_REBUILD_PROOF: join(root, 'proof.json'), CHECKSUM_FILENAME: 'checksums.txt',
  ASSET_TARGETS_PATH: join(root, 'targets.json'), NFPM_PACKAGES_PATH: join(root, 'packages.json'),
};
const verifyInventory = (values = env) => shell(extractMarkedSource(
  step('verify', 'Verify exact inventory, signatures, DR, and notarization').run,
  '# reproducible-rebuild-inventory-verifier-begin', '# reproducible-rebuild-inventory-verifier-end',
), values, join(root, 'release-assets'));
const compare = () => nodeBlock(step('compare', 'Require byte-identical independent rebuild').run,
  '// reproducible-rebuild-verifier-begin', '// reproducible-rebuild-verifier-end', env);
const originalCwd = process.cwd();
try {
  process.chdir(root);
  checkHandoff();
  fs.mkdirSync('merged/dist/cli_windows_amd64_v1', { recursive: true });
  fs.writeFileSync('merged/' + binary, raw);
  fs.writeFileSync('merged/dist/' + archive, 'unused preliminary archive');
  for (const [artifacts, message] of [
    [[], /requires Windows executable/],
    [[{ ...records[0], path: 'dist/../cli.exe' }], /unsafe Windows/],
    [[{ ...records[0], goarch: 'arm64' }], /unsigned Windows PE/],
  ]) {
    writeJson('merged/dist/artifacts.json', artifacts);
    assert.throws(() => shell(freeze.run), message);
    fs.rmSync('unsigned-windows', { recursive: true, force: true });
  }
  writeJson('merged/dist/artifacts.json', [...records, records[0]]);
  shell(freeze.run);
  const file = digest(raw) + '.exe';
  assert.deepEqual(fs.readdirSync('unsigned-windows'), [file]);
  fs.cpSync('merged/dist', 'dist', { recursive: true });
  fs.cpSync('merged', 'reproducible-source', { recursive: true });
  fs.cpSync('unsigned-windows', 'signed-windows', { recursive: true });
  pwsh(step('sign-windows', 'Check frozen hashes').run);
  const output = join('signed-windows', file);
  fs.writeFileSync(output, signed);
  checkPowerShell();
  const verified = readJson('signed-windows/verified.json');
  for (const pos of [0, optional + 63, optional + 68, directory, directory + 4, 484, 517, 520, 524, 526]) {
    const corrupted = Buffer.from(signed);
    corrupted[pos] ^= 1;
    fs.writeFileSync(output, corrupted);
    verified[digest(raw)].signedSha256 = digest(corrupted);
    writeJson('signed-windows/verified.json', verified);
    assert.throws(() => shell(bind.run), /unexpected Windows signing changes/);
  }
  fs.writeFileSync(output, signed);
  assert.throws(() => shell(bind.run), /signature evidence mismatch/);
  verified[digest(raw)].signedSha256 = digest(signed);
  writeJson('signed-windows/verified.json', verified);
  shell(bind.run);
  fs.mkdirSync('release-assets');
  writeJson('release-assets/SIGNING-MANIFEST.json', { binaries: [] });
  shell(step('sign', 'Assemble signed archives and nFPM packages').run, env);
  assert.deepEqual(run('unzip', ['-p', join('release-assets', archive), 'cli.exe']), signed);
  const rebuilt = join('reproducible-source', binary);
  fs.writeFileSync(rebuilt, signed);
  assert.throws(compare, /reproducible rebuild mismatch/);
  fs.writeFileSync(rebuilt, raw);
  fs.writeFileSync(join('unsigned-windows', file), signed);
  assert.throws(compare, /frozen Windows executable hash mismatch/);
  fs.writeFileSync(join('unsigned-windows', file), raw);
  compare();
  const [proof] = readJson('proof.json').targets;
  assert.equal(proof.stagedSha256, digest(signed));
  assert.equal(proof.rebuiltSha256, digest(raw));
  fs.renameSync('release-assets/.ASSET-TARGETS.json', env.ASSET_TARGETS_PATH);
  fs.renameSync('release-assets/.NFPM-PACKAGES.json', env.NFPM_PACKAGES_PATH);
  fs.unlinkSync('release-assets/.ASSET-BINARIES.json');
  nodeBlock(step('draft', 'Create frozen inventory and checksums').run,
    '// asset-inventory-builder-begin', '// asset-inventory-builder-end', env);
  const inventoryFile = 'release-assets/ASSET-INVENTORY.json';
  const inventory = readJson(inventoryFile);
  assert.equal(inventory.payloads.find(p => p.name === archive).sha256, digest(fs.readFileSync('release-assets/' + archive)));
  verifyInventory();
  inventory.reproducibleRebuild.targets[0].rebuiltSha256 = digest(signed);
  writeJson(inventoryFile, inventory);
  assert.throws(() => verifyInventory(), /differs from signing manifest/);
  delete inventory.reproducibleRebuild;
  writeJson(inventoryFile, inventory);
  verifyInventory({ ...env, REPRODUCIBLE_REBUILD: 'disabled' });
  const manifest = readJson('release-assets/SIGNING-MANIFEST.json');
  manifest.windows[0].signedSha256 = digest(raw);
  writeJson('release-assets/SIGNING-MANIFEST.json', manifest);
  assert.throws(() => verifyInventory({ ...env, REPRODUCIBLE_REBUILD: 'disabled' }), /invalid Windows archive/);
  console.log('PASS only PE signing changes allowed, unsigned rebuild required and signed ZIP bound through inventory');
} finally {
  process.chdir(originalCwd);
  fs.rmSync(root, { recursive: true, force: true });
}
