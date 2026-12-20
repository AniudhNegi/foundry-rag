targetScope = 'resourceGroup'

param deployApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string

var prefix = 'fdrt40-${runId}'
var suffix = environment().suffixes.storage
var tags = { purpose: 'foundry-rag-synthetic-t40', smokeRun: runId, expiresUtc: expiresUtc }

resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: prefix }
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-worker' }
resource publisher 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-writer' }

// Isolate Durable coordination and deployment state from source document storage.
resource hostStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = if (deployApproved) {
  name: 'fdrt40fn${runId}'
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
  name: '${prefix}-func-${service}'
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
  name: prefix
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
