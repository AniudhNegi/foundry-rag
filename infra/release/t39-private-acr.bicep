targetScope = 'resourceGroup'

@description('Leave false until the exact Azure footprint is approved and independent teardown is armed.')
param deployApproved bool = false

@minLength(8)
@maxLength(14)
@description('Lowercase alphanumeric run suffix for an isolated UK South publishing proof.')
param runId string

@description('Hard teardown deadline for the isolated publishing proof, in UTC.')
param expiresUtc string
param stagingSmoke bool = false

var locationName = 'uksouth'
var resourcePrefix = stagingSmoke ? 'fdrt40' : 'fdrt39p'
var prefix = '${resourcePrefix}-${runId}'
var registryName = '${resourcePrefix}${runId}'
var endpointSubnetName = stagingSmoke ? 'private-services' : 'registry-private-endpoint'
var tags = {
  purpose: stagingSmoke ? 'foundry-rag-synthetic-t40' : 'foundry-rag-t39-private-publish-proof'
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
    subnet: { id: '${network.id}/subnets/${endpointSubnetName}' }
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

var allowedRepositoriesCondition = '''
(
  @Request[Microsoft.ContainerRegistry/registries/repositories:name] StringEqualsIgnoreCase 'foundry-api'
  OR @Request[Microsoft.ContainerRegistry/registries/repositories:name] StringEqualsIgnoreCase 'foundry-worker'
  OR @Request[Microsoft.ContainerRegistry/registries/repositories:name] StringEqualsIgnoreCase 'foundry-reranker'
)
'''

var repositoryRoles = [
  {
    suffix: 'writer'
    definition: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '2a1e307c-b015-4ebd-883e-5b7698a07328')
  }
  {
    suffix: 'reader'
    definition: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'b93aa761-3e63-49ed-ac28-beffa264f7ac')
  }
]

resource registryIdentities 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = [for permission in repositoryRoles: if (deployApproved) {
  name: '${prefix}-${permission.suffix}'
  location: locationName
  tags: tags
}]

resource repositoryGrants 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (permission, i) in repositoryRoles: if (deployApproved) {
  name: guid(registry.id, registryIdentities[i].id, permission.definition)
  scope: registry
  properties: {
    principalId: registryIdentities[i]!.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: permission.definition
    conditionVersion: '2.0'
    condition: allowedRepositoriesCondition
  }
}]

output registryId string = deployApproved ? registry.id : ''
// Return the deploy-time identities after this nested deployment completes.
output publisherIdentity object = deployApproved ? {
  id: registryIdentities[0].id
  clientId: registryIdentities[0]!.properties.clientId
  principalId: registryIdentities[0]!.properties.principalId
} : {}
output readbackIdentity object = deployApproved ? {
  id: registryIdentities[1].id
  clientId: registryIdentities[1]!.properties.clientId
  principalId: registryIdentities[1]!.properties.principalId
} : {}
output publisherIdentityId string = deployApproved ? registryIdentities[0].id : ''
output readerIdentityId string = deployApproved ? registryIdentities[1].id : ''
output resourceIds array = deployApproved ? [
  registry.id
  endpoint.id
  zone.id
  link.id
  zoneGroup.id
  registryIdentities[0].id
  registryIdentities[1].id
  repositoryGrants[0].id
  repositoryGrants[1].id
] : []
