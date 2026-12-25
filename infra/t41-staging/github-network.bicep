targetScope = 'resourceGroup'

@description('Off until the owner approves the exact temporary private link to the existing project vault.')
param deployApproved bool = false
param vaultLinkApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string

var enabled = deployApproved && vaultLinkApproved
// Exact D12-only name policy; inline to preserve legacy ARM resource arrays.
// Verified against foundry_rag.staging_names by offline parity tests.
var names = runId == 'c41f23d12' ? {
  prefix: 'foundry-rag-stg-d12'
  network: 'foundry-rag-stg-d12-vnet'
  registry: 'fdragstgd12acr64010'
  inputs: 'fdragstgd12docs64010'
  functionStorage: 'fdragstgd12func64010'
  search: 'foundry-rag-stg-d12-search-64010'
  cosmos: 'foundry-rag-stg-d12-cosmos-64010'
  bus: 'foundry-rag-stg-d12-bus-64010'
  relay: 'foundry-rag-stg-d12-relay-64010'
  speech: 'foundry-rag-stg-d12-speech-64010'
  ocr: 'foundry-rag-stg-d12-ocr-64010'
  functionApp: 'foundry-rag-stg-d12-worker-fn-64010'
  functionPlan: 'foundry-rag-stg-d12-fn-plan'
  apps: 'foundry-rag-stg-d12-apps'
  topic: 'foundry-rag-stg-d12-blob-events'
  vault: 'frg-stg-d12-kv-64010'
  apiIdentity: 'foundry-rag-stg-d12-api-id'
  workerIdentity: 'foundry-rag-stg-d12-worker-id'
  readerIdentity: 'foundry-rag-stg-d12-acr-reader-id'
  writerIdentity: 'foundry-rag-stg-d12-acr-writer-id'
  publishIdentity: 'foundry-rag-stg-d12-publish-gh-id'
  teardownIdentity: 'foundry-rag-stg-d12-teardown-gh-id'
  dnsLink: 'foundry-rag-stg-d12-vnet-link'
  pePrefix: 'foundry-rag-stg-d12-pe'
} : {
  prefix: 'fdrt40-${runId}'
  network: 'fdrt40-${runId}'
  registry: 'fdrt40${runId}'
  inputs: 'fdrt40${runId}'
  functionStorage: 'fdrt40fn${runId}'
  search: 'fdrt40-${runId}'
  cosmos: 'fdrt40-${runId}'
  bus: 'fdrt40-${runId}'
  relay: 'fdrt40-${runId}-relay'
  speech: 'fdrt40-${runId}-speech'
  ocr: 'fdrt40-${runId}-ocr'
  functionApp: 'fdrt40-${runId}-fn'
  functionPlan: 'fdrt40-${runId}-fn'
  apps: 'fdrt40-${runId}'
  topic: 'fdrt40-${runId}-blob'
  vault: 'fdrt41kv${runId}'
  apiIdentity: 'fdrt40-${runId}-api'
  workerIdentity: 'fdrt40-${runId}-worker'
  readerIdentity: 'fdrt40-${runId}-reader'
  writerIdentity: 'fdrt40-${runId}-writer'
  publishIdentity: 'fdrt40-${runId}-publish-gh'
  teardownIdentity: 'fdrt40-${runId}-teardown-gh'
  dnsLink: 'fdrt40-${runId}'
  pePrefix: 'fdrt40-${runId}'
}
var tags = { purpose: 'foundry-rag-synthetic-t41', smokeRun: runId, expiresUtc: expiresUtc }
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: names.network }
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: 'fdr-github-9c5ce900'
  scope: resourceGroup('rag_foundry_test')
}
// No vault configuration, firewall, secret, or role assignment is changed.
// An actual connection approval and exact secret-scoped temporary grants
// are external actions, separately reviewed and tracked for cleanup.
resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = if (enabled) {
  name: '${names.pePrefix}-github-vault'
  location: 'uksouth'
  tags: tags
  properties: {
    subnet: { id: '${network.id}/subnets/private-services' }
    privateLinkServiceConnections: [{
      name: 'vault'
      properties: { privateLinkServiceId: vault.id, groupIds: ['vault'] }
    }]
  }
}
resource dns 'Microsoft.Network/privateDnsZones@2020-06-01' = if (enabled) {
  name: 'privatelink.vaultcore.azure.net'
  location: 'global'
  tags: tags
}
resource link 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = if (enabled) {
  parent: dns
  name: names.dnsLink
  location: 'global'
  tags: tags
  properties: { virtualNetwork: { id: network.id }, registrationEnabled: false }
}
resource zoneGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = if (enabled) {
  parent: endpoint
  name: 'default'
  properties: { privateDnsZoneConfigs: [{ name: 'vault', properties: { privateDnsZoneId: dns.id } }] }
}
