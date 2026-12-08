// app/api/__smoke__/runtime.smoke.test.ts
// ENH-069: unmocked runtime-path smoke for the visualizer. Runs only under
// `make smoke` (PARSIDION_SMOKE=1).
//
// ARC-301: ARC-201 moved vault_stats.py / vault_search.py under parsidion/ while
// the visualizer kept resolving the flat paths, so /api/search and /api/health
// returned 503 for six releases. The route tests mock the subprocess boundary.
// Here every script literal the visualizer hands to findParsidionScript is
// resolved and executed, and the search/health route handlers run for real
// against a disposable vault under a temp HOME.

import { describe, it, expect, beforeAll, afterAll } from 'bun:test'
import * as fs from 'fs'
import * as os from 'os'
import * as path from 'path'

import { GET as searchGET } from '../search/route'
import { GET as healthGET } from '../health/route'
import { findParsidionScript } from '@/lib/scriptResolver'
import { _clearResolutionCacheForTest } from '@/lib/vaultResolver'
import { makeRequest } from '@/lib/__fixtures__/routeTestHelper'

const ENABLED = process.env.PARSIDION_SMOKE === '1'
const suite = ENABLED ? describe : describe.skip

const VISUALIZER_ROOT = path.resolve(import.meta.dir, '..', '..', '..')
const LITERAL = /findParsidionScript\('([^']+)'\)/g

const NOTE = (type: string, tags: string, title: string, body: string, rel: string): string =>
  `---\ndate: 2026-07-31\ntype: ${type}\ntags: [${tags}]\nconfidence: high\nsources: []\nrelated: ["[[${rel}]]"]\n---\n# ${title}\n\n${body}\n`

function scriptLiterals(): string[] {
  const names = new Set<string>()
  const walk = (dir: string): void => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      if (entry.name === 'node_modules' || entry.name === '.next' || entry.name === '__smoke__') continue
      const full = path.join(dir, entry.name)
      if (entry.isDirectory()) walk(full)
      else if (/\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name)) {
        for (const m of fs.readFileSync(full, 'utf-8').matchAll(LITERAL)) names.add(m[1])
      }
    }
  }
  walk(path.join(VISUALIZER_ROOT, 'lib'))
  walk(path.join(VISUALIZER_ROOT, 'app'))
  return [...names].sort()
}

/** Directory holding the `parsidion/` package for a resolved script (what the
 *  visualizer exports as PYTHONPATH when it spawns the script). */
function pythonPathFor(script: string): string {
  const dir = path.dirname(script)
  return path.basename(dir) === 'parsidion' ? path.dirname(dir) : dir
}

function uvDir(args: string[]): string | undefined {
  const proc = Bun.spawnSync(['uv', ...args])
  const out = proc.stdout.toString().trim()
  return proc.exitCode === 0 && out ? out : undefined
}

suite('ENH-069 visualizer runtime smoke', () => {
  const saved: Record<string, string | undefined> = {}
  let home = ''
  let vault = ''
  let vaultDegraded = ''

  beforeAll(() => {
    // Resolve uv's real cache/python dirs before HOME moves so the temp HOME
    // does not force a re-download.
    const uvCache = process.env.UV_CACHE_DIR ?? uvDir(['cache', 'dir'])
    const uvPython = process.env.UV_PYTHON_INSTALL_DIR ?? uvDir(['python', 'dir'])
    for (const key of [
      'HOME', 'XDG_CONFIG_HOME', 'VAULT_ROOT', 'CLAUDE_VAULT', 'VISUALIZER_TOKEN',
      'PARSIDION_SCRIPTS_DIR', 'PARSIDION_STATIC_ONLY', 'UV_CACHE_DIR', 'UV_PYTHON_INSTALL_DIR',
    ]) saved[key] = process.env[key]

    home = fs.mkdtempSync(path.join(os.tmpdir(), 'parsidion-smoke-'))
    vault = path.join(home, 'ParsidionVault')
    for (const folder of ['Patterns', 'Debugging', 'Daily']) {
      fs.mkdirSync(path.join(vault, folder), { recursive: true })
    }
    fs.writeFileSync(
      path.join(vault, 'Patterns', 'worker-pool-backoff.md'),
      NOTE('pattern', 'worker-pool, backoff', 'Worker pool backoff',
        'Use exponential backoff with jitter in the worker pool.', 'sqlite-lock-retry'),
    )
    fs.writeFileSync(
      path.join(vault, 'Debugging', 'sqlite-lock-retry.md'),
      NOTE('debugging', 'sqlite, locking', 'SQLite lock retry',
        'A locked database is fixed by a busy timeout plus bounded retry.', 'worker-pool-backoff'),
    )
    // search.backend: none keeps this hermetic — with the default "auto" the
    // semantic path 502s on hosts with neither parsight nor embeddings.db, and
    // on a parsight-enabled host it silently served via the daemon instead.
    // (The degraded-path suite below now covers the default-auto vault, so
    // this vault pins "none" only to keep the plain search test deterministic
    // on every host, parsight daemon or not.)
    fs.writeFileSync(
      path.join(vault, 'config.yaml'),
      'git:\n  auto_commit: false\nembeddings:\n  enabled: false\nsearch:\n  backend: none\n',
    )
    // Degraded-path fixture vault: default search backend (auto), no
    // embeddings.db, and parsight.enabled: false so the parsight probe can
    // never serve on a parsight-enabled host — the exact condition the
    // degradation contract exists for.
    vaultDegraded = path.join(home, 'vault-degraded')
    for (const folder of ['Patterns', 'Debugging']) {
      fs.mkdirSync(path.join(vaultDegraded, folder), { recursive: true })
    }
    fs.writeFileSync(
      path.join(vaultDegraded, 'Patterns', 'worker-pool-backoff.md'),
      NOTE('pattern', 'worker-pool, backoff', 'Worker pool backoff',
        'Use exponential backoff with jitter in the worker pool.', 'sqlite-lock-retry'),
    )
    fs.writeFileSync(
      path.join(vaultDegraded, 'Debugging', 'sqlite-lock-retry.md'),
      NOTE('debugging', 'sqlite, locking', 'SQLite lock retry',
        'A locked database is fixed by a busy timeout plus bounded retry.', 'worker-pool-backoff'),
    )
    fs.writeFileSync(
      path.join(vaultDegraded, 'config.yaml'),
      'git:\n  auto_commit: false\nparsight:\n  enabled: false\n',
    )
    const cfg = path.join(home, '.config', 'parsidion')
    fs.mkdirSync(cfg, { recursive: true })
    fs.writeFileSync(
      path.join(cfg, 'vaults.yaml'),
      `default: smoke\nvaults:\n  smoke: ${vault}\n  smoke-degraded: ${vaultDegraded}\n`,
    )

    process.env.HOME = home
    for (const key of ['XDG_CONFIG_HOME', 'VAULT_ROOT', 'CLAUDE_VAULT', 'VISUALIZER_TOKEN', 'PARSIDION_SCRIPTS_DIR']) {
      delete process.env[key]
    }
    process.env.PARSIDION_STATIC_ONLY = '1'
    if (uvCache) process.env.UV_CACHE_DIR = uvCache
    if (uvPython) process.env.UV_PYTHON_INSTALL_DIR = uvPython
    _clearResolutionCacheForTest()
  })

  afterAll(() => {
    for (const [key, value] of Object.entries(saved)) {
      if (value === undefined) delete process.env[key]
      else process.env[key] = value
    }
    _clearResolutionCacheForTest()
    if (home) fs.rmSync(home, { recursive: true, force: true })
  })

  it('discovers the script literals the visualizer spawns', () => {
    const names = scriptLiterals()
    expect(names).toContain('vault_stats.py')
    expect(names).toContain('vault_search.py')
  })

  for (const name of scriptLiterals()) {
    it(`findParsidionScript('${name}') resolves and runs --help`, () => {
      const script = findParsidionScript(name)
      expect(script).not.toBeNull()
      const proc = Bun.spawnSync(['uv', 'run', '--no-project', script as string, '--help'], {
        env: { ...process.env, PYTHONPATH: pythonPathFor(script as string) },
      })
      expect(proc.exitCode).toBe(0)
      expect(proc.stdout.toString().toLowerCase()).toContain('usage')
    }, 240_000)
  }

  it('GET /api/search runs vault_search.py against the fixture vault', async () => {
    const res = await searchGET(makeRequest('/api/search?q=backoff'))
    expect(res.status).toBe(200)
    const body = (await res.json()) as { results: unknown[]; degraded: boolean }
    expect(Array.isArray(body.results)).toBe(true)
    expect(body.degraded).toBe(false)
  }, 240_000)

  it('GET /api/search degrades to grep on a vault without embeddings.db', async () => {
    const res = await searchGET(makeRequest('/api/search?q=backoff&vault=smoke-degraded'))
    expect(res.status).toBe(200)
    const body = (await res.json()) as { results: { path: string }[]; degraded: boolean }
    expect(body.degraded).toBe(true)
    expect(body.results.some(r => r.path.includes('worker-pool-backoff'))).toBe(true)
  }, 240_000)

  it('GET /api/health runs the vault health report', async () => {
    const res = await healthGET(makeRequest('/api/health?fast=1'))
    expect(res.status).toBe(200)
    const body = (await res.json()) as { overall?: unknown }
    expect(body).toHaveProperty('overall')
  }, 240_000)
})
