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
var prefix = 'fdrt39p-${runId}'
var registryName = stagingSmoke ? names.registry : 'fdrt39p${runId}'
var endpointSubnetName = stagingSmoke ? 'private-services' : 'registry-private-endpoint'
var tags = {
  purpose: stagingSmoke ? 'foundry-rag-synthetic-t40' : 'foundry-rag-t39-private-publish-proof'
  smokeRun: runId
  expiresUtc: expiresUtc
}

resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = {
  name: stagingSmoke ? names.network : prefix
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
  name: '${stagingSmoke ? names.pePrefix : prefix}-registry'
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
  name: stagingSmoke ? names.dnsLink : prefix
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
  name: stagingSmoke ? (permission.suffix == 'writer' ? names.writerIdentity : names.readerIdentity) : '${prefix}-${permission.suffix}'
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
