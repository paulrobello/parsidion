// lib/scriptResolver.ts
// Resolves paths under the user's installed skills directory or source repo.
// Server-only: the resolved paths are only meaningful to subprocess-spawning
// server code (searchServer, vaultStatsServer, graph/rebuild route), and the
// resolver itself touches `fs.existsSync`. ARC-041.
import 'server-only'

import path from 'path'
import fs from 'fs'

/** Package directory under a scripts root that holds the moved modules (ARC-201). */
const PACKAGE_DIR = 'parsidion'

/** Scripts roots in resolution order. An env override is exclusive. */
function candidateRoots(): string[] {
  const override = process.env.PARSIDION_SCRIPTS_DIR
  if (override) return [override]
  return [
    path.join(process.env.HOME || '~', '.claude', 'skills', 'parsidion', 'scripts'),
    path.join(process.cwd(), '..', 'skills', 'parsidion', 'scripts'),
  ]
}

/**
 * Locate a parsidion script by filename. Resolution order:
 * 1. PARSIDION_SCRIPTS_DIR env override — if set, resolve ONLY there
 *    (no fall-through; deterministic for tests and nonstandard installs).
 * 2. Installed alongside the app: ~/.claude/skills/parsidion/scripts/
 * 3. Source repo: app lives at <repo>/visualizer/, scripts at
 *    <repo>/skills/parsidion/scripts/
 *
 * Within each root the flat path `<root>/<name>` is tried first (entry
 * scripts such as summarize_sessions.py), then `<root>/parsidion/<name>`
 * (modules moved into the wheel namespace by ARC-201, e.g. vault_stats.py).
 */
export function findParsidionScript(name: string): string | null {
  for (const root of candidateRoots()) {
    for (const p of [path.join(root, name), path.join(root, PACKAGE_DIR, name)]) {
      if (fs.existsSync(p)) return p
    }
  }
  return null
}

/**
 * Return the directory that contains the `parsidion/` package for a resolved
 * script: the parent of the script's directory when the script lives under
 * `parsidion/`, otherwise the script's own directory. Set it as PYTHONPATH so
 * a script run directly (`uv run --no-project <script>`) can import
 * `parsidion.*`.
 */
export function parsidionScriptsRoot(scriptPath: string): string {
  const dir = path.dirname(scriptPath)
  return path.basename(dir) === PACKAGE_DIR ? path.dirname(dir) : dir
}
