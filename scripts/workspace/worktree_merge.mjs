#!/usr/bin/env node
// Worktree merge loop: max 2 active worktrees, gate-protected merge into main, 1-click rollback.
// Usage:
//   node worktree_merge.mjs --repo <main-repo> --add <branch> <path>
//   node worktree_merge.mjs --repo <main-repo> --merge <branch> [--gate <gate.mjs>] [--gate-arg <arg>]...
//   node worktree_merge.mjs --repo <main-repo> --rollback <commit>
//   node worktree_merge.mjs --repo <main-repo> --status
// Gate path: --gate or env AION_MERGE_GATE (default <repo>/scripts/pre-merge-gate.mjs).
import { execFileSync, spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { parseArgs } from 'node:util';

export const MAX_WORKTREES = 2;

function gitIn(cwd, args) {
  return execFileSync('git', args, { cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
}

export function listWorktrees(repo) {
  const out = gitIn(repo, ['worktree', 'list', '--porcelain']);
  return out.split('\n\n').filter(Boolean).map(block => {
    const wt = {};
    for (const line of block.split('\n')) {
      const [key, ...rest] = line.split(' ');
      wt[key] = rest.join(' ') || true;
    }
    return { path: wt.worktree, head: wt.HEAD, branch: wt.branch ? String(wt.branch).replace('refs/heads/', '') : null };
  });
}

// Active = every worktree except the main checkout (first entry).
export function activeWorktrees(repo) {
  return listWorktrees(repo).slice(1);
}

function ensureMainClean(repo) {
  if (gitIn(repo, ['rev-parse', '--abbrev-ref', 'HEAD']) !== 'main') throw new Error('Main repo must have main checked out');
  if (gitIn(repo, ['status', '--porcelain'])) throw new Error('Main repo has uncommitted changes');
}

export function addWorktree(repo, branch, path) {
  if (activeWorktrees(repo).length >= MAX_WORKTREES) {
    throw new Error(`Max ${MAX_WORKTREES} active worktrees reached`);
  }
  gitIn(repo, ['worktree', 'add', '-b', branch, resolve(path), 'main']);
  return resolve(path);
}

export function mergeBranch(repo, branch, { gate, gateArgs = [] } = {}) {
  const wt = activeWorktrees(repo).find(w => w.branch === branch);
  if (!wt) throw new Error(`No active worktree for branch ${branch}`);
  const gatePath = resolve(gate ?? process.env.AION_MERGE_GATE ?? resolve(repo, 'scripts/pre-merge-gate.mjs'));
  if (!existsSync(gatePath)) throw new Error(`Gate not found: ${gatePath}`);
  const res = spawnSync(process.execPath, [gatePath, '--repo', wt.path, ...gateArgs], { cwd: wt.path, stdio: 'inherit' });
  if (res.status !== 0) throw new Error(`Gate failed (exit ${res.status}); not merging ${branch}`);
  ensureMainClean(repo);
  try {
    gitIn(repo, ['merge', '--no-ff', '-m', `Merge ${branch}`, branch]);
  } catch (error) {
    try { gitIn(repo, ['merge', '--abort']); } catch { /* nothing to abort */ }
    throw new Error(`Merge conflict, aborted: ${error.stderr || error.message}`.trim());
  }
  return gitIn(repo, ['rev-parse', 'HEAD']);
}

export function rollback(repo, commit) {
  ensureMainClean(repo);
  const sha = gitIn(repo, ['rev-parse', '--verify', `${commit}^{commit}`]);
  const parents = gitIn(repo, ['rev-list', '--parents', '-n', '1', sha]).split(' ').length - 1;
  const args = ['revert', '--no-edit', ...(parents > 1 ? ['-m', '1'] : []), sha];
  try {
    gitIn(repo, args);
  } catch (error) {
    try { gitIn(repo, ['revert', '--abort']); } catch { /* nothing to abort */ }
    throw new Error(`Rollback failed: ${error.stderr || error.message}`.trim());
  }
  return gitIn(repo, ['rev-parse', 'HEAD']);
}

function main() {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: {
      repo: { type: 'string', default: '.' },
      add: { type: 'string' },
      merge: { type: 'string' },
      rollback: { type: 'string' },
      status: { type: 'boolean', default: false },
      gate: { type: 'string' },
      'gate-arg': { type: 'string', multiple: true, default: [] },
    },
  });
  const repo = resolve(values.repo);
  try {
    if (values.add) {
      if (!positionals[0]) throw new Error('--add <branch> <path> requires a path');
      console.log(addWorktree(repo, values.add, positionals[0]));
    } else if (values.merge) {
      console.log(`merged ${values.merge} -> ${mergeBranch(repo, values.merge, { gate: values.gate, gateArgs: values['gate-arg'] })}`);
    } else if (values.rollback) {
      console.log(`rolled back ${values.rollback} -> ${rollback(repo, values.rollback)}`);
    } else if (values.status) {
      const active = activeWorktrees(repo);
      console.log(JSON.stringify({ max: MAX_WORKTREES, active }, null, 2));
    } else {
      throw new Error('Specify one of --add, --merge, --rollback, --status');
    }
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}

if (import.meta.url === `file://${process.argv[1]}`) main();
