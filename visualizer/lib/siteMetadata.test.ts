// lib/siteMetadata.test.ts
// Contract tests for buildSiteMetadata — the single source of the visualizer's
// root-layout Metadata. The visualizer is a LAN/private tool, so every case
// must keep robots noindex/nofollow; social images are emitted only when the
// origin is a valid http(s) URL (NEXT_PUBLIC_SITE_URL at build time), because
// og/twitter URLs must be absolute and there is no runtime origin fallback.

import { describe, it, expect } from 'bun:test'
import type { Metadata } from 'next'
import { buildSiteMetadata } from './siteMetadata'

const MANIFEST = '/manifest.webmanifest'

// Metadata's openGraph/twitter are unions (website/article/... × card
// variants), so the tests narrow with assertions instead of discriminants.
type OgImages = Array<{ url: string; width: number; height: number }>
type TwitterWithCard = Extract<Metadata['twitter'], { card: string }>
type AppleWebAppConfig = Extract<Metadata['appleWebApp'], { capable?: boolean }>
type RobotsConfig = Extract<Metadata['robots'], { index?: boolean }>

function ogImagesOf(metadata: Metadata): OgImages | undefined {
  return metadata.openGraph?.images as OgImages | undefined
}

function twitterOf(metadata: Metadata): TwitterWithCard | undefined {
  return metadata.twitter as TwitterWithCard | undefined
}

function robotsOf(metadata: Metadata): RobotsConfig | undefined {
  return metadata.robots as RobotsConfig | undefined
}

describe('buildSiteMetadata — robots (private-site variant)', () => {
  for (const origin of [undefined, 'not-a-url', 'file:///tmp', 'https://example.test']) {
    it(`robots.index and robots.follow are false for origin: ${String(origin)}`, () => {
      const metadata = buildSiteMetadata(origin)
      expect(robotsOf(metadata)?.index).toBe(false)
      expect(robotsOf(metadata)?.follow).toBe(false)
    })
  }
})

describe('buildSiteMetadata — app identity and wiring', () => {
  const metadata = buildSiteMetadata('https://example.test')

  it('keeps the existing title and description', () => {
    expect(metadata.title).toBe('Parsidion Visualizer')
    expect(metadata.description).toBe(
      'Runtime-agnostic knowledge graph explorer for your Parsidion vault'
    )
  })

  it('points at the web manifest', () => {
    expect(metadata.manifest).toBe(MANIFEST)
  })

  it('declares Apple web-app tags', () => {
    const appleWebApp = metadata.appleWebApp as AppleWebAppConfig | undefined
    expect(appleWebApp?.capable).toBe(true)
    expect(appleWebApp?.title).toBe('Parsidion')
  })
})

describe('buildSiteMetadata — invalid or absent origin: no metadataBase, no social images', () => {
  for (const origin of [undefined, 'not-a-url', 'file:///tmp']) {
    it(`origin ${JSON.stringify(origin)} emits no metadataBase and no social image URL`, () => {
      const metadata = buildSiteMetadata(origin)
      expect(metadata.metadataBase).toBeFalsy()
      expect(metadata.openGraph).toBeUndefined()
      expect(metadata.twitter).toBeUndefined()
    })
  }
})

describe('buildSiteMetadata — valid https origin: absolute social images', () => {
  const metadata = buildSiteMetadata('https://example.test')

  it('sets metadataBase to the origin', () => {
    expect(metadata.metadataBase?.toString()).toBe('https://example.test/')
  })

  it('emits the absolute og-image URL with Open Graph dimensions', () => {
    const images = ogImagesOf(metadata)
    expect(images).toBeDefined()
    expect(images).toHaveLength(1)
    expect(images?.[0]?.url).toBe('https://example.test/og-image.png')
    expect(images?.[0]?.width).toBe(1200)
    expect(images?.[0]?.height).toBe(630)
  })

  it('emits the Twitter card as summary_large_image with the absolute image URL', () => {
    const twitter = twitterOf(metadata)
    expect(twitter?.card).toBe('summary_large_image')
    expect(twitter?.images).toEqual(['https://example.test/og-image.png'])
  })
})
