targetScope = 'resourceGroup'

@description('Leave false until the exact Azure footprint is approved and independent teardown is armed.')
param deployApproved bool = false

@minLength(8)
@maxLength(14)
@description('Lowercase alphanumeric run suffix for an isolated UK South publishing proof.')
param runId string

@description('Hard teardown deadline for the isolated publishing proof, in UTC.')
param expiresUtc string

var locationName = 'uksouth'
var prefix = 'fdrt39p-${runId}'
var registryName = 'fdrt39p${runId}'
var tags = {
  purpose: 'foundry-rag-t39-private-publish-proof'
  smokeRun: runId
  expiresUtc: expiresUtc
}

resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = {
  name: prefix
}

resource registry 'Microsoft.ContainerRegistry/registries@2025-11-01' = if (deployApproved) {
  name: registryName
  location: locationName
  sku: { name: 'Premium' }
  tags: tags
  properties: {
    adminUserEnabled: false
    anonymousPullEnabled: false
    dataEndpointEnabled: true
    networkRuleBypassOptions: 'None'
    networkRuleSet: { defaultAction: 'Deny' }
    publicNetworkAccess: 'Disabled'
    roleAssignmentMode: 'AbacRepositoryPermissions'
    policies: {
      exportPolicy: { status: 'disabled' }
    }
  }
}

resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = if (deployApproved) {
  name: '${prefix}-registry'
  location: locationName
  tags: tags
  properties: {
    subnet: { id: '${network.id}/subnets/registry-private-endpoint' }
    privateLinkServiceConnections: [{
      name: 'registry'
      properties: {
        privateLinkServiceId: registry.id
        groupIds: ['registry']
      }
    }]
  }
}

resource zone 'Microsoft.Network/privateDnsZones@2020-06-01' = if (deployApproved) {
  name: 'privatelink.azurecr.io'
  location: 'global'
  tags: tags
}

resource link 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = if (deployApproved) {
  parent: zone
  name: prefix
  location: 'global'
  tags: tags
  properties: {
    virtualNetwork: { id: network.id }
    registrationEnabled: false
  }
}

resource zoneGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = if (deployApproved) {
  parent: endpoint
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [{
      name: 'registry'
      properties: { privateDnsZoneId: zone.id }
    }]
  }
}

output registryId string = deployApproved ? registry.id : ''
output resourceIds array = deployApproved ? [registry.id, endpoint.id, zone.id, link.id, zoneGroup.id] : []
