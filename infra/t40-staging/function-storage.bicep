targetScope = 'resourceGroup'

param deployApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string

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
var suffix = environment().suffixes.storage
var tags = { purpose: 'foundry-rag-synthetic-t40', smokeRun: runId, expiresUtc: expiresUtc }

resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: names.network }
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: names.workerIdentity }
resource publisher 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: names.writerIdentity }

// Isolate Durable coordination and deployment state from source document storage.
resource hostStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = if (deployApproved) {
  name: names.functionStorage
  location: 'uksouth'
  tags: tags
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    supportsHttpsTrafficOnly: true
    minimumTlsVersion: 'TLS1_2'
    allowSharedKeyAccess: false
    allowBlobPublicAccess: false
    publicNetworkAccess: 'Disabled'
  }
}
resource blobs 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = if (deployApproved) {
  parent: hostStorage
  name: 'default'
}
resource package 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = if (deployApproved) {
  parent: blobs
  name: 'function-packages'
  properties: { publicAccess: 'None' }
}

resource incoming 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = if (deployApproved) {
  parent: blobs
  name: 'function-incoming'
  properties: { publicAccess: 'None' }
}
var incomingRole = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
resource incomingWrite 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployApproved) {
  scope: incoming
  name: guid(incoming.id, publisher.id, incomingRole)
  properties: {
    principalId: publisher.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', incomingRole)
  }
}

var accessRoles = [
  'b7e6dc6d-f1e8-4753-8033-0f276bb0955b' // Storage Blob Data Owner
  '974c5e8b-45b9-4653-ba55-5f855dd0fb88' // Storage Queue Data Contributor
  '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3' // Storage Table Data Contributor
]
resource hostAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for role in accessRoles: if (deployApproved) {
  scope: hostStorage
  name: guid(hostStorage.id, worker.id, role)
  properties: {
    principalId: worker.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', role)
  }
}]

var services = ['blob', 'queue', 'table']
resource endpoints 'Microsoft.Network/privateEndpoints@2024-05-01' = [for service in services: if (deployApproved) {
  name: '${names.pePrefix}-func-${service}'
  location: 'uksouth'
  tags: tags
  properties: {
    subnet: { id: '${network.id}/subnets/private-services' }
    privateLinkServiceConnections: [{
      name: service
      properties: { privateLinkServiceId: hostStorage.id, groupIds: [service] }
    }]
  }
}]
var coordinationServices = ['queue', 'table']
resource zones 'Microsoft.Network/privateDnsZones@2020-06-01' = [for service in coordinationServices: if (deployApproved) {
  name: 'privatelink.${service}.${suffix}'
  location: 'global'
  tags: tags
}]
resource links 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = [for (service, index) in coordinationServices: if (deployApproved) {
  parent: zones[index]
  name: names.dnsLink
  location: 'global'
  tags: tags
  properties: { virtualNetwork: { id: network.id }, registrationEnabled: false }
}]
resource endpointDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = [for (service, index) in services: if (deployApproved) {
  parent: endpoints[index]
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [{
      name: service
      properties: { privateDnsZoneId: resourceId('Microsoft.Network/privateDnsZones', 'privatelink.${service}.${suffix}') }
    }]
  }
  // Blob's zone belongs to the foundation. Wait for the two new zones
  // without a per-item dependency index that can be negative for Blob.
  dependsOn: [zones]
}]

output packageContainerUrl string = deployApproved ? uri(hostStorage!.properties.primaryEndpoints.blob, package.name) : ''
