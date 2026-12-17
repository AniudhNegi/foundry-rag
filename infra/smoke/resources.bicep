targetScope = 'resourceGroup'

param runId string
param expiresUtc string
param workerIdentityName string
param insightsName string
param foundryEndpoint string
param embeddingDeployment string
param answerDeployment string
@secure()
param runner string

var region = 'uksouth'
var prefix = 'fdrsmk-${runId}'
var tags = { purpose: 'foundry-rag-synthetic-t12', smokeRun: runId, expiresUtc: expiresUtc }
var appSubnet = 'apps'
var endpointSubnet = 'private-services'
var roleIds = {
  searchService: '7ca78c08-252a-4471-8644-bb5ff32d4ba0'
  searchWriter: '8ebe5a00-799e-43f5-93ac-243d3dce84a7'
  searchReader: '1407120a-92aa-4202-b7e9-c0e197c71c8f'
  blobWriter: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  blobReader: '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1'
}

resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: workerIdentityName
}
resource insights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: insightsName
}
resource reader 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-reader'
  location: region
  tags: tags
}
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: prefix
  location: region
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: ['10.53.0.0/24'] }
    subnets: [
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
        properties: { addressPrefix: '10.53.0.64/26', privateEndpointNetworkPolicies: 'Disabled' }
      }
    ]
  }
}
resource search 'Microsoft.Search/searchServices@2023-11-01' = {
  name: prefix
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
  name: 'fdrsmk${runId}'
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
    publicNetworkAccess: 'Disabled'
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
  name: prefix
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
  properties: { resource: { id: 'foundry-operations' } }
}
resource publication 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-05-15' = {
  name: 'publication'
  parent: database
  properties: {
    resource: { id: 'publication', partitionKey: { paths: ['/sourceKey'], kind: 'Hash' } }
    options: { throughput: 400 }
  }
}
var links = [
  { name: 'search', target: search.id, group: 'searchService', zone: 'privatelink.search.windows.net' }
  { name: 'blob', target: storage.id, group: 'blob', zone: 'privatelink.blob.${environment().suffixes.storage}' }
  { name: 'cosmos', target: cosmos.id, group: 'Sql', zone: 'privatelink.documents.azure.com' }
]
resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = [for link in links: {
  name: '${prefix}-${link.name}'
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
  name: prefix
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
resource inputGrant 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: inputs
  name: guid(inputs.id, worker.id, roleIds.blobWriter)
  properties: {
    principalId: worker.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.blobWriter)
  }
}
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
resource catalogGrant 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-05-15' = [for entry in [
  { identity: worker.id, isReader: false, role: '00000000-0000-0000-0000-000000000002' }
  { identity: reader.id, isReader: true, role: '00000000-0000-0000-0000-000000000001' }
]: {
  parent: cosmos
  name: guid(cosmos.id, entry.identity, entry.role)
  properties: {
    principalId: entry.isReader ? reader.properties.principalId : worker.properties.principalId
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/${entry.role}'
    scope: '${cosmos.id}/dbs/foundry-operations/colls/publication'
  }
  dependsOn: [publication]
}]
resource appsEnvironment 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: prefix
  location: region
  tags: tags
  properties: {
    workloadProfiles: [{ name: 'Consumption', workloadProfileType: 'Consumption' }]
    vnetConfiguration: { internal: true, infrastructureSubnetId: '${network.id}/subnets/${appSubnet}' }
    appLogsConfiguration: { destination: 'azure-monitor' }
  }
}
resource job 'Microsoft.App/jobs@2025-01-01' = {
  name: prefix
  location: region
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${worker.id}': {}
      '${reader.id}': {}
    }
  }
  properties: {
    environmentId: appsEnvironment.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 240
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      secrets: [{ name: 'telemetry-connection', value: insights.properties.ConnectionString }]
    }
    template: {
      containers: [{
        name: 'fixture'
        image: 'docker.io/library/python:3.12-alpine'
        command: ['python', '-c']
        args: [runner]
        env: [
          { name: 'SMOKE_RUN_ID', value: runId }
          { name: 'AZURE_CLIENT_ID', value: worker.properties.clientId }
          { name: 'SMOKE_QUERY_CLIENT_ID', value: reader.properties.clientId }
          { name: 'FOUNDRY_OPENAI_ENDPOINT', value: foundryEndpoint }
          { name: 'FOUNDRY_EMBEDDING_DEPLOYMENT', value: embeddingDeployment }
          { name: 'FOUNDRY_ANSWER_DEPLOYMENT', value: answerDeployment }
          { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', secretRef: 'telemetry-connection' }
        ]
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
      }]
    }
  }
  dependsOn: [dnsGroup, dnsLink, searchGrant, inputGrant, previewGrant, catalogGrant]
}
