// lib/siteMetadata.ts
// Single source of the visualizer's root-layout Metadata (consumed by
// app/layout.tsx). The visualizer is a LAN/private tool, so robots is pinned
// to noindex/nofollow unconditionally. Social images are only emitted when
// `buildSiteMetadata` receives a valid http(s) origin — the deployment origin
// comes from NEXT_PUBLIC_SITE_URL at build time, and og/twitter URLs must be
// absolute, so absent/invalid origins omit the social block entirely rather
// than emitting relative URLs that crawlers would resolve against their own
// origin.

import type { Metadata } from 'next'

const TITLE = 'Parsidion Visualizer'
const DESCRIPTION = 'Runtime-agnostic knowledge graph explorer for your Parsidion vault'

/**
 * Resolve a build-time origin string into a base URL, accepting only
 * http(s) schemes. Returns null for undefined, non-URL strings, and
 * non-http(s) schemes (e.g. `file:///tmp`).
 */
function parseOrigin(origin: string | undefined): URL | null {
  if (!origin) return null
  let url: URL
  try {
    url = new URL(origin)
  } catch {
    return null
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return null
  return url
}

export function buildSiteMetadata(origin: string | undefined): Metadata {
  const base = parseOrigin(origin)

  const metadata: Metadata = {
    title: TITLE,
    description: DESCRIPTION,
    applicationName: 'Parsidion',
    manifest: '/manifest.webmanifest',
    robots: {
      index: false,
      follow: false,
    },
    appleWebApp: {
      capable: true,
      title: 'Parsidion',
      statusBarStyle: 'black-translucent',
    },
    icons: {
      icon: [
        { url: '/favicon.svg', type: 'image/svg+xml' },
        { url: '/favicon-96x96.png', sizes: '96x96', type: 'image/png' },
      ],
      apple: '/apple-touch-icon.png',
    },
  }

  if (base) {
    metadata.metadataBase = base
    const ogImage = `${base.origin}/og-image.png`
    metadata.openGraph = {
      title: TITLE,
      description: DESCRIPTION,
      type: 'website',
      images: [{ url: ogImage, width: 1200, height: 630 }],
    }
    metadata.twitter = {
      card: 'summary_large_image',
      title: TITLE,
      description: DESCRIPTION,
      images: [ogImage],
    }
  }

  return metadata
}
