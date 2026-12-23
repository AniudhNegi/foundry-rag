targetScope = 'resourceGroup'

@description('Default off; an approved exact cost and independently armed cleanup are required.')
param deployApproved bool = false
@description('Video Indexer requires its own disposable storage, with a separately approved trusted-service exception.')
param videoStorageExceptionApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string

var prefix = 'fdrt40-${runId}'
var region = 'uksouth'
var enabled = deployApproved && videoStorageExceptionApproved && !startsWith(runId, 'c41f')
var tags = { purpose: 'foundry-rag-synthetic-t41', smokeRun: runId, expiresUtc: expiresUtc }
var speechRole = 'f2dc8367-1007-4938-bd23-fe263f013447'
var ocrRole = 'a97b65f3-24c7-4388-baec-2e87135dc908'
var blobRole = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-worker' }
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: prefix }
resource videoStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = if (enabled) {
  name: 'fdrt41vi${runId}'
  location: region
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    publicNetworkAccess: 'Enabled'
    networkAcls: { defaultAction: 'Deny', bypass: 'AzureServices', ipRules: [], virtualNetworkRules: [] }
  }
}
resource vi 'Microsoft.VideoIndexer/accounts@2025-04-01' = if (enabled) {
  name: '${prefix}-vi'
  location: region
  tags: tags
  identity: { type: 'SystemAssigned' }
  properties: {
    publicNetworkAccess: 'Disabled'
    storageServices: { resourceId: videoStorage.id }
  }
}
resource viStorageGrant 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (enabled) {
  scope: videoStorage
  name: guid(videoStorage.id, vi.id, blobRole)
  properties: {
    principalId: vi!.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobRole)
  }
}
// A narrowly scoped management-token action, not a general Contributor role.
resource viTokenRole 'Microsoft.Authorization/roleDefinitions@2022-04-01' = if (enabled) {
  name: guid(resourceGroup().id, 't41-video-token')
  properties: {
    roleName: '${prefix}-video-token'
    description: 'Generate account-scoped Video Indexer tokens only for synthetic staging.'
    type: 'CustomRole'
    permissions: [{
      actions: ['Microsoft.VideoIndexer/accounts/read', 'Microsoft.VideoIndexer/accounts/generateAccessToken/action']
      notActions: []
      dataActions: []
      notDataActions: []
    }]
    assignableScopes: [resourceGroup().id]
  }
}
resource viWorkerGrant 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (enabled) {
  scope: vi
  name: guid(vi.id, worker.id, 't41-video-token')
  properties: {
    principalId: worker.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: viTokenRole.id
  }
}
var cognitiveSettings = [
  { name: 'speech', kind: 'SpeechServices', role: speechRole }
  { name: 'ocr', kind: 'FormRecognizer', role: ocrRole }
]
resource cognitive 'Microsoft.CognitiveServices/accounts@2023-05-01' = [for entry in cognitiveSettings: if (enabled) {
  name: '${prefix}-${entry.name}'
  location: region
  tags: tags
  kind: entry.kind
  sku: { name: 'S0' }
  properties: {
    customSubDomainName: '${prefix}-${entry.name}'
    disableLocalAuth: true
    publicNetworkAccess: 'Disabled'
    networkAcls: { defaultAction: 'Deny', ipRules: [], virtualNetworkRules: [] }
  }
}]
resource cognitiveGrant 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (entry, i) in cognitiveSettings: if (enabled) {
  scope: cognitive[i]
  name: guid(cognitive[i].id, worker.id, entry.role)
  properties: {
    principalId: worker.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', entry.role)
  }
}]
var zones = [
  'privatelink.cognitiveservices.azure.com'
  'privatelink.api.videoindexer.ai'
]
resource dns 'Microsoft.Network/privateDnsZones@2020-06-01' = [for zone in zones: if (enabled) {
  name: zone
  location: 'global'
  tags: tags
}]
resource links 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = [for (zone, i) in zones: if (enabled) {
  parent: dns[i]
  name: prefix
  location: 'global'
  tags: tags
  properties: { virtualNetwork: { id: network.id }, registrationEnabled: false }
}]
var privateTargets = [
  { label: 'speech', target: resourceId('Microsoft.CognitiveServices/accounts', '${prefix}-speech'), group: 'account', zone: 0 }
  { label: 'ocr', target: resourceId('Microsoft.CognitiveServices/accounts', '${prefix}-ocr'), group: 'account', zone: 0 }
  { label: 'vi', target: resourceId('Microsoft.VideoIndexer/accounts', '${prefix}-vi'), group: 'account', zone: 1 }
]
resource endpoints 'Microsoft.Network/privateEndpoints@2024-05-01' = [for entry in privateTargets: if (enabled) {
  name: '${prefix}-${entry.label}'
  location: region
  tags: tags
  properties: {
    subnet: { id: '${network.id}/subnets/private-services' }
    privateLinkServiceConnections: [{ name: entry.label, properties: { privateLinkServiceId: entry.target, groupIds: [entry.group] } }]
  }
  dependsOn: [cognitive, vi]
}]
resource endpointDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = [for (entry, i) in privateTargets: if (enabled) {
  parent: endpoints[i]
  name: 'default'
  properties: { privateDnsZoneConfigs: [{ name: entry.label, properties: { privateDnsZoneId: dns[entry.zone].id } }] }
}]
