/**
 * Render tests for UnifiedSearch (QA-307 follow-up): semantic results, loading
 * and errors are derived from a query-keyed store, so a keystroke must
 * invalidate stale results without any effect-side synchronous clearing.
 * The debounce uses real timers (500 ms per fetch trigger).
 */
import { describe, test, expect, vi, beforeEach, afterEach } from 'bun:test'
import { render, screen, waitFor, cleanup } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { UnifiedSearch } from './UnifiedSearch'
import type { NoteNode } from '@/lib/graph'

const NODE_A: NoteNode = {
  id: 'alpha-note',
  title: 'Alpha Note',
  type: 'pattern',
  folder: 'Patterns',
  path: 'Patterns/alpha-note.md',
  tags: ['python'],
  incoming_links: 0,
  mtime: 1700000000000,
}

const NODE_B: NoteNode = {
  id: 'beta-note',
  title: 'Beta Note',
  type: 'pattern',
  folder: 'Patterns',
  path: 'Patterns/beta-note.md',
  tags: ['vault'],
  incoming_links: 0,
  mtime: 1700000000000,
}

type Resolver = (value: unknown) => void
const pendingSearches = new Map<string, Resolver>()

function searchHit(stem: string, title: string) {
  return {
    stem,
    title,
    folder: 'Patterns',
    path: `Patterns/${stem}.md`,
    tags: [] as string[],
    note_type: 'pattern',
    score: 0.9,
    summary: `${title} summary`,
  }
}

function installFetchMock() {
  pendingSearches.clear()
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (!url.includes('/api/search')) {
      return Promise.reject(new Error(`unexpected fetch: ${url}`))
    }
    const q = new URLSearchParams(url.split('?')[1]).get('q') ?? ''
    return new Promise<Response>(resolve => {
      pendingSearches.set(q, resolve as Resolver)
    })
  })
  globalThis.fetch = fetchMock as unknown as typeof globalThis.fetch
  return fetchMock
}

function resolveSearch(q: string, results: unknown[]) {
  const r = pendingSearches.get(q)
  if (!r) throw new Error(`no pending search for "${q}"`)
  r({ ok: true, json: async () => ({ results }) } as unknown as Response)
}

function failSearch(q: string, body: { error: string }) {
  const r = pendingSearches.get(q)
  if (!r) throw new Error(`no pending search for "${q}"`)
  r({ ok: false, status: 500, json: async () => body } as unknown as Response)
}

const originalFetch = globalThis.fetch

beforeEach(() => {
  cleanup()
  localStorage.clear()
  installFetchMock()
})

afterEach(() => {
  globalThis.fetch = originalFetch
})

async function typeSemanticQuery(input: HTMLElement, text: string) {
  const user = userEvent.setup()
  await user.type(input, text)
  // Let the 500 ms debounce lapse so the fetch fires.
  await new Promise(resolve => setTimeout(resolve, 560))
}

describe('UnifiedSearch', () => {
  test('semantic query shows searching state, then query-keyed results', async () => {
    render(<UnifiedSearch nodes={[NODE_A, NODE_B]} vault={null} onSelect={() => {}} />)
    const input = screen.getByPlaceholderText(/Search titles/)
    await typeSemanticQuery(input, '?al')
    resolveSearch('al', [searchHit('alpha-note', 'Alpha Note')])
    expect(await screen.findByText('1 semantic matches')).toBeDefined()
    // The stored results are keyed to this exact query.
    expect(screen.queryByText('Beta Note')).toBeNull()
  })

  test('keystroke invalidates stale results and loading state derives fresh', async () => {
    render(<UnifiedSearch nodes={[NODE_A, NODE_B]} vault={null} onSelect={() => {}} />)
    const input = screen.getByPlaceholderText(/Search titles/)
    await typeSemanticQuery(input, '?al')
    resolveSearch('al', [searchHit('alpha-note', 'Alpha Note')])
    expect(await screen.findByText('1 semantic matches')).toBeDefined()

    // One more character: the stored results no longer match the query, so
    // they must be invisible immediately — before the new fetch resolves.
    const user = userEvent.setup()
    await user.type(input, 'p')
    expect(screen.queryByText('1 semantic matches')).toBeNull()
    expect(screen.queryByText(/Alpha/)).toBeNull()
    expect(screen.getByText('semantic search')).toBeDefined()

    // Let the debounce lapse for the new query before resolving it.
    await new Promise(resolve => setTimeout(resolve, 560))
    resolveSearch('alp', [searchHit('alpha-note', 'Alpha Note')])
    expect(await screen.findByText('1 semantic matches')).toBeDefined()
  })

  test('failed search shows the error row for that query only', async () => {
    render(<UnifiedSearch nodes={[NODE_A]} vault={null} onSelect={() => {}} />)
    const input = screen.getByPlaceholderText(/Search titles/)
    await typeSemanticQuery(input, '?al')
    failSearch('al', { error: 'backend down' })
    expect(await screen.findByText('backend down')).toBeDefined()

    // A new keystroke hides the old query's error immediately.
    const user = userEvent.setup()
    await user.type(input, 'p')
    expect(screen.queryByText('backend down')).toBeNull()
  })
})
