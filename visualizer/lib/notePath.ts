import { NextResponse } from 'next/server'

// SEC-002 / SEC-302: note routes may only touch markdown notes in the vault's
// note tree. guardPath keeps a path inside the vault, but the vault also holds
// executable configuration and secrets — config.yaml (codex_cli.command,
// grok_cli.command, anthropic_env), config.local.yaml, .git/config
// (core.fsmonitor), .git/hooks/*, pending_summaries.jsonl — so containment
// alone turns a write into code execution and a read into secret disclosure.
// Mirrors the Python EXCLUDE_DIRS set (dot entries are covered by the
// dot-segment rule; Templates is a symlink to the skill's templates,
// TagsRoutes is generated).
const EXCLUDED_NOTE_TOP_DIRS = new Set(['Templates', 'TagsRoutes'])

export function rejectNonNotePath(relPath: string): NextResponse | null {
  if (!relPath.endsWith('.md')) {
    return NextResponse.json({ error: 'Only .md files may be accessed' }, { status: 400 })
  }
  const segments = relPath.split(/[\\/]/)
  if (segments.some((segment) => segment.startsWith('.'))) {
    return NextResponse.json({ error: 'Hidden paths are not notes' }, { status: 400 })
  }
  if (EXCLUDED_NOTE_TOP_DIRS.has(segments[0])) {
    return NextResponse.json({ error: 'Excluded directory' }, { status: 400 })
  }
  return null
}
