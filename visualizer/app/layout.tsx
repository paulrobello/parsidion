import type { Viewport } from 'next'
import './globals.css'
import { buildSiteMetadata } from '@/lib/siteMetadata'

export const metadata = buildSiteMetadata(process.env.NEXT_PUBLIC_SITE_URL)

export const viewport: Viewport = {
  themeColor: '#0d1020',
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="dark" suppressHydrationWarning>
      <body>{children}</body>
    </html>
  )
}
