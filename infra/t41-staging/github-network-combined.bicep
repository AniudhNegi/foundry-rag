targetScope = 'resourceGroup'

@description('Off until exact disposable vault scope, private link, cost and teardown are approved.')
param deployApproved bool = false
param vaultLinkApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string

var enabled = deployApproved && vaultLinkApproved && startsWith(runId, 'c41')
var prefix = 'fdrt40-${runId}'
var tags = { purpose: 'foundry-rag-synthetic-t41', smokeRun: runId, expiresUtc: expiresUtc }
var secretReader = '4633458b-17de-408a-b874-0445c86b69e6'
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: prefix }
resource api 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-api' }
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-worker' }

// The combined proof owns this whole credential-only vault. No persistent
// project vault, existing secret, ACL or firewall is accessed or modified.
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = if (enabled) {
  name: 'fdrt41kv${runId}'
  location: 'uksouth'
  tags: tags
  properties: {
    tenantId: tenant().tenantId
    sku: { family: 'A', name: 'standard' }
    accessPolicies: []
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
    enablePurgeProtection: false
    enabledForTemplateDeployment: false
    publicNetworkAccess: 'Disabled'
    networkAcls: { bypass: 'None', defaultAction: 'Deny', ipRules: [], virtualNetworkRules: [] }
  }
}
resource readerGrants 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for entry in [
  { id: api.id, isApi: true }
  { id: worker.id, isApi: false }
]: if (enabled) {
  scope: vault
  name: guid(vault.id, entry.id, secretReader)
  properties: {
    principalId: entry.isApi ? api.properties.principalId : worker.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', secretReader)
  }
}]
resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = if (enabled) {
  name: '${prefix}-github-vault'
  location: 'uksouth'
  tags: tags
  properties: {
    subnet: { id: '${network.id}/subnets/private-services' }
    privateLinkServiceConnections: [{ name: 'vault', properties: { privateLinkServiceId: vault.id, groupIds: ['vault'] } }]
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
