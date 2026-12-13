import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdtempSync, writeFileSync, existsSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { test } from 'node:test';

const script = resolve('scripts/workspace/worktree_merge.mjs');
const git = (cwd, ...args) => execFileSync('git', args, { cwd, encoding: 'utf8' }).trim();

function setup() {
  const base = mkdtempSync(join(tmpdir(), 'wt-merge-'));
  const repo = join(base, 'repo');
  execFileSync('git', ['init', '-q', '-b', 'main', repo]);
  git(repo, 'config', 'user.email', 't@example.invalid');
  git(repo, 'config', 'user.name', 'Test');
  writeFileSync(join(repo, 'a.txt'), 'a\n');
  git(repo, 'add', '.');
  git(repo, 'commit', '-qm', 'init');
  const gateOk = join(base, 'gate-ok.mjs');
  const gateFail = join(base, 'gate-fail.mjs');
  writeFileSync(gateOk, 'process.exit(0);\n');
  writeFileSync(gateFail, 'console.error("nope"); process.exit(1);\n');
  return { base, repo, gateOk, gateFail };
}

const run = (repo, ...args) => spawnSync(process.execPath, [script, '--repo', repo, ...args], { encoding: 'utf8' });

function addFeature(ctx, name, file) {
  const path = join(ctx.base, name);
  const res = run(ctx.repo, '--add', name, path);
  assert.equal(res.status, 0, res.stderr);
  writeFileSync(join(path, file), name + '\n');
  git(path, 'add', '.');
  git(path, 'commit', '-qm', name);
  return path;
}

test('clean merge into main when gate passes', () => {
  const ctx = setup();
  addFeature(ctx, 'feat1', 'f1.txt');
  const res = run(ctx.repo, '--merge', 'feat1', '--gate', ctx.gateOk);
  assert.equal(res.status, 0, res.stderr);
  assert.ok(existsSync(join(ctx.repo, 'f1.txt')));
  assert.equal(git(ctx.repo, 'rev-list', '--parents', '-n', '1', 'HEAD').split(' ').length, 3);
});

test('blocked merge when gate fails leaves main untouched', () => {
  const ctx = setup();
  addFeature(ctx, 'feat1', 'f1.txt');
  const before = git(ctx.repo, 'rev-parse', 'main');
  const res = run(ctx.repo, '--merge', 'feat1', '--gate', ctx.gateFail);
  assert.equal(res.status, 1);
  assert.equal(git(ctx.repo, 'rev-parse', 'main'), before);
  assert.ok(!existsSync(join(ctx.repo, 'f1.txt')));
});

test('gate path is overridable via env', () => {
  const ctx = setup();
  addFeature(ctx, 'feat1', 'f1.txt');
  const res = spawnSync(process.execPath, [script, '--repo', ctx.repo, '--merge', 'feat1'], {
    encoding: 'utf8', env: { ...process.env, AION_MERGE_GATE: ctx.gateFail },
  });
  assert.equal(res.status, 1);
});

test('rollback reverts a merge commit', () => {
  const ctx = setup();
  addFeature(ctx, 'feat1', 'f1.txt');
  assert.equal(run(ctx.repo, '--merge', 'feat1', '--gate', ctx.gateOk).status, 0);
  const merge = git(ctx.repo, 'rev-parse', 'HEAD');
  const res = run(ctx.repo, '--rollback', merge);
  assert.equal(res.status, 0, res.stderr);
  assert.ok(!existsSync(join(ctx.repo, 'f1.txt')));
  assert.equal(readFileSync(join(ctx.repo, 'a.txt'), 'utf8'), 'a\n');
});

test('max 2 active worktrees enforced', () => {
  const ctx = setup();
  addFeature(ctx, 'feat1', 'f1.txt');
  addFeature(ctx, 'feat2', 'f2.txt');
  const res = run(ctx.repo, '--add', 'feat3', join(ctx.base, 'feat3'));
  assert.equal(res.status, 1);
  assert.match(res.stderr, /Max 2/);
});
