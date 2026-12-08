// lib/useVaultFiles.ts
'use client'

import { useState, useEffect, useRef, useCallback, useMemo } from 'react'
import type { VaultFile } from '@/lib/vaultFile'

export type WsStatus = 'connecting' | 'connected' | 'disconnected'
export type VaultFileTree = Map<string, Map<string, VaultFile[]>>

interface Opts {
  /** Called when a vault .md file is modified externally. Receives the vault-relative path. */
  onNoteModified: (notePath: string) => void
  /**
   * Called when the server emits graph:rebuilt for THIS vault. Caller should
   * fetch a delta (or full refetch as a fallback). ARC-015 step 5: the server
   * now tags the event with the rebuilt vault path, so events for other vaults
   * no longer trigger a refetch.
   */
  onGraphRebuilt: () => void
  /** Vault name or path to connect to. If not specified, uses default vault. */
  vault?: string | null
}

function buildTree(files: VaultFile[]): VaultFileTree {
  const tree: VaultFileTree = new Map()
  for (const file of files) {
    const parts = file.path.replace(/\.md$/, '').split('/')
    const folder = parts.length > 1 ? parts[0] : 'Root'
    const subfolder = parts.length > 2 ? parts[1] : ''
    // QA-006: pull the nested maps/lists into locals so TS can narrow them
    // without `!` assertions. The prior `tree.get(folder)!` /
    // `folderMap.get(subfolder)!` were provably safe (key just initialised
    // above) but fragile under refactor.
    let folderMap = tree.get(folder)
    if (!folderMap) { folderMap = new Map(); tree.set(folder, folderMap) }
    let notes = folderMap.get(subfolder)
    if (!notes) { notes = []; folderMap.set(subfolder, notes) }
    notes.push(file)
  }
  for (const [, subMap] of tree) {
    for (const [, notes] of subMap) {
      notes.sort((a, b) => a.stem.localeCompare(b.stem))
    }
  }
  return tree
}

export function useVaultFiles(opts: Opts): {
  fileTree: VaultFileTree
  wsStatus: WsStatus
  totalFiles: number
} {
  const [files, setFiles] = useState<VaultFile[]>([])
  const [wsStatus, setWsStatus] = useState<WsStatus>('connecting')

  // Connection status resets to 'connecting' the render the vault identity
  // changes (adjust-during-render, React docs); the subscription effect below
  // re-opens the EventSource right after commit and only reports transitions
  // (onopen/onerror), so no effect body needs to set state synchronously.
  const [prevVault, setPrevVault] = useState(opts.vault)
  if (prevVault !== opts.vault) {
    setPrevVault(opts.vault)
    setWsStatus('connecting')
  }

  // Stable refs for callbacks — avoids stale closures in the SSE handler
  const onNoteModifiedRef = useRef(opts.onNoteModified)
  const onGraphRebuiltRef = useRef(opts.onGraphRebuilt)
  useEffect(() => { onNoteModifiedRef.current = opts.onNoteModified }, [opts.onNoteModified])
  useEffect(() => { onGraphRebuiltRef.current = opts.onGraphRebuilt }, [opts.onGraphRebuilt])

  const esRef = useRef<EventSource | null>(null)
  const mountedRef = useRef(true)
  // Bumped on every connect(); handlers capture their own generation and no-op if stale.
  // Prevents a slow-closing old connection's handlers from clobbering a newer
  // connection's state (e.g. when the vault changes and cleanup + reconnect race).
  const generationRef = useRef(0)

  // Fetch the file list. Called on mount/vault-change and whenever the graph is
  // rebuilt (graph:rebuilt implies vault contents changed — e.g. after the
  // summarizer writes new notes, which the incremental file:* events can miss).
  const fetchFiles = useCallback(() => {
    const url = opts.vault ? `/api/files?vault=${encodeURIComponent(opts.vault)}` : '/api/files'
    fetch(url)
      .then(r => r.json())
      .then((data: { files?: VaultFile[] }) => {
        if (mountedRef.current) setFiles(data.files ?? [])
      })
      .catch(err => console.warn('[useVaultFiles] /api/files failed:', err))
  }, [opts.vault])

  const fetchFilesRef = useRef(fetchFiles)
  useEffect(() => {
    fetchFilesRef.current = fetchFiles
  }, [fetchFiles])

  useEffect(() => {
    fetchFiles()
  }, [fetchFiles])

  const connect = useCallback(() => {
    if (!mountedRef.current) return

    // Tag this connection with the current generation. Handlers below no-op once
    // a newer generation has started, so a slow-closing stale connection's events
    // can't clobber the state of the connection that replaced it (e.g. during a
    // vault switch).
    const myGeneration = ++generationRef.current

    const vaultQuery = opts.vault ? `?vault=${encodeURIComponent(opts.vault)}` : ''
    const es = new EventSource(`/api/vault/events${vaultQuery}`)
    esRef.current = es

    es.onopen = () => {
      if (!mountedRef.current || myGeneration !== generationRef.current) return
      setWsStatus('connected')
    }

    es.onmessage = (event: MessageEvent<string>) => {
      if (!mountedRef.current || myGeneration !== generationRef.current) return
      try {
        const msg = JSON.parse(event.data) as {
          type: string
          path?: string
          stem?: string
          noteType?: string
        }
        switch (msg.type) {
          case 'file:created':
            if (msg.path && msg.stem) {
              setFiles(prev => {
                // Deduplicate by path
                if (prev.some(f => f.path === msg.path)) return prev
                return [...prev, { stem: msg.stem!, path: msg.path!, noteType: msg.noteType }]
              })
            }
            break

          case 'file:deleted':
            if (msg.path) {
              setFiles(prev => prev.filter(f => f.path !== msg.path))
            }
            break

          case 'file:modified':
            if (msg.path) {
              onNoteModifiedRef.current(msg.path)
            }
            break

          case 'graph:rebuilt':
            onGraphRebuiltRef.current()
            fetchFilesRef.current?.()
            break
        }
      } catch { /* ignore malformed messages */ }
    }

    es.onerror = () => {
      if (!mountedRef.current || myGeneration !== generationRef.current) return
      // EventSource retries natively unless readyState is CLOSED (e.g. the
      // server rejected the request outright, such as a 400/403 response) —
      // no manual backoff/reconnect logic needed here.
      setWsStatus(es.readyState === EventSource.CLOSED ? 'disconnected' : 'connecting')
    }
  }, [opts.vault]) // reconnect when vault changes

  useEffect(() => {
    mountedRef.current = true
    // connect() opens the EventSource; the 'connecting' status is raised by the
    // adjust-during-render block above when the vault identity changes.
    connect()
    return () => {
      mountedRef.current = false
      esRef.current?.close()
    }
  }, [connect])

  const fileTree = useMemo(() => buildTree(files), [files])

  return { fileTree, wsStatus, totalFiles: files.length }
}
