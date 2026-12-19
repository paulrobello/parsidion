// app/api/vaults/route.ts
// Lists available vaults from vaults.yaml configuration.

import { NextResponse } from 'next/server'
import { listNamedVaults, getDefaultVault } from '@/lib/vaultResolver'
import { withApi } from '@/lib/apiAuth'

export interface VaultInfo {
  name: string
  path: string
  isDefault: boolean
}

export const GET = withApi(async () => {
  const namedVaults = await listNamedVaults()
  const defaultVaultPath = await getDefaultVault()

  // Build vault list with default marker
  const vaults: VaultInfo[] = namedVaults.map(v => ({
    name: v.name,
    path: v.path,
    isDefault: v.path === defaultVaultPath
  }))

  // The default vault must stay reachable in the switcher: when it is not
  // itself a named vault, list it under the resolver's ``default`` alias
  // (the UI sends vault=default and the resolver accepts that reference).
  // When a registered vault named "default" shadows the alias, address the
  // default vault by its path instead -- the resolver's allowlist accepts
  // registered named-vault paths and the default-vault path as references.
  const defaultEntryName = namedVaults.some(v => v.name === 'default')
    ? defaultVaultPath
    : 'default'
  if (!vaults.some(v => v.path === defaultVaultPath)) {
    vaults.unshift({
      name: defaultEntryName,
      path: defaultVaultPath,
      isDefault: true,
    })
  }

  return NextResponse.json({
    vaults,
    defaultVault: vaults.find(v => v.isDefault)?.name || vaults[0]?.name || 'default'
  })
})
