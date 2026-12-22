targetScope = 'resourceGroup'

@description('Off until the owner approves the exact temporary private link to the existing project vault.')
param deployApproved bool = false
param vaultLinkApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string

var enabled = deployApproved && vaultLinkApproved
var prefix = 'fdrt40-${runId}'
var tags = { purpose: 'foundry-rag-synthetic-t41', smokeRun: runId, expiresUtc: expiresUtc }
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: prefix }
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: 'fdr-github-9c5ce900'
  scope: resourceGroup('rag_foundry_test')
}
// No vault configuration, firewall, secret, or role assignment is changed.
// An actual connection approval and exact secret-scoped temporary grants
// are external actions, separately reviewed and tracked for cleanup.
resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = if (enabled) {
  name: '${prefix}-github-vault'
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
  name: prefix
  location: 'global'
  tags: tags
  properties: { virtualNetwork: { id: network.id }, registrationEnabled: false }
}
resource zoneGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = if (enabled) {
  parent: endpoint
  name: 'default'
  properties: { privateDnsZoneConfigs: [{ name: 'vault', properties: { privateDnsZoneId: dns.id } }] }
}
