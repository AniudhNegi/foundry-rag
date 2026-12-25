targetScope = 'resourceGroup'

param runId string
param expiresUtc string
param includeGatewaySubnet bool = false
param stagingSmoke bool = false
@description('T41 only: explicit approval for Event Grid managed-identity access to disposable synthetic storage.')
param stagingDeadLetterExceptionApproved bool = false
var allowDeadLetter = stagingSmoke && stagingDeadLetterExceptionApproved
var region = 'uksouth'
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
var prefix = 'fdrt22-${runId}'
var tags = { purpose: stagingSmoke ? 'foundry-rag-synthetic-t40' : 'foundry-rag-synthetic-t22', smokeRun: runId, expiresUtc: expiresUtc }
var appSubnet = 'apps'
var endpointSubnet = 'private-services'
var roleIds = {
  searchService: '7ca78c08-252a-4471-8644-bb5ff32d4ba0'
  searchWriter: '8ebe5a00-799e-43f5-93ac-243d3dce84a7'
  searchReader: '1407120a-92aa-4202-b7e9-c0e197c71c8f'
  blobWriter: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  blobReader: '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1'
}

resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: stagingSmoke ? names.workerIdentity : '${prefix}-worker'
  location: region
  tags: tags
}
resource reader 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: stagingSmoke ? names.apiIdentity : '${prefix}-api'
  location: region
  tags: tags
}
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: stagingSmoke ? names.network : prefix
  location: region
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: ['10.53.0.0/24'] }
    subnets: concat([
      {
        name: appSubnet
        properties: {
          addressPrefix: '10.53.0.0/26'
          delegations: [
            {
              name: 'container-apps'
              properties: { serviceName: 'Microsoft.App/environments' }
            }
          ]
        }
      }
      {
        name: endpointSubnet
        properties: {
          addressPrefix: '10.53.0.64/26'
          privateEndpointNetworkPolicies: 'Disabled'
          serviceEndpoints: [{ service: 'Microsoft.ServiceBus', locations: [region] }]
        }
      }
    ], stagingSmoke ? [
      {
        name: 'functions'
        properties: {
          addressPrefix: '10.53.0.160/27'
          delegations: [{
            name: 'functions'
            properties: { serviceName: 'Microsoft.App/environments' }
          }]
        }
      }
    ] : [], includeGatewaySubnet && !stagingSmoke ? [
      {
        name: 'GatewaySubnet'
        properties: { addressPrefix: '10.53.0.128/27' }
      }
    ] : [])
  }
}
resource search 'Microsoft.Search/searchServices@2023-11-01' = {
  name: stagingSmoke ? names.search : prefix
  location: region
  tags: tags
  sku: { name: 'basic' }
  properties: {
    replicaCount: 1
    partitionCount: 1
    hostingMode: 'default'
    publicNetworkAccess: 'disabled'
    disableLocalAuth: true
  }
}
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: stagingSmoke ? names.inputs : 'fdrt22${runId}'
  location: region
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    accessTier: 'Hot'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    supportsHttpsTrafficOnly: true
    publicNetworkAccess: allowDeadLetter ? 'Enabled' : 'Disabled'
    networkAcls: { defaultAction: 'Deny', bypass: allowDeadLetter ? 'AzureServices' : 'None', ipRules: [], virtualNetworkRules: [] }
  }
}
resource blobs 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  name: 'default'
  parent: storage
  properties: { isVersioningEnabled: true }
}
resource inputs 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobs
  name: 'inputs'
  properties: { publicAccess: 'None' }
}
resource derived 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobs
  name: 'derived'
  properties: { publicAccess: 'None' }
}
resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-05-15' = {
  name: stagingSmoke ? names.cosmos : prefix
  location: region
  tags: tags
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    consistencyPolicy: { defaultConsistencyLevel: 'Strong' }
    locations: [{ locationName: region, failoverPriority: 0, isZoneRedundant: false }]
    publicNetworkAccess: 'Disabled'
    disableLocalAuth: true
  }
}
resource database 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-05-15' = {
  name: 'foundry-operations'
  parent: cosmos
  properties: {
    resource: { id: 'foundry-operations' }
    options: { throughput: 400 }
  }
}
resource collections 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-05-15' = [for collection in ['sources', 'jobs', 'publication']: {
  name: collection
  parent: database
  properties: {
    resource: { id: collection, partitionKey: { paths: ['/sourceKey'], kind: 'Hash' } }
  }
}]
var links = [
  { name: 'search', target: search.id, group: 'searchService', zone: 'privatelink.search.windows.net' }
  { name: 'blob', target: storage.id, group: 'blob', zone: 'privatelink.blob.${environment().suffixes.storage}' }
  { name: 'cosmos', target: cosmos.id, group: 'Sql', zone: 'privatelink.documents.azure.com' }
]
resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = [for link in links: {
  name: '${stagingSmoke ? names.pePrefix : prefix}-${link.name}'
  location: region
  tags: tags
  properties: {
    subnet: { id: '${network.id}/subnets/${endpointSubnet}' }
    privateLinkServiceConnections: [
      {
        name: link.name
        properties: { privateLinkServiceId: link.target, groupIds: [link.group] }
      }
    ]
  }
}]
resource dns 'Microsoft.Network/privateDnsZones@2020-06-01' = [for link in links: {
  name: link.zone
  location: 'global'
  tags: tags
}]
resource dnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = [for (link, i) in links: {
  parent: dns[i]
  name: stagingSmoke ? names.dnsLink : prefix
  location: 'global'
  tags: tags
  properties: { virtualNetwork: { id: network.id }, registrationEnabled: false }
}]
resource dnsGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = [for (link, i) in links: {
  parent: endpoint[i]
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [{ name: link.name, properties: { privateDnsZoneId: dns[i].id } }]
  }
}]
resource searchGrant 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for entry in [
  { identity: worker.id, isReader: false, role: roleIds.searchService }
  { identity: worker.id, isReader: false, role: roleIds.searchWriter }
  { identity: reader.id, isReader: true, role: roleIds.searchReader }
]: {
  scope: search
  name: guid(search.id, entry.identity, entry.role)
  properties: {
    principalId: entry.isReader ? reader.properties.principalId : worker.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', entry.role)
  }
}]
resource inputGrant 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for entry in [
  { identity: worker.id, isApi: false, role: roleIds.blobReader }
  { identity: reader.id, isApi: true, role: roleIds.blobWriter }
]: {
  scope: inputs
  name: guid(inputs.id, entry.identity, entry.role)
  properties: {
    principalId: entry.isApi ? reader.properties.principalId : worker.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', entry.role)
  }
}]
resource previewGrant 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for entry in [
  { identity: worker.id, isReader: false, role: roleIds.blobWriter }
  { identity: reader.id, isReader: true, role: roleIds.blobReader }
]: {
  scope: derived
  name: guid(derived.id, entry.identity, entry.role)
  properties: {
    principalId: entry.isReader ? reader.properties.principalId : worker.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', entry.role)
  }
}]
var catalogGrants = [
  { container: 'sources', api: true }
  { container: 'publication', api: true }
  { container: 'sources', api: false }
  { container: 'jobs', api: false }
  { container: 'publication', api: false }
]
resource catalogGrant 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-05-15' = [for entry in catalogGrants: {
  parent: cosmos
  name: guid(cosmos.id, entry.container, entry.api ? reader.id : worker.id)
  properties: {
    principalId: entry.api ? reader.properties.principalId : worker.properties.principalId
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/${entry.api ? '00000000-0000-0000-0000-000000000001' : '00000000-0000-0000-0000-000000000002'}'
    scope: '${cosmos.id}/dbs/foundry-operations/colls/${entry.container}'
  }
  dependsOn: [collections]
}]

output inputStorageName string = storage.name
output networkName string = network.name
output appSubnetId string = '${network.id}/subnets/${appSubnet}'
output workerPrincipalId string = worker.properties.principalId
output workerClientId string = worker.properties.clientId
output workerIdentityId string = worker.id
output apiClientId string = reader.properties.clientId
output apiIdentityId string = reader.id
output searchName string = search.name
output cosmosEndpoint string = 'https://${cosmos.name}.documents.azure.com'
output apiPrincipalId string = reader.properties.principalId

output functionsSubnetId string = stagingSmoke ? '${network.id}/subnets/functions' : ''
