import { describe, test, expect, afterEach } from 'bun:test'
import path from 'path'
import { spawnSync } from 'child_process'
import { findParsidionScript, parsidionScriptsRoot } from './scriptResolver'

const FIXTURES = path.join(import.meta.dir, '__fixtures__', 'search')
const savedEnv = process.env.PARSIDION_SCRIPTS_DIR
const savedHome = process.env.HOME

afterEach(() => {
  if (savedEnv === undefined) delete process.env.PARSIDION_SCRIPTS_DIR
  else process.env.PARSIDION_SCRIPTS_DIR = savedEnv
  if (savedHome === undefined) delete process.env.HOME
  else process.env.HOME = savedHome
})

describe('findParsidionScript', () => {
  test('env override resolves within the override dir', () => {
    process.env.PARSIDION_SCRIPTS_DIR = path.join(FIXTURES, 'ok')
    expect(findParsidionScript('vault_search.py'))
      .toBe(path.join(FIXTURES, 'ok', 'vault_search.py'))
  })

  test('env override does NOT fall through when the script is missing', () => {
    process.env.PARSIDION_SCRIPTS_DIR = path.join(FIXTURES, 'ok')
    expect(findParsidionScript('definitely-not-a-script.py')).toBeNull()
  })
})

// ARC-301 contract tests: resolve against the real source tree (cwd is the
// visualizer/ directory under `bun test`), not a mocked path.
describe('findParsidionScript against the real repo tree (ARC-301)', () => {
  const repoScripts = path.resolve(process.cwd(), '..', 'skills', 'parsidion', 'scripts')

  function useSourceTree() {
    delete process.env.PARSIDION_SCRIPTS_DIR
    // Point HOME at an empty dir so the installed copy cannot shadow the source tree.
    process.env.HOME = path.join(FIXTURES, 'no-home')
  }

  test.each(['vault_search.py', 'vault_stats.py'])('%s resolves under parsidion/', (name) => {
    useSourceTree()
    expect(findParsidionScript(name)).toBe(path.join(repoScripts, 'parsidion', name))
  })

  test.each(['summarize_sessions.py', 'build_graph.py'])(
    '%s resolves; flat entry scripts win over the package dir',
    (name) => {
      useSourceTree()
      const resolved = findParsidionScript(name)
      expect(resolved).not.toBeNull()
      expect(path.basename(resolved as string)).toBe(name)
    },
  )

  test('parsidionScriptsRoot returns the dir that contains the parsidion/ package', () => {
    expect(parsidionScriptsRoot(path.join(repoScripts, 'parsidion', 'vault_stats.py')))
      .toBe(repoScripts)
    expect(parsidionScriptsRoot(path.join(repoScripts, 'summarize_sessions.py')))
      .toBe(repoScripts)
  })

  const uvAvailable = spawnSync('uv', ['--version'], { stdio: 'ignore' }).status === 0

  test.skipIf(!uvAvailable).each(['vault_stats.py', 'vault_search.py'])(
    '%s --help exits 0 with PYTHONPATH at the scripts root',
    (name) => {
      useSourceTree()
      const script = findParsidionScript(name) as string
      const res = spawnSync('uv', ['run', '--no-project', script, '--help'], {
        env: { ...process.env, PYTHONPATH: parsidionScriptsRoot(script) },
        encoding: 'utf-8',
        timeout: 120_000,
      })
      expect(res.status).toBe(0)
    },
    120_000,
  )
})
