# Vault Visualizer

An interactive web application for exploring and navigating a ParsidionVault knowledge base through dual-mode reading and graph visualization.

## Table of Contents
- [Overview](#overview)
- [Architecture](#architecture)
- [Features](#features)
  - [Read Mode](#read-mode)
  - [Version History (Git Diff Viewer)](#version-history-git-diff-viewer)
  - [Graph Mode](#graph-mode)
  - [Multi-Tab Support](#multi-tab-support)
  - [File Explorer Sidebar](#file-explorer-sidebar)
  - [Unified Search](#unified-search)
  - [Keyboard Shortcuts](#keyboard-shortcuts)
  - [Real-Time Vault Sync](#real-time-vault-sync)
  - [Multi-Vault Support](#multi-vault-support)
- [Running the Visualizer](#running-the-visualizer)
- [Building Graph Data](#building-graph-data)
- [Data Model](#data-model)
- [State Management](#state-management)
- [Graph Visualization Engine](#graph-visualization-engine)
- [Configuration](#configuration)
- [File Structure](#file-structure)
- [Related Documentation](#related-documentation)

## Overview

**Purpose:** Provide a browser-based interface for reading, navigating, and visually exploring the vault knowledge graph — combining a hierarchical file browser with force-directed graph visualization powered by semantic embeddings and explicit wikilinks.

**Key Features:**
- Dual-mode interface: Read (Markdown rendering) and Graph (force-directed visualization), toggled via a permanent Graph tab in the tab bar
- **Version history viewer** — browse git commits for any note and compare any two with syntax-highlighted diffs
- Multi-tab note browsing with persistent state
- Unified search across titles, tags, and folders (⌘K)
- Interactive graph with per-node neighborhood and full-vault views
- Configurable node sizing (uniform, incoming links, betweenness centrality, recency) and edge coloring (binary opacity, gradient)
- Edge density pruning for large graphs
- Pre-built graph data from vault embeddings (no live queries)

**Requirements:**
- Bun runtime
- Vault with embeddings built (`build_embeddings.py`)
- `graph.json` built via `make graph`

## Architecture

### System Design

```mermaid
graph TB
    subgraph "Browser"
        App[Next.js App]
        Read[ReadingPane]
        Graph[GraphCanvas]
        Search[UnifiedSearch]
        Sidebar[FileExplorer]
        Conflict[ConflictDialog]
    end

    subgraph "Next.js Server (plain next dev/start)"
        SSE["/api/vault/events (SSE)"]
        Watcher[Chokidar Watcher - per vault, ref-counted]
        Broadcast[vaultBroadcast EventEmitter]
    end

    subgraph "Data"
        GJ["graph.json (streamed + ETag/304)"]
        GraphDelta["/api/graph/delta?since="]
        API["/api/note?stem="]
        FilesAPI["/api/files"]
        HistAPI["/api/note/history"]
        DiffAPI["/api/note/diff"]
        Vault[ParsidionVault Notes]
        Git[Git Repo]
    end

    subgraph "Build Pipeline"
        Emb[embeddings.db]
        Builder[build_graph.py]
    end

    App --> Read
    App --> Graph
    App --> Search
    App --> Sidebar
    App --> History[HistoryView]
    Read --> Conflict

    SSE --> Watcher
    Watcher --> Vault
    SSE -->|text/event-stream: file:created/deleted/modified| App
    Broadcast -->|graph:rebuilt| SSE
    SSE -->|graph:rebuilt| App

    App -->|fetch on load| GJ
    App -->|after graph:rebuilt — prefer delta, fall back to full| GraphDelta
    Read -->|fetch on open| API
    Sidebar -->|fetch on mount| FilesAPI
    API --> Vault
    FilesAPI --> Vault
    HistAPI --> Git
    DiffAPI --> Git
    History -->|git log| HistAPI
    History -->|git diff| DiffAPI

    Emb --> Builder
    Builder --> GJ

    class App primary
    class Graph graphBlue
    class Read active
    class Search external
    class Sidebar,Watcher,API,FilesAPI neutral
    class History history
    class Conflict error
    class SSE stream
    class Broadcast,Builder broadcast
    class GJ,Emb database
    class GraphDelta databaseThin
    class HistAPI,DiffAPI historyThin
    class Vault neutralThin
    class Git vcs

    classDef primary fill:#e65100,stroke:#ff9800,stroke-width:3px,color:#ffffff
    classDef graphBlue fill:#0d47a1,stroke:#2196f3,stroke-width:2px,color:#ffffff
    classDef active fill:#1b5e20,stroke:#4caf50,stroke-width:2px,color:#ffffff
    classDef external fill:#4a148c,stroke:#9c27b0,stroke-width:2px,color:#ffffff
    classDef neutral fill:#37474f,stroke:#78909c,stroke-width:2px,color:#ffffff
    classDef history fill:#006064,stroke:#00acc1,stroke-width:2px,color:#ffffff
    classDef error fill:#b71c1c,stroke:#f44336,stroke-width:2px,color:#ffffff
    classDef stream fill:#4a148c,stroke:#9c27b0,stroke-width:3px,color:#ffffff
    classDef broadcast fill:#880e4f,stroke:#c2185b,stroke-width:2px,color:#ffffff
    classDef database fill:#1a237e,stroke:#3f51b5,stroke-width:2px,color:#ffffff
    classDef databaseThin fill:#1a237e,stroke:#3f51b5,stroke-width:1px,color:#ffffff
    classDef historyThin fill:#006064,stroke:#00acc1,stroke-width:1px,color:#ffffff
    classDef neutralThin fill:#37474f,stroke:#78909c,stroke-width:1px,color:#ffffff
    classDef vcs fill:#311b92,stroke:#7c4dff,stroke-width:1px,color:#ffffff
```

### Tech Stack

| Layer | Technology |
|-------|-----------|
| Framework | Next.js + React |
| Graph Rendering | Sigma.js (WebGL) |
| Graph Layout | Custom Newtonian force loop (`lib/useForceLayout.ts`) on a Graphology graph |
| Styling | Tailwind CSS |
| Runtime / Package Manager | Bun |
| Markdown Rendering | react-markdown + remark-gfm |

### Component Hierarchy

```mermaid
graph TD
    Page[app/page.tsx]
    Toolbar[Toolbar.tsx]
    TabBar[TabBar.tsx]
    Search[UnifiedSearch.tsx]
    WsIndicator[Sync Status Dot]
    VaultSel[VaultSelector.tsx]
    VaultStats[VaultStats.tsx]
    SidePanel[SidebarPanel.tsx]
    Sidebar[FileExplorer.tsx]
    Confirm[ConfirmDialog.tsx]
    ReadPanel[ReadingPanePanel.tsx]
    ReadPane[ReadingPane.tsx]
    NoteEditor[reading-pane/NoteEditor.tsx]
    FmInputs[FrontmatterEditorInputs.tsx]
    Conflict[ConflictDialog.tsx]
    FmEditor[FrontmatterEditor.tsx]
    GraphPanel[GraphPanel.tsx]
    GraphCanvas[GraphCanvas.tsx]
    HUD[HUDPanel.tsx]
    HudSec[hud/ section components]
    TempBar[TemperatureBar.tsx]
    NewNote[NewNoteDialog.tsx]
    HistView[HistoryView.tsx]
    CommitList[CommitList.tsx]
    DiffViewer[DiffViewer.tsx]

    Page --> Toolbar
    Toolbar --> TabBar
    Toolbar --> Search
    Toolbar --> WsIndicator
    Toolbar --> VaultSel
    Toolbar --> VaultStats
    Page --> SidePanel
    Page --> ReadPanel
    Page --> GraphPanel
    Page --> NewNote
    Page --> HistView
    SidePanel --> Sidebar
    SidePanel --> Confirm
    ReadPanel --> ReadPane
    ReadPane --> NoteEditor
    NoteEditor --> Conflict
    NoteEditor --> FmEditor
    FmEditor --> FmInputs
    GraphPanel --> GraphCanvas
    GraphPanel --> HUD
    HUD --> HudSec
    HUD --> TempBar
    HistView --> CommitList
    HistView --> DiffViewer

    class Page primary
    class Toolbar,ReadPane,ReadPanel,VaultStats active
    class GraphCanvas,HUD,HudSec,GraphPanel graphBlue
    class SidePanel,Sidebar,TabBar,TempBar neutral
    class Search,WsIndicator,VaultSel external
    class NewNote,Confirm,FmEditor,FmInputs dialog
    class Conflict error
    class HistView,CommitList,DiffViewer history

    classDef primary fill:#e65100,stroke:#ff9800,stroke-width:3px,color:#ffffff
    classDef active fill:#1b5e20,stroke:#4caf50,stroke-width:2px,color:#ffffff
    classDef graphBlue fill:#0d47a1,stroke:#2196f3,stroke-width:2px,color:#ffffff
    classDef neutral fill:#37474f,stroke:#78909c,stroke-width:2px,color:#ffffff
    classDef external fill:#4a148c,stroke:#9c27b0,stroke-width:2px,color:#ffffff
    classDef dialog fill:#880e4f,stroke:#c2185b,stroke-width:1px,color:#ffffff
    classDef error fill:#b71c1c,stroke:#f44336,stroke-width:1px,color:#ffffff
    classDef history fill:#006064,stroke:#00acc1,stroke-width:1px,color:#ffffff
```

> **Note:** `SidebarPanel`, `ReadingPanePanel`, and `GraphPanel` are the ARC-008 container triad extracted from `app/page.tsx`. The reading pane and graph panels stay mounted (only visibility-toggled) so editor state and the force layout survive mode switches.

## Features

### Read Mode

The default mode when opening a note. Provides a distraction-free reading experience:

- Centered column layout (max-width 720px) for comfortable reading
- Metadata header: note type badge, date, confidence level
- Tag pills display below the title
- Full GitHub Flavored Markdown (GFM) rendering
- Wikilinks (`[[stem]]`) rendered as clickable purple text
  - Click → open in current tab
  - Cmd+click → open in new tab
- Related notes section extracted from YAML frontmatter
- Linked Notes section: notes connected by wiki edges in `graph.json` (frontmatter `related:` plus parsight in-body links when the [parsight integration](PARSIGHT.md) is enabled — parsight itself is coming soon / not yet public) — undirected, deduplicated against the Related row
- **Inline editing**: toggle edit mode to modify note body and frontmatter
  - FrontmatterEditor provides structured editing of type, date, confidence, tags, project, sources, and related links with tag autocomplete from the graph
  - Save and delete operations via the note CRUD API

### Version History (Git Diff Viewer)

Browse the git commit history of any vault note and compare any two versions with syntax-highlighted diffs. Requires the vault to be a git repository.

**Entry Points — three ways to open history:**
- **ReadingPane toolbar** — click the `HISTORY` button (visible when viewing any note)
- **File Explorer right-click** — right-click any file item → "View History"
- **Graph node right-click** — right-click any node → "View History"

**Layout:**

```text
┌─ Toolbar (← Back  stem — Version History  [UNIFIED|SPLIT|WORDS]) ──┐
├─────────────────────────────────────────────────────────────────────┤
│  CommitList (240px)    │  DiffViewer (flex 1)                       │
│                        │                                             │
│  COMMITS · N total     │  +12 additions  −5 deletions  note.md      │
│                        │  ─────────────────────────────────         │
│  [FROM] [TO] abc1234   │  old line  │  new line                     │
│  commit message        │  ...       │  ...                           │
│  3h ago · latest       │                                             │
│                        │                                             │
│  [FROM] [TO] def5678   │                                             │
│  commit message        │                                             │
│  1d ago                │                                             │
└────────────────────────┴─────────────────────────────────────────────┘
```

**Commit List:**
- Each row has independent **[FROM]** and **[TO]** badge buttons
- Clicking FROM sets the base revision; clicking TO sets the comparison target
- FROM and TO cannot be the same commit (setting one to the other's value auto-clears it)
- Defaults to FROM = latest commit, TO = previous commit on open
- Single-commit notes show "Only one version — no diff available"

**Diff Modes (toggle in toolbar):**

| Mode | Description |
|------|-------------|
| UNIFIED | Single column, `+`/`-`/space prefixes, line numbers on left |
| SPLIT | Two columns side by side (FROM left, TO right), aligned line pairs, red/green backgrounds |
| WORDS | Inline word-level diff — red strikethrough for removed words, green for added words |

Default mode is **SPLIT**.

**Edge cases:**
- No git history → "No version history found"
- Single commit → FROM shown read-only, diff panel shows message
- FROM or TO unset (the auto-clear makes `from === to` unreachable) → diff panel shows "Select FROM and TO commits to compare."
- Diff > 5000 lines → truncated with notice

### Graph Mode

Interactive force-directed graph for exploring note relationships:

**Full Vault View (default)**
- Renders all notes and edges simultaneously; this is what loads on start (`neighborhoodCenter` is `null`)

**Local (Neighborhood) View**
- Plain-clicking a node focuses a 2-hop neighborhood around it (see Interactions below)
- Uses wiki edges (explicit wikilinks) for BFS traversal
- Shows semantic edges within the neighborhood
- The top-right scope indicator (placed to avoid overlapping the HUD) names the centered stem with a "· 2 hops" badge
- "Show Full Vault ⤢" in the scope indicator returns to the full graph; "Show Neighborhood ⤡" re-focuses the active note; clicking the canvas background also exits to full vault

**Visual Encoding**

| Element | Encoding |
|---------|---------|
| Node color | Note type (pattern, debugging, research, project, tool, language, framework, knowledge, rule, fork, daily) |
| Node size | Configurable: uniform, incoming link count (logarithmic), betweenness centrality, or recency (newer = larger) |
| Wiki edge | Solid line — explicit wikilinks |
| Semantic edge | Solid line — embedding similarity above threshold; color mode: binary (opacity) or gradient (blue to red) |

**Interactions**
- Click node → focuses its 2-hop neighborhood, highlights its immediate neighbors, and flies the camera to it (no tab change)
- Shift+click → opens the note in the current tab and switches to Read mode; Cmd/Ctrl+click → opens it in a new tab
- Right-click node → context menu: "Open in Reading Pane" / "View History", plus the Path Finder controls (see below)
- Drag node → pins position, reheats physics simulation
- Click background → exits neighborhood focus back to the full vault
- Hover node → shows label (if labels-on-hover mode is active)

#### Path Finder

A node-right-click menu item traces the shortest wiki-link path between two notes. The path is computed by BFS over non-overlay wiki edges only (`findWikiPath` in `lib/useGraphCanvasInteractions.ts`, QA-004); semantic edges are ignored so routes reflect explicit structural links.

- **◎ Set Path Origin** — mark the right-clicked node as the path source (its stem is held in a ref, not component state, so it survives re-renders without re-running layout)
- **⚡ Find Path Here** — shown on every other node once an origin is set; clicks run the BFS, highlight the resulting node/edge set on the canvas, and surface a toast breadcrumb of the form `Note A → Note B → Note C`
- **✕ Clear Path Origin** — shown when the right-clicked node is the current origin; clears the source and any highlighted path

If no wiki-link path exists between the two notes, a "No wiki-link path found" toast appears and the origin stays set so a different destination can be tried.

#### HUD Panel

Floating overlay in the bottom-left of the graph canvas. Draggable via its title bar. The panel is composed of section components under `components/hud/` (`StatsSection`, `AppearanceSection`, `SourceSection`, `FilterSection`, `EdgeDensitySection`, `LayoutSection`, `Tip`).

**Display Controls**
- Semantic similarity threshold (slider range 0.60–0.99)
- Graph source: Semantic vs. Wiki
- Overlay edges (show opposite type at low opacity)
- Node type filter checkboxes
- Show daily notes toggle
- Filter nodes by similarity toggle (show only nodes connected by semantic edges above threshold)
- Hide isolated nodes toggle
- Labels on hover only toggle

**Edge Color Mode**
- Binary — semantic edges use opacity-based gray; wiki edges use purple
- Gradient — semantic edges colored blue (weak) to red (strong) by similarity score

**Node Size Mode**
- Uniform — equal size for all nodes
- Links — sized by incoming wikilink count (logarithmic scale)
- Centrality — sized by betweenness centrality (computed via BFS; disabled for graphs exceeding 500 nodes)
- Recency — newer notes are larger, older notes are smaller

**Edge Density** (shown only when graph has >2000 edges)
- Toggle to enable per-node edge pruning
- Max edges per node slider (3–20, default 8)
- Keeps the K strongest connections per node to reduce visual clutter

**Physics Controls**
- Scaling ratio (node repulsion strength)
- Gravity (attraction to center)
- Slow down (cooling rate)
- Edge weight influence
- Start temperature
- Stop threshold
- Pause / Resume layout button
- Reset to defaults

**Statistics**
- Visible node count
- Visible edge count
- Average semantic similarity score
- Expandable detail panel: average degree, max degree, graph density, connected component count, top 5 hub nodes by degree, and a `body links` chip when `graph.json` carries `meta.parsight_body_links`

**Temperature Bar**
- Visual indicator of simulation energy (0 to 1.0)
- Hotter = nodes still moving; cooler = converging

### Multi-Tab Support

- Maximum 20 open tabs
- Each tab: colored type dot, note title, close button (✕)
- Active tab: highlighted with distinct background and bottom border
- Tabs scroll horizontally on overflow
- Tab state persisted to `localStorage`
- All persisted tabs are kept on load — tabs for notes absent from `graph.json` remain valid
- Switching tabs updates content immediately (cached)

### File Explorer Sidebar

- Nested folder structure (one level of subfolders)
- Expand/collapse folders via chevrons
- Notes sorted alphabetically within folders
- Active note highlighted (indigo left border + background tint)
- Clicking a note in Graph mode also flies camera to that node
- **Right-click context menu** on any file item: Open, View History, Delete
- Resizable via drag handle (180px–400px)
- Collapsible via hamburger button (☰) in toolbar
- Auto-collapses on mobile viewports (<768px)
- Width persisted to `localStorage`
- Note count shown in header

### Unified Search

Activated with **⌘K** — four modes selectable by prefix:

| Prefix | Mode | Description |
|--------|------|-------------|
| *(none)* | Title | Fuzzy match on note titles and stem IDs |
| `#tag` | Tag | Exact tag match |
| `/path` | Folder | Prefix match on vault-relative path |
| `?query` | Semantic | Meaning-based search via `vault_search.py` (parsight backend when available, embeddings fallback) — debounced, shows note summaries |

- Up to 8 results shown per query
- Each result: colored type dot, title with match highlighting, folder path, tags
- Keyboard navigation: ↑↓ to move, ⏎ to open, ⌘⏎ for new tab
- Click → open in current tab; Cmd+click → new tab
- In Graph mode: opening a result flies camera to that node
- Lexical modes are served from `graph.json` with no server round-trips; `?semantic` calls `GET /api/search`
- Semantic mode requires the parsidion scripts to be installed (or a source checkout); when no backend can serve the query (no `embeddings.db`, no parsight daemon) the route degrades to literal body-text grep and the dropdown shows those matches instead of an error row (see the degradation contract under the API reference). Genuine failures (spawn error, timeout) still surface as an error row, and the lexical modes keep working. Results are limited to notes present in `graph.json`.

### Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| ⌘K / Ctrl+K | Focus search input |
| ⌘B / Ctrl+B | Toggle sidebar |
| ⌘\ / Ctrl+\ | Switch to Graph mode |
| ⌘E / Ctrl+E | Enter edit mode (when viewing a note) |
| ⌘S / Ctrl+S | Save note (when editing) |
| Esc | Close search dropdown or an open dialog, cancel edit |
| ↑ ↓ (search) | Navigate results |
| ⏎ (search) | Open selected result |
| ⌘⏎ (search) | Open selected result in new tab |

> **Note:** Switching back to Read mode is done by clicking a note tab in the tab bar; there is no dedicated keyboard shortcut for Read mode.

### Real-Time Vault Sync

The visualizer maintains a Server-Sent Events (SSE) connection to the Next.js server for live vault updates. The app runs on plain `next dev` / `next start` — there is no custom server; the stream is a route handler at `app/api/vault/events/route.ts`.

**SSE Connection**
- Endpoint: `GET /api/vault/events?vault=<name>` (`text/event-stream`)
- Client opens it with the browser's `EventSource` API (in `lib/useVaultFiles.ts`)
- Reconnection is native to `EventSource` — the browser retries automatically with its own backoff; the client reports `connecting` while the stream is down and `connected` once `onopen` fires
- Same-origin guard (`requireSameOrigin`) is applied before the stream opens; the vault path is validated against `vaults.yaml`
- Connection status indicator in toolbar: green (connected), amber (connecting), red (disconnected)

**Server-Side Watcher**
- A reference-counted `chokidar` watcher is created per vault (module-level registry inside the route handler). It is shared across concurrent SSE connections for the same vault and closed only when its last subscriber disconnects.
- The watcher ignores the standard excluded dirs (`.obsidian`, `Templates`, `.git`, `.trash`, `TagsRoutes`), dot-files, and anything that is not a `.md` file, and waits for writes to settle (`awaitWriteFinish`) before emitting.
- `graph:rebuilt` events from `lib/vaultBroadcast.server.ts` (an EventEmitter) are forwarded to every subscriber — this is how clients learn that `graph.json` was regenerated. The broadcast carries the rebuilt vault path so subscribers scoped to a different vault can ignore it.
- A 15-second `: keepalive` SSE comment frame keeps the connection alive behind proxies that close idle connections (e.g. nginx's default 60s `proxy_read_timeout`). The bytes reset intermediary idle timers without triggering a client-side message handler.

**Live Updates (event payload)**
- `file:created` → note appears in FileExplorer immediately (no reload)
- `file:deleted` → note is removed from the sidebar instantly
- `file:modified` → modified note auto-refreshes in read mode (scroll position preserved)
- `graph:rebuilt` → clients request an incremental delta from `/api/graph/delta` (falling back to a full `graph.json` refetch when the server signals no cached baseline) and reload the file list

**Conflict Detection**
- When saving a note that was modified externally, a `ConflictDialog` appears
- Three resolution options:
  1. **Take theirs** — use the server version
  2. **Keep mine** — overwrite with your edits
  3. **Merge** — manual editor with split/unified diff view

**External Modification Warning**
- If a note is modified externally while you are editing it, a warning appears
- Saving triggers conflict detection to prevent data loss

### Multi-Vault Support

The visualizer supports multiple isolated vaults, allowing you to switch between work, personal, or project-specific knowledge bases.

**Setup**

Create a vaults configuration file at `~/.config/parsidion/vaults.yaml`:

```yaml
vaults:
  work: ~/WorkVault
  personal: ~/PersonalVault
  team: ~/shared/team-vault
```

**Vault Selector**

- Dropdown in the toolbar (left of the vault-sync status indicator)
- Shows all configured vaults plus "default"
- Persists selection to localStorage (`vv:selectedVault`)
- Switching vaults clears the content cache and resets tabs

**Vault-Aware Components**

| Component | Behavior |
|-----------|----------|
| FileExplorer | Re-fetches file list from `/api/files?vault=name` |
| ReadingPane | Loads notes via `/api/note?vault=name&stem=...` |
| GraphCanvas | Graph data is vault-specific (separate `graph.json` per vault) |
| SSE stream | Reconnects to `/api/vault/events?vault=name` on switch |

**API Endpoints**

All API routes accept an optional `vault` query parameter:

| Endpoint | Vault Parameter |
|----------|-----------------|
| `GET /api/files?vault=<name>` | List files in specified vault |
| `GET /api/note?vault=<name>&stem=<stem>` | Read note from vault |
| `POST /api/note?vault=<name>` | Save note to vault |
| `GET /api/note/history?vault=<name>&stem=<stem>` | Git history for vault |
| `GET /api/note/diff?vault=<name>&...` | Git diff in vault |
| `GET /api/graph?vault=<name>` | Serve graph.json from vault root (streamed, with `ETag`/`If-None-Match` → `304`) |
| `GET /api/graph/delta?vault=<name>&since=<timestamp>` | Incremental diff against a prior `meta.generated` baseline (ARC-015) |
| `POST /api/graph/rebuild?vault=<name>` | Rebuild vault's graph.json |
| `GET /api/vault/events?vault=<name>` | SSE stream of file/create/modify/delete and `graph:rebuilt` events |
| `GET /api/vaults` | List available vaults |
| `GET /api/stats?vault=<name>` | Pending summary count for the vault |
| `GET /api/health?vault=<name>&fast=1` | Composite vault health report (ENH-007; `fast=1` skips the metadata-quality dimension) |
| `POST /api/summarize?vault=<name>` | Spawn the summarizer subprocess for the vault (auth required) |
| `GET /api/summarizer/status?vault=<name>` | Live summarizer run progress (processed/written/skipped/errors, pct) |
| `GET /api/search?vault=<name>&q=<query>&top=<n>` | Semantic search via `vault_search.py` (spawned subprocess) |

**Fallback Behavior**

When no `vaults.yaml` exists or only one vault is configured:
- Vault selector is hidden in the toolbar
- All operations use the default vault: the `default:` key in `vaults.yaml` if present, else the `VAULT_ROOT` environment variable as a fallback, else `~/ParsidionVault` (legacy `~/ClaudeVault` if it exists and `~/ParsidionVault` does not)

## Running the Visualizer

### Development

```bash
# Install dependencies (first time only)
make visualizer-setup

# Build graph data from vault
make graph

# Start dev server (port 3999)
cd visualizer
bun dev
```

Open `http://localhost:3999` in your browser.

### Production

```bash
make build-visualizer         # Compile Next.js production build
cd visualizer && bun start    # Start production server on port 3999
make stop-visualizer          # Kill the process on port 3999
```

### Authentication and Network Exposure

The visualizer is the only network-facing component in the project. It binds to loopback (`127.0.0.1`) in both dev and production (`bun dev` / `bun start` scripts pin `-H 127.0.0.1 --port 3999`). Every API route is wrapped by `withApi` (`lib/apiAuth.ts`), which applies four guards in this order:

| Guard | What it covers | Default behaviour |
|---|---|---|
| `requireLocalHost` | Every method | SEC-001 DNS-rebinding defence: rejects requests whose `Host` header is not a loopback name (`127.0.0.1`, `localhost`, `::1`) on the expected port (`PORT`, default 3999). Returns 403. An absent `Host` header (non-browser client) is allowed through to the token guard. |
| `requireToken` | Every method (GET and mutation) | No-op unless `VISUALIZER_TOKEN` is set at server start. When set, every request must carry `Authorization: Bearer <token>`; comparison is constant-time. Returns 401 on missing/mismatched token. |
| `requireSameOrigin` | Every method | Rejects any request with `Sec-Fetch-Site: cross-site` (a drive-by page cannot trigger server-side side effects like recursive directory walks). Returns 403. Non-browser clients typically omit the header and are allowed through (then gated by `requireToken` if a token is configured). |
| `requireAuth` (mutation methods only) | POST/PUT/DELETE/PATCH | Rejects the request if `Content-Type` is not `application/json` (defeats cross-site form CSRF that would bypass the preflight). Returns 415. Mutations are additionally capped at a 10 MiB body (`Content-Length` check, SEC-030) — returns 413 when exceeded. |

**SEC-102 note:** `requireToken` runs on GET handlers as well as mutations — earlier releases only checked the token inside `requireAuth`, which read routes did not call. Setting `VISUALIZER_TOKEN` now gates both reads and writes.

Configure the token by exporting it before starting the server, or by placing it in `visualizer/.env.local` (Next.js loads `.env.local` automatically):

```bash
# visualizer/.env.local
VISUALIZER_TOKEN=<long-random-string>
```

Vault selection does not use `.env.local`: vaults come from `vaults.yaml` (the `default:` key plus the named entries the toolbar selector offers). `VAULT_ROOT` exists only as a fallback default when `vaults.yaml` has no `default:` key. New installs resolve to `~/ParsidionVault`, with the legacy `~/ClaudeVault` fallback handled in code.

If you expose the visualizer beyond loopback (LAN, tunnel), set `VISUALIZER_TOKEN`. The same-origin guard prevents browser drive-by attacks; the token prevents non-browser clients from reading or mutating the vault.

## Building Graph Data

The `graph.json` file is a pre-computed snapshot of vault relationships stored in the vault root (e.g. `~/ParsidionVault/graph.json`). Each vault has its own `graph.json`; the file is gitignored and rebuilt locally. Rebuild it whenever notes are added, removed, or embeddings are updated.

Frontmatter `related:` fields are the always-on source of wiki edges; when the optional [parsight integration](PARSIGHT.md) is enabled, wiki edges also include parsight's in-body `[[wikilinks]]`/markdown-link extraction (`--no-parsight` opts out) — edge kinds are unchanged either way (`kind: 'wiki'`).

### Prerequisites

1. Vault must have embeddings built:
   ```bash
   uv run --no-project ~/.claude/skills/parsidion/scripts/build_embeddings.py
   ```

2. Run the graph builder:
   ```bash
   make graph                        # Include Daily notes (default)
   uv run --no-project ~/.claude/skills/parsidion/scripts/build_graph.py --no-daily  # Exclude Daily folder notes
   ```

### Graph Builder Options

```bash
uv run --no-project ~/.claude/skills/parsidion/scripts/build_graph.py [OPTIONS]

Options:
  --include-daily        Include Daily folder notes (default; flag kept for backward compatibility)
  --no-daily             Exclude Daily folder notes
  --no-parsight            Skip parsight in-body wiki-edge enrichment
  --no-schema            Skip writing graph.schema.json alongside graph.json (ARC-038)
  --min-threshold FLOAT  Minimum cosine similarity floor for semantic edges (default: 0.70)
  --max-neighbors INT    Maximum semantic edges kept per note, strongest first (default: 15; 0 disables the cap and emits every pair above --min-threshold)
  --incremental          Reuse the previous graph.json and recompute only notes whose mtime changed since meta.generated; falls back to a full rebuild when the previous graph is missing or was built with different parameters (schema_version, min_semantic_threshold, max_neighbors, include_daily)
  --output PATH          Output path for graph.json (default: {vault}/graph.json)
  --vault PATH           Custom vault root path
```

Semantic edges use a **top-K nearest-neighbours** policy (ENH-001): each note keeps at most `--max-neighbors` of its strongest semantic neighbours (default 15), with `--min-threshold` retained as a floor. This caps graph density regardless of how topically clustered the vault is — keeping sparse notes connected while preventing dense clusters (e.g. hundreds of mutually-similar `pattern` notes) from emitting quadratic noise. A pair is kept if *either* endpoint selects the other, so a thin note that lists a hub among its top-K stays connected even when the hub does not reciprocate. `meta.max_neighbors` records the policy in effect. Wiki edges (explicit `[[wikilinks]]`) are never affected by the cap.

### Processing Pipeline

```mermaid
graph LR
    NI[note_index table]
    EM[note_embeddings table]
    Norm[L2-normalize vectors]
    Cos[Cosine similarity matrix]
    Filter[Filter by threshold]
    Wiki[Parse related fields]
    JSON[graph.json]

    NI --> Norm
    EM --> Norm
    Norm --> Cos
    Cos --> Filter
    Filter --> JSON
    Wiki --> JSON

    class NI,EM database
    class Cos primary
    class Filter warning
    class Wiki external
    class JSON active
    class Norm neutral

    classDef primary fill:#e65100,stroke:#ff9800,stroke-width:3px,color:#ffffff
    classDef active fill:#1b5e20,stroke:#4caf50,stroke-width:2px,color:#ffffff
    classDef external fill:#4a148c,stroke:#9c27b0,stroke-width:2px,color:#ffffff
    classDef neutral fill:#37474f,stroke:#78909c,stroke-width:2px,color:#ffffff
    classDef database fill:#1a237e,stroke:#3f51b5,stroke-width:2px,color:#ffffff
    classDef warning fill:#ff6f00,stroke:#ffa726,stroke-width:2px,color:#ffffff
```

## Data Model

### `NoteNode`

```typescript
{
  id: string           // Unique stem identifier
  title: string        // Display title
  type: string         // Note type: pattern | debugging | research | project |
                       //   tool | language | framework | knowledge | rule | fork | daily
  folder: string       // Top-level vault folder (e.g., "Patterns", "Daily")
  path: string         // Vault-relative path
  tags: string[]       // Note tags
  incoming_links: number  // Count of wiki links pointing to this note
  mtime: number        // File modification time (Unix timestamp)
  status?: 'live' | 'superseded'  // Supersession state; absent means live
}
```

### `GraphEdge`

```typescript
{
  s: string            // Source node stem
  t: string            // Target node stem
  w: number            // Weight: 0–1 for semantic, 1.0 for wiki
  kind: 'semantic' | 'wiki'
}
```

### `GraphData` (graph.json root)

```typescript
{
  meta: {
    generated: string          // ISO timestamp of build
    note_count: number
    edge_count: number
    min_semantic_threshold: number
    schema_version?: number    // on-disk graph.json shape version (GRAPH_SCHEMA_VERSION in build_graph.py); required since ENH-002 (schema_version 2)
    include_daily?: boolean    // whether Daily-folder notes are included in the node set (ENH-002); participates in the incremental-compatibility check
    max_neighbors?: number     // max semantic edges kept per note (top-K nearest neighbours); 0 disables the cap. Absent on graphs built before ENH-001
    incremental?: boolean      // true when this graph was produced by an incremental rebuild (ENH-002); absent on full-rebuild graphs
    parsight_body_links?: number  // wiki edges contributed by parsight body-link enrichment (absent when skipped or added nothing)
    parsight_body_status?: string // outcome of parsight body-link enrichment when attempted (absent under --no-parsight): 'fresh' = ran; 'skipped:index-stale' / '-absent' / '-invalid' = non-fresh index; 'unavailable' / 'error' = backend failure
  }
  nodes: NoteNode[]
  edges: GraphEdge[]
}
```

### `VaultFile` (SSE events and /api/files)

```typescript
{
  stem: string         // Filename without extension — e.g. "foo" for "Patterns/foo.md"
  path: string         // Path relative to vault root — e.g. "Patterns/foo.md"
  noteType?: string    // Frontmatter `type` field, if present
}
```

### `WsStatus`

```typescript
type WsStatus = 'connecting' | 'connected' | 'disconnected'
```

### API Routes

**`GET /api/note?stem=<stem>`**

Returns the Markdown content for a note identified by its stem ID.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `stem` | string | Yes* | Vault note stem (*required if `path` not provided) |
| `path` | string | No | Vault-relative path (for disambiguation when multiple notes share the same stem) |
| `vault` | string | No | Vault name (from vaults.yaml) |

**Response (200):** JSON `{ content: string, path: string, mtimeMs: number }` — raw Markdown, vault-relative path, and the file's modification time (used as the `baseMtimeMs` conflict baseline when saving)

**Response (404):** JSON error — note not found

**`POST /api/note`** — Update (overwrite) an existing note. Accepts `vault` from the query string or the JSON body (query wins; ARC-002).
Body: `{ stem?: string, path?: string, content: string, baseMtimeMs?: number, vault?: string }` — identify the note by `stem` or `path` (`path` wins when both resolve, avoiding stem collisions across folders)
- If `baseMtimeMs` is provided, the server compares it to the file's current `mtimeMs`. If the file's mtime is strictly greater, the note was modified externally and the save is refused with HTTP 409.
- Response (200): `{ ok: true, mtimeMs: number }` — save succeeded; the returned `mtimeMs` becomes the caller's next `baseMtimeMs`.
- Response (409): `{ error: "...", conflict: true, serverContent: string, mtimeMs: number }` — conflict detected. The client should offer to merge or overwrite using `serverContent` as the new base. All conflict responses use the `{error, ...}` shape (ARC-040).

**`PUT /api/note`** — Create a new note at a vault-relative path.
Body: `{ path: string, content: string, vault?: string }` (vault also accepted as a query parameter). Returns 409 (`{ error: "Note already exists" }`) if the note already exists. Only `.md` files may be created, and never inside hidden or excluded directories (`Templates`, `TagsRoutes` — SEC-002).

**`DELETE /api/note?stem=<stem>`** — Delete a note by stem.

**`POST /api/graph/rebuild`** — Trigger a server-side `build_graph.py` run to regenerate `graph.json`. Broadcasts a `graph:rebuilt` event via `vaultBroadcast` to all connected SSE clients.

**`GET /api/graph`** — Serve the vault's `graph.json` file.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `vault` | string | No | Vault name (from vaults.yaml) |

**Response (200):** The `graph.json` file content (JSON), streamed via `fs.createReadStream` rather than buffered in memory. The response carries a strong `ETag` derived from the file's mtime and size, plus `Cache-Control: no-cache` so every re-use revalidates.
**Response (304):** Returned when the request's `If-None-Match` matches the current `ETag` — the body is empty and the client reuses its cached copy.
**Response (404):** `graph.json` not found in the vault.

**`GET /api/graph/delta?since=<timestamp>`** — Incremental graph diff (ARC-015). After a `graph:rebuilt` SSE event, clients prefer this endpoint over re-fetching the full `graph.json`. The server partitions the on-disk `graph.json` against a cached snapshot matching `since` and returns only the added/removed nodes and edges.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `since` | string | Yes | `meta.generated` timestamp of the snapshot the client currently holds (omitted → `{full: true}`) |
| `vault` | string | No | Vault name (from vaults.yaml) |

**Response (200, delta):** `{ full: false, generated, addedNodes, removedNodes, addedEdges, removedEdges }` — the client applies the patch in `lib/graph.ts:applyGraphDelta`.
**Response (200, full sentinel):** `{ full: true, reason, generated? }` — the baseline is unknown/evicted, or the delta exceeds 40% of the prior node count (e.g. vault switch, mass rebuild). The client must fall back to `GET /api/graph`.
**Response (404):** `graph.json` not found in the vault.

The server retains up to 8 historical snapshots per vault in module scope (keyed by `generated`), so the common case — refetching after the last 1-2 rebuilds — hits the cache. A miss is correct, just suboptimal: the client does a full refetch.

**`GET /api/vaults`** — List available vaults from `vaults.yaml`.

**Response (200):** `{ vaults: VaultInfo[], defaultVault: string }` where each `VaultInfo` has `{ name, path, isDefault }`.

**`GET /api/vault/events`** — Server-Sent Events stream of vault file changes for live sync. Replaces the retired `ws`-based `/ws/vault` endpoint.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `vault` | string | No | Vault name (from vaults.yaml) |

**Response (200):** `text/event-stream`. Each `data:` line is a JSON object with a `type` of `file:created`, `file:deleted`, `file:modified`, or `graph:rebuilt`. Same-origin guard applied before the stream opens; vault path is validated against `vaults.yaml`. A reference-counted `chokidar` watcher is created per vault and shared across concurrent connections.

**`GET /api/stats`** — Lightweight vault health probe used by the toolbar's `VaultStats` chip.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `vault` | string | No | Vault name (from vaults.yaml) |

**Response (200):** `{ pendingSummaries: number }` — count of entries in the vault's `pending_summaries.jsonl`.

**`GET /api/health`** — Composite vault health report (ENH-007). Runs `vault-stats --health --json` via `lib/vaultStatsServer.ts` so the visualizer and the CLI share the same scoring code. Expensive on large vaults (the metadata-quality dimension walks every note), so the client polls on demand rather than on the `/api/stats` cadence.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `vault` | string | No | Vault name (from vaults.yaml) |
| `fast` | `1` | No | Skip the metadata-quality dimension (reported with a neutral score and `detail='skipped (--fast)'`) |

**Response (200):** `VaultHealthReport` — `{ vault, overall, grade, dimensions: HealthDimension[], note_types, warnings }`, where each `HealthDimension` is `{ name, score, weight, detail, action }` (`action` is a concrete remediation command, or null when the dimension is healthy).
**Errors:** 400 invalid vault · 503 `vault-stats` script not found · 500 health computation failed (including timeout).

**`POST /api/summarize`** — Spawn the Parsidion summarizer subprocess (`summarize_sessions.py`) for the vault. Auth-required (mutation route).

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `vault` | string | No | Vault name (from vaults.yaml) |

**Response (200):** `{ started: true, pid: number }`. **Response (409):** `{ error: "Summarizer already running", alreadyRunning: true }` — a summarizer is already running (ARC-040 `{error, ...}` shape). **Response (400):** invalid vault or vault directory missing.

**`GET /api/summarizer/status`** — Live progress for a running summarizer (polled by `VaultStats` while a run is in flight).

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `vault` | string | No | Vault name (from vaults.yaml) |

**Response (200):** `{ running: boolean, error?: string, progress: Progress | null, pendingSummaries: number }` where `Progress` is `{ total, processed, written, skipped, errors, current, pct }`.

**`GET /api/search?q=<query>`** — Semantic vault search. Spawns `vault_search.py --json` (parsight daemon backend when available, embeddings fallback — see [PARSIGHT.md](PARSIGHT.md)).

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `q` | string | Yes | Natural-language query (trimmed, max 512 chars) |
| `top` | number | No | Max results, clamped 1–20 (default 8) |
| `vault` | string | No | Vault name (from vaults.yaml) |

**Response (200):** `{ results: [{ stem, title, folder, path, tags, note_type, score, summary }], degraded: boolean, tookMs }` — `path` is vault-relative.

**Degradation contract:** when the vault has no `embeddings.db` and no parsight daemon serves it, the route does **not** fail. It falls back to `vault_search.py` standalone grep mode, which scans note bodies directly (no index needed) and returns literal substring matches. Degraded responses carry `degraded: true` and differ from semantic results in three ways: only note **bodies** are searched (a title-only match is found only if the body contains the term), the query is matched as a **literal string** (regex metacharacters are escaped, not interpreted), and results are in vault-walk order rather than relevance order (scores are reported as 0). The scan is capped at 200 notes with results sliced to `top`. `degraded: false` means a real backend (parsight or embeddings) served the query, including empty-result responses. Run `uv run --no-project ~/.claude/skills/parsidion/scripts/build_embeddings.py` in the vault (or start parsight) to restore full semantic search.

**Errors:** 400 invalid query/vault · 429 concurrent-search limit · 502 search failed (spawn failure, timeout, or unparseable output — including a failed grep fallback) · 503 `vault_search.py` not found.

**`GET /api/files`** — Returns the complete vault file tree.

**Response (200):** `{ files: VaultFile[] }` — flat array of all vault markdown files with stem, path, and noteType

**`GET /api/note/history?stem=<stem>`** — Returns the git commit log for a note.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `stem` | string | Yes* | Vault note stem (*required if `path` not provided) |
| `path` | string | No | Vault-relative path (for disambiguation when multiple notes share the same stem) |

**Response (200):** `{ commits: CommitEntry[] }` where each entry has `{ hash, shortHash, date, message }`. Returns `{ commits: [] }` when the vault has no git history (not an error).

**`GET /api/note/diff?stem=<stem>&from=<hash>&to=<hash>`** — Returns a unified diff between two commits.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `stem` | string | Yes* | Vault note stem (*required if `path` not provided) |
| `path` | string | No | Vault-relative path (for disambiguation when multiple notes share the same stem) |
| `from` | string | Yes | Base commit SHA (4–40 hex chars) |
| `to` | string | Yes | Target commit SHA, or `working` for the uncommitted working tree |

**Response (200):** `{ diff: string, truncated: boolean }` — raw unified diff text; `truncated` is true when the diff exceeded 5000 lines.

Both history routes path-traverse-protect with `guardPath()` (same pattern as `/api/note`) and validate SHA parameters against `/^[a-f0-9]{4,40}$|^working$/`.

## State Management

All application state is managed by the `useVisualizerState` hook (`lib/useVisualizerState.ts`) and the `useVaultFiles` hook (`lib/useVaultFiles.ts`). `useVisualizerState` is a thin orchestrator (ARC-037) over three focused slices — `useVaultSelection`, `useNoteTabs`, and `useGraphControls` — composing their state into one `useMemo`-stabilized object whose public surface is ~70 keys. State is split into categories:

**Vault State**

| Key | Type | Description |
|-----|------|-------------|
| `selectedVault` | `string \| null` | Currently selected vault name (null = default) |
| `setSelectedVault(vault)` | callback | Switch vaults (clears cache and tabs on change) |

**Tab / View State**

| Key | Type | Description |
|-----|------|-------------|
| `openTabs` | `string[]` | Array of open note stems |
| `activeTab` | `string \| null` | Currently displayed note stem |
| `viewMode` | `'read' \| 'graph'` | Current display mode |
| `neighborhoodCenter` | `string \| null` | Stem at the center of the local 2-hop view; `null` means full vault |
| `isLayoutRunning` | `boolean` | Whether the force simulation is active (paused when leaving Graph mode) |

**History Mode State**

| Key | Type | Description |
|-----|------|-------------|
| `historyMode` | `boolean` | Whether the history viewer is active |
| `historyNote` | `string \| null` | Stem of the note whose history is being viewed |
| `historyPath` | `string \| null` | Vault-relative path for disambiguation |
| `openHistory(stem, path?)` | callback | Enters history mode; saves current `viewMode` for restoration |
| `closeHistory()` | callback | Exits history mode; restores `viewMode` to its pre-history value |

**Sidebar State**

| Key | Type | Description |
|-----|------|-------------|
| `sidebarWidth` | `number` | Width in pixels (180–400) |
| `sidebarCollapsed` | `boolean` | Whether sidebar is hidden |

**Content Cache & Sync**

| Key | Type | Description |
|-----|------|-------------|
| `fetchNoteContent(stem, path?)` | callback | Fetch note content (cache-first; the in-memory cache is a ref internal to `useNoteTabs`) |
| `invalidateNote(stem, path?)` | callback | Evict cached content when external modification detected |
| `saveNote(stem, content, lastModified?, path?)` | callback | Save with optional conflict detection |
| `deleteNote(stem)` | callback | Delete a note by stem |
| `createNote(path, content)` | callback | Create a new note at a vault-relative path |

**Live-Sync State** (from `useVaultFiles`)

| Key | Type | Description |
|-----|------|-------------|
| `fileTree` | `VaultFileTree` | Nested Map<folder, Map<subfolder, VaultFile[]>> |
| `wsStatus` | `WsStatus` | SSE/EventSource connection state (type name retained for brevity) |
| `totalFiles` | `number` | Total vault note count |

**Graph Controls** (all persisted to `localStorage` with `vv:` prefix)

| Key | Default | Description |
|-----|---------|-------------|
| `threshold` | `0.80` | Semantic similarity cutoff |
| `graphSource` | `'semantic'` | Primary edge type to display |
| `showOverlayEdges` | `false` | Show opposite edge type at low opacity |
| `filterNodesBySimilarity` | `false` | Show only nodes connected by semantic edges above threshold |
| `activeTypes` | all types (excluding daily) | Visible note type filters |
| `showDaily` | `false` | Show Daily folder notes |
| `hideIsolated` | `false` | Hide unconnected nodes |
| `labelsOnHoverOnly` | `false` | Only show labels on hover |
| `edgeColorMode` | `'binary'` | Edge coloring: `binary` (opacity) or `gradient` (blue to red) |
| `nodeColorMode` | `'type'` | Node coloring: `type` (by note type) or `recency` (heat ramp) |
| `nodeSizeMode` | `'incoming_links'` | Node sizing: `uniform`, `incoming_links`, `betweenness`, or `recency` |
| `edgePruning` | `false` | Enable per-node edge pruning for dense graphs |
| `edgePruningK` | `8` | Max edges per node when pruning is enabled |
| `scalingRatio` | `10` | Node repulsion multiplier |
| `gravity` | `1` | Attraction to center (capped at 5) |
| `slowDown` | `0.5` | Cooling rate |
| `edgeWeightInfluence` | `2` | Edge attraction multiplier |
| `startTemperature` | `0.8` | Initial simulation energy |
| `stopThreshold` | `0.01` | Energy level below which layout pauses |

**Computed State**

| Key | Description |
|-----|-------------|
| `nodeMap` | `Map<stem, NoteNode>` for O(1) lookup |
| `resolveWikilink(stem)` | Resolve a wikilink target to a known stem (exact + fuzzy matching, via a lookup map internal to `useNoteTabs`) |
| `stats` | Visible node/edge counts and average semantic score |
| `graphStats` | Detailed graph metrics: average degree, max degree, top 5 hub nodes, graph density, connected component count |
| `nodeSizeMap` | Betweenness centrality values (only when `nodeSizeMode` is `'betweenness'`; `null` otherwise) |
| `nodeSizeComputing` | Whether betweenness centrality is currently being computed |

## Graph Visualization Engine

### Physics Simulation

A custom Newtonian force loop drives the layout (see `lib/useForceLayout.ts`). It is **not** ForceAtlas2 — per frame it applies center gravity, pairwise Coulomb repulsion, Hooke attraction on edges, and velocity damping:

```mermaid
stateDiagram-v2
    [*] --> Loading: fetch graph.json
    Loading --> Ready: build Graphology graph
    Ready --> Simulating: start force loop
    Simulating --> Simulating: per-frame RAF loop
    Simulating --> Converged: temperature < stopThreshold
    Converged --> Simulating: drag node (reheat)
    Converged --> [*]: pause layout

    note right of Simulating
        Per frame:
        - gravity + repulsion + edge attraction
        - velocity damping + position update
        - decay temperature
        - update Sigma display
    end note
```

**Cooling:** Temperature decays per frame at `temp *= (1 - 0.002 * slowDown)` and the loop stops when it drops below `stopThreshold`. The simulation starts at `startTemperature` (default 0.8), and a drag reheat restarts it from that same value. At `slowDown=1`, convergence takes ~38 seconds at 60 fps; at `slowDown=5`, ~8 seconds.

### Neighborhood Computation

For local (2-hop) view:

1. Build adjacency list from wiki edges (O(E) setup, done once)
2. BFS from the neighborhood-center stem using wiki edges only
3. Collect all nodes within 2 hops
4. Include semantic edges between neighborhood nodes

> **Why wiki-only BFS?** Semantic edges form a dense graph (19K+ edges at 0.70 threshold). 2-hop semantic BFS reaches ~70% of the vault. Wiki edges reflect true structural relationships and produce useful, bounded neighborhoods.

### Performance

| Metric | Value |
|--------|-------|
| Tested vault size | 1000+ notes |
| Semantic edges at 0.70 threshold | ~19,000 |
| Rendering | WebGL via Sigma.js — ~1000 nodes at 60 fps |
| Physics | Custom Newtonian loop with velocity tracking; exact O(N²) pairwise repulsion up to 1000 visible nodes, approximate O(N) uniform-grid repulsion above that (`BARNES_HUT_THRESHOLD` in `lib/useForceLayout.ts`) |
| Content loading | Cached per-tab after first fetch |

## Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `VAULT_ROOT` | `~/ParsidionVault` (legacy: `~/ClaudeVault`) | Fallback default vault root, used only when `vaults.yaml` has no `default:` key. Vault switching uses `vaults.yaml`, not this variable. |
| `NEXT_PUBLIC_SITE_URL` | *(unset)* | Deployment origin (e.g. `https://visualizer.pardev.net`) baked in at build time. When it is a valid http(s) URL it becomes `metadataBase` and the Open Graph/Twitter social images point at `<origin>/og-image.png`; unset or invalid origins omit the social image tags entirely. See [Branding and Metadata](#branding-and-metadata). |

### Branding and Metadata

The app ships a web manifest (`visualizer/public/manifest.webmanifest`), branded favicons and app icons (generated by `scripts/gen-icons.py`), and `robots` metadata pinned to `noindex, nofollow` — the visualizer is a LAN/private tool and must not be indexed. Metadata is built in `visualizer/lib/siteMetadata.ts` (`buildSiteMetadata(origin)`), which the root layout feeds with `NEXT_PUBLIC_SITE_URL`.

A plain local build (no `NEXT_PUBLIC_SITE_URL`) ships no `metadataBase` and no social image tags — this safe omission is intended, not a bug, and only a deployment whose share previews must work needs the variable. The committed `og-image.png` files are regenerated by `uv run --script scripts/render-share-images.py`, which builds against a throwaway `http://127.0.0.1:<port>` origin solely to capture the screenshot.

There is no service worker and no offline caching. The installable-icon set (192/512/maskable, declared in the manifest) exists for desktop "install to dock" polish only; the app still requires a live server connection.

### Dev Server Port

The dev and production server runs on **port 3999** (configured in `package.json`).

### localStorage Persistence

All graph controls and UI layout are persisted to `localStorage` using the `vv:` prefix. Keys are listed in the [State Management](#state-management) section. Clear `localStorage` in browser DevTools to reset all settings to defaults.

## File Structure

```text
parsidion/
├── visualizer/                       # Next.js App Router root (plain next dev/start, no custom server)
│   ├── app/
│   │   ├── page.tsx                  # Main layout and state wiring
│   │   ├── layout.tsx                # HTML head, global styles
│   │   ├── api/note/route.ts            # Note CRUD API (GET, POST, PUT, DELETE)
│   │   ├── api/note/history/route.ts    # Git log for a note (GET)
│   │   ├── api/note/diff/route.ts       # Git diff between two commits (GET)
│   │   ├── api/files/route.ts           # Vault file tree (GET)
│   │   ├── api/vaults/route.ts          # List available vaults (GET)
│   │   ├── api/vault/events/route.ts    # SSE stream of file/create/modify/delete + graph:rebuilt (GET)
│   │   ├── api/graph/route.ts           # Serve graph.json from vault — streamed + ETag/304 (GET)
│   │   ├── api/graph/delta/route.ts     # Incremental graph diff vs. a prior generated timestamp (ARC-015) (GET)
│   │   ├── api/graph/rebuild/route.ts   # Trigger graph.json rebuild (POST)
│   │   ├── api/search/route.ts          # Semantic vault search via vault_search.py (GET)
│   │   ├── api/stats/route.ts           # Pending-summary count for VaultStats (GET)
│   │   ├── api/health/route.ts          # Composite vault health report via vault-stats (GET, ENH-007)
│   │   ├── api/summarize/route.ts       # Spawn the summarizer subprocess (POST, auth)
│   │   ├── api/summarizer/status/route.ts # Live summarizer run progress (GET)
│   │   └── api/apiRoutes.test.ts        # ARC-014: asserts every HTTP-method export under app/api/ is wrapped by withApi
│   ├── components/
│   │   ├── GraphPanel.tsx            # Graph-mode container: scope indicator + lazy-loaded GraphCanvas + HUDPanel (ARC-008)
│   │   ├── ReadingPanePanel.tsx      # Read-mode container: ReadingPane wrapper + linked-notes memo (ARC-008)
│   │   ├── SidebarPanel.tsx          # Sidebar container: FileExplorer + delete-confirmation flow (ARC-008)
│   │   ├── GraphCanvas.tsx           # Sigma.js WebGL renderer + node right-click menu
│   │   ├── HUDPanel.tsx              # Graph controls overlay compositing the hud/ section components
│   │   ├── hud/                      # HUD section components (stats, appearance, source, filters, edge density, layout, Tip)
│   │   ├── FileExplorer.tsx          # Sidebar with folder tree + right-click context menu
│   │   ├── ReadingPane.tsx           # Markdown renderer + HISTORY toolbar button
│   │   ├── ReadingPane.test.tsx      # Unit tests for ReadingPane
│   │   ├── reading-pane/             # ReadingPane sub-components (header, body, markdown renderer, editor, link cluster, delete-confirm dialog, empty state)
│   │   ├── HistoryView.tsx           # Split-screen git history viewer
│   │   ├── CommitList.tsx            # Scrollable commit list with FROM/TO selection
│   │   ├── DiffViewer.tsx            # Diff renderer (unified / split / words modes)
│   │   ├── Toolbar.tsx               # Top bar: tabs + vault selector + VaultStats + sync dot + new note
│   │   ├── VaultSelector.tsx         # Multi-vault dropdown switcher
│   │   ├── VaultStats.tsx            # PEND / NOTES chips; composite health grade chip (ENH-007); triggers + monitors summarizer runs
│   │   ├── VaultStats.test.tsx       # Unit tests for VaultStats
│   │   ├── TabBar.tsx                # Scrollable tab strip with permanent Graph tab
│   │   ├── UnifiedSearch.tsx         # ⌘K search input + dropdown
│   │   ├── TemperatureBar.tsx        # Simulation energy indicator
│   │   ├── NewNoteDialog.tsx         # Dialog for creating new vault notes
│   │   ├── ConfirmDialog.tsx         # Reusable confirmation prompt
│   │   ├── ConflictDialog.tsx        # Edit conflict resolution (take theirs / keep mine / merge)
│   │   ├── FrontmatterEditor.tsx     # Structured YAML frontmatter editor
│   │   ├── FrontmatterEditorInputs.tsx # Chip input + related-links input shared by FrontmatterEditor
│   │   ├── FrontmatterEditor.test.tsx # Unit tests for FrontmatterEditor
│   │   └── ViewToggle.tsx            # (unused) Legacy Read/Graph mode toggle — replaced by TabBar Graph tab
│   ├── lib/
│   │   ├── __fixtures__/             # Shared test fixtures (graph/ and search/ samples, routeTestHelper.ts)
│   │   ├── graph.ts                  # Data types and fetch helpers (incl. loadGraphDelta / applyGraphDelta for ARC-015)
│   │   ├── graph.contract.test.ts    # ARC-038 GraphData contract tests (committed fixture vs the TS interface)
│   │   ├── graphEdges.ts             # QA-011 shared primary/overlay edge-build helpers for the sigma graph
│   │   ├── types.ts                  # Shared client/server types
│   │   ├── env.ts                    # SEC-P002 allowlist env filter for server-spawned subprocesses (drops CLAUDECODE and unrelated vars)
│   │   ├── env.test.ts               # Unit tests for env
│   │   ├── useVisualizerState.ts     # Central state orchestrator — thin wrapper over three slices (ARC-037)
│   │   ├── useVaultSelection.ts      # State slice: persisted selected-vault storage
│   │   ├── useNoteTabs.ts            # State slice: tabs, content cache, CRUD, view/sidebar/history UI
│   │   ├── useNoteTabs.test.ts       # Unit tests for useNoteTabs
│   │   ├── useGraphControls.ts       # State slice: threshold, source, filters, sim settings, betweenness trigger
│   │   ├── useGraphControls.test.ts  # Unit tests for useGraphControls
│   │   ├── useSigmaInstance.ts       # Sigma WebGL instance lifecycle
│   │   ├── useVaultFiles.ts          # SSE / EventSource hook for real-time vault sync
│   │   ├── useForceLayout.ts         # Custom Newtonian physics loop (gravity + repulsion + edge attraction + damping)
│   │   ├── useForceLayout.test.ts    # Unit tests for the physics loop
│   │   ├── useGraphReducers.ts       # Sigma node/edge reducers and neighborhood computation
│   │   ├── useGraphCanvasInteractions.ts # QA-008 node right-click menu actions, path finder (findWikiPath), toast banner
│   │   ├── useFocusTrap.ts           # Focus-trap hook used by accessible modal dialogs
│   │   ├── useConfirmDelete.ts       # Shared pending-delete confirmation state (SidebarPanel, ReadingPane)
│   │   ├── useKeyboardShortcuts.ts   # ARC-210 autocomplete chip-input keyboard protocol shared by tag inputs
│   │   ├── useNoteContent.ts         # Note-content fetch result shape + cache-aware fetch helpers
│   │   ├── useNoteEditing.ts         # Reading-pane edit mode: ⌘E/⌘S handlers, frontmatter save/cancel
│   │   ├── betweenness.ts            # Brandes algorithm for betweenness-centrality node sizing
│   │   ├── betweenness.test.ts       # Unit tests for betweenness
│   │   ├── findNote.ts               # Shared async note lookup by stem/path (used by note CRUD + history + diff)
│   │   ├── findNote.test.ts          # Unit tests for findNote
│   │   ├── runScript.ts              # Shared subprocess wrapper (timeout, abort-on-client-disconnect, capped stderr)
│   │   ├── runScript.test.ts         # Unit tests for runScript
│   │   ├── vaultFile.ts              # VaultFile type (shared client/server)
│   │   ├── vaultResolver.ts          # Multi-vault path resolution (server-side, with forbidden-prefix guard)
│   │   ├── vaultResolver.test.ts     # Unit tests for vaultResolver
│   │   ├── vaultResolver.cache.test.ts # ARC-209 resolution memoization tests for vaultResolver
│   │   ├── vaultResolver.parity.test.ts # ENH-005/009 vault-resolution parity — end-to-end check of the Python-delegated resolver (shared fixture)
│   │   ├── vaultBroadcast.server.ts  # Global EventEmitter for server-side graph:rebuilt events
│   │   ├── vaultBroadcast.server.test.ts # Unit tests for vaultBroadcast.server
│   │   ├── vaultStatsServer.ts       # Summarizer spawn/status + pending-summary counting (server-side)
│   │   ├── graphDelta.ts             # Graph diff/merge helpers for incremental updates
│   │   ├── graphDelta.test.ts        # Unit tests for graphDelta
│   │   ├── graphDelta.server.test.ts # ARC-015 tests for loadGraphDelta/applyGraphDelta in graph.ts
│   │   ├── linkedNotes.ts            # Wiki-edge "linked notes" computation (undirected, used by ReadingPane)
│   │   ├── linkedNotes.test.ts       # Unit tests for linkedNotes
│   │   ├── searchServer.ts           # Server-side vault_search.py subprocess runner (concurrency-capped)
│   │   ├── searchServer.test.ts      # Unit tests for searchServer
│   │   ├── semanticSearch.ts         # Client-side helper for GET /api/search
│   │   ├── semanticSearch.test.ts    # Unit tests for semanticSearch
│   │   ├── scriptResolver.ts         # Locate parsidion scripts (env override → installed → source repo)
│   │   ├── scriptResolver.test.ts    # Unit tests for scriptResolver
│   │   ├── apiAuth.ts                # Shared auth + same-origin guards for mutating/SSE routes
│   │   ├── apiAuth.test.ts           # Unit tests for apiAuth
│   │   ├── parseDiff.ts              # Client-side unified diff parser (DiffHunk, DiffLine)
│   │   ├── parseDiff.test.ts         # Unit tests for parseDiff
│   │   ├── sigma-colors.ts           # Note type → color mapping, edge coloring, node sizing constants
│   │   ├── sigma-colors.test.ts      # Unit tests for sigma-colors
│   │   ├── frontmatter.ts            # Frontmatter parse/serialize helpers
│   │   ├── frontmatter.test.ts       # Unit tests for frontmatter
│   │   ├── frontmatter.parity.test.ts # ARC-005 TS/Python frontmatter serialization parity (shared fixture)
│   │   └── useLocalStorage.ts        # localStorage persistence hook
│   ├── public/
│   │   └── (static assets only — graph.json lives in the vault, not here)
│   ├── package.json
│   ├── tsconfig.json
│   └── next.config.ts                # Security headers (X-Frame-Options, X-Content-Type-Options, Referrer-Policy)
│
│
└── Makefile                          # Build targets
```

## Related Documentation

- [Architecture](ARCHITECTURE.md) — Full system component map
- [Embeddings](EMBEDDINGS.md) — How embeddings are built and evaluated
- [CLAUDE.md](../CLAUDE.md) — Project conventions and script reference
