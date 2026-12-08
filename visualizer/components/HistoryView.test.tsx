/**
 * Render tests for HistoryView (QA-307 follow-up): per-note state must reset
 * the render the note identity changes (adjust-during-render), and the fetch
 * effects must never set state synchronously. Fetches are controlled with
 * manually-resolved promises so the reset can be asserted between commit and
 * response.
 */
import { describe, test, expect, vi, beforeEach, afterEach } from 'bun:test'
import { render, screen, waitFor, cleanup } from '@testing-library/react'
import { HistoryView } from './HistoryView'
import type { NoteNode } from '@/lib/graph'

const NODE: NoteNode = {
  id: 'note-a',
  title: 'Note A',
  type: 'pattern',
  folder: 'Patterns',
  path: 'Patterns/note-a.md',
  tags: [],
  incoming_links: 0,
  mtime: 1700000000000,
}

const COMMITS_A = [
  { hash: 'aaa111', shortHash: 'aaa111', message: 'first commit', date: new Date().toISOString() },
  { hash: 'bbb222', shortHash: 'bbb222', message: 'second commit', date: new Date().toISOString() },
]

const COMMITS_B = [
  { hash: 'ccc333', shortHash: 'ccc333', message: 'only commit of note b', date: new Date().toISOString() },
]

const DIFF_BODY = [
  '--- a/Patterns/note-a.md',
  '+++ b/Patterns/note-a.md',
  '@@ -1,2 +1,2 @@',
  '-old line',
  '+new line',
].join('\n')

type Resolver = (value: unknown) => void

function makeHistoryController() {
  const resolvers = new Map<string, Resolver>()
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/api/note/history')) return pendingFor('history')
    if (url.includes('/api/note/diff')) return pendingFor('diff')
    return Promise.reject(new Error(`unexpected fetch: ${url}`))
  })
  const pending = new Map<string, Resolver>()
  function pendingFor(key: 'history' | 'diff') {
    return new Promise(resolve => {
      pending.set(key, (value: unknown) => {
        resolve({ ok: true, json: async () => value })
      })
    })
  }
  return {
    fetchMock,
    resolve(key: 'history' | 'diff', value: unknown) {
      const r = pending.get(key)
      if (!r) throw new Error(`no pending ${key} fetch`)
      r(value)
    },
  }
}

let controller: ReturnType<typeof makeHistoryController>
const originalFetch = globalThis.fetch

beforeEach(() => {
  cleanup()
  controller = makeHistoryController()
  globalThis.fetch = controller.fetchMock as unknown as typeof globalThis.fetch
})

afterEach(() => {
  globalThis.fetch = originalFetch
})

describe('HistoryView', () => {
  test('loads commits and auto-fetches the default diff pair', async () => {
    render(
      <HistoryView stem="note-a" notePath={null} node={NODE} vault={null} onClose={() => {}} />,
    )
    controller.resolve('history', { commits: COMMITS_A })
    await screen.findByText(/COMMITS · 2 total/)
    await waitFor(() => expect(controller.fetchMock).toHaveBeenCalledTimes(2))
    controller.resolve('diff', { diff: DIFF_BODY, truncated: false })
    expect(await screen.findByText('new line')).toBeDefined()
    expect(screen.getByText('old line')).toBeDefined()
  })

  test('note switch resets to loading and never shows the previous note state', async () => {
    const view = render(
      <HistoryView stem="note-a" notePath={null} node={NODE} vault={null} onClose={() => {}} />,
    )
    controller.resolve('history', { commits: COMMITS_A })
    await screen.findByText(/COMMITS · 2 total/)
    await waitFor(() => expect(controller.fetchMock).toHaveBeenCalledTimes(2))
    controller.resolve('diff', { diff: DIFF_BODY, truncated: false })
    await screen.findByText('new line')

    // Switch the note: the stale commit lines and diff must be gone the moment
    // the new props commit, before note B's history resolves.
    view.rerender(
      <HistoryView stem="note-b" notePath={null} node={NODE} vault={null} onClose={() => {}} />,
    )
    expect(screen.getByText('Loading history...')).toBeDefined()
    expect(screen.queryByText('first commit')).toBeNull()
    expect(screen.queryByText('new line')).toBeNull()

    controller.resolve('history', { commits: COMMITS_B })
    await screen.findByText(/COMMITS · 1 total/)
    // Single commit: no diff pair, so the placeholder shows instead of a diff.
    // The same sentence renders in the commit list and the diff pane.
    expect(screen.getAllByText('Only one version — no diff available.').length).toBeGreaterThan(0)
  })
})
