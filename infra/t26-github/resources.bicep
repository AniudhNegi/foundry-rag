targetScope = 'resourceGroup'
param runId string
param expiresUtc string
param operatorObjectId string
param operatorIpv4 string
param githubHookCidrs array
param vaultName string
var region = 'uksouth'
var prefix = 'fdrt26-${runId}'
var tags = { purpose: 'foundry-rag-github-t26', smokeRun: runId, expiresUtc: expiresUtc }
var roles = {
  blobOwner: 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
  blobWriter: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  queueWriter: '974c5e8b-45b9-4653-ba55-5f855dd0fb88'
  tableWriter: '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
  secretReader: '4633458b-17de-408a-b874-0445c86b69e6'
  secretOfficer: 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
  busSender: '69a216fc-b8fb-44d8-bc22-1f3c2cd27a39'
  busReceiver: '4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0'
}
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-worker'
  location: region
  tags: tags
}
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: prefix
  location: region
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: ['10.64.0.0/24'] }
    subnets: [
      { name: 'functions', properties: { addressPrefix: '10.64.0.0/26', delegations: [{ name: 'flex', properties: { serviceName: 'Microsoft.App/environments' } }] } }
      { name: 'services', properties: { addressPrefix: '10.64.0.64/26', privateEndpointNetworkPolicies: 'Disabled' } }
    ]
  }
}
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'fdrt26${runId}'
  location: region
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowSharedKeyAccess: false
    allowBlobPublicAccess: false
    publicNetworkAccess: 'Enabled'
    networkAcls: { defaultAction: 'Deny', bypass: 'None', ipRules: [{ action: 'Allow', value: operatorIpv4 }] }
  }
}
resource blob 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  name: 'default'
  parent: storage
  properties: { isVersioningEnabled: true, deleteRetentionPolicy: { enabled: true, days: 7 } }
}
resource queueService 'Microsoft.Storage/storageAccounts/queueServices@2023-05-01' = { parent: storage, name: 'default' }
resource tableService 'Microsoft.Storage/storageAccounts/tableServices@2023-05-01' = { parent: storage, name: 'default' }
resource containers 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = [for name in ['function-packages', 'snapshots']: {
  parent: blob
  name: name
  properties: { publicAccess: 'None' }
}]
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' existing = { name: vaultName }
resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-05-15' = {
  name: prefix
  location: region
  tags: tags
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    consistencyPolicy: { defaultConsistencyLevel: 'Strong' }
    locations: [{ locationName: region, failoverPriority: 0, isZoneRedundant: false }]
    disableLocalAuth: true
    publicNetworkAccess: 'Enabled'
    ipRules: [{ ipAddressOrRange: operatorIpv4 }]
  }
}
resource database 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-05-15' = {
  name: 'foundry-operations'
  parent: cosmos
  properties: { resource: { id: 'foundry-operations' }, options: { throughput: 400 } }
}
resource collections 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-05-15' = [for name in ['sources', 'jobs']: {
  name: name
  parent: database
  properties: { resource: { id: name, partitionKey: { paths: ['/sourceKey'], kind: 'Hash' }, defaultTtl: -1 } }
}]
resource bus 'Microsoft.ServiceBus/namespaces@2024-01-01' = {
  name: prefix
  location: region
  tags: tags
  sku: { name: 'Premium', tier: 'Premium', capacity: 1 }
  properties: { minimumTlsVersion: '1.2', disableLocalAuth: true, publicNetworkAccess: 'Disabled' }
}
resource sync 'Microsoft.ServiceBus/namespaces/queues@2024-01-01' = {
  parent: bus
  name: 'github-sync'
  properties: {
    requiresDuplicateDetection: true
    duplicateDetectionHistoryTimeWindow: 'PT1H'
    defaultMessageTimeToLive: 'P1D'
    deadLetteringOnMessageExpiration: true
    maxDeliveryCount: 3
  }
}
var connections = [
  { name: 'blob', target: storage.id, group: 'blob', zone: 'privatelink.blob.${environment().suffixes.storage}' }
  { name: 'queue', target: storage.id, group: 'queue', zone: 'privatelink.queue.${environment().suffixes.storage}' }
  { name: 'table', target: storage.id, group: 'table', zone: 'privatelink.table.${environment().suffixes.storage}' }
  { name: 'vault', target: vault.id, group: 'vault', zone: 'privatelink.vaultcore.azure.net' }
  { name: 'cosmos', target: cosmos.id, group: 'Sql', zone: 'privatelink.documents.azure.com' }
  { name: 'bus', target: bus.id, group: 'namespace', zone: 'privatelink.servicebus.windows.net' }
]
resource endpoints 'Microsoft.Network/privateEndpoints@2024-05-01' = [for link in connections: {
  name: '${prefix}-${link.name}'
  location: region
  tags: tags
  properties: {
    subnet: { id: '${network.id}/subnets/services' }
    privateLinkServiceConnections: [{ name: link.name, properties: { privateLinkServiceId: link.target, groupIds: [link.group] } }]
  }
}]
resource zones 'Microsoft.Network/privateDnsZones@2020-06-01' = [for link in connections: {
  name: link.zone
  location: 'global'
  tags: tags
}]
resource zoneLinks 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = [for (link, i) in connections: {
  parent: zones[i]
  name: prefix
  location: 'global'
  properties: { virtualNetwork: { id: network.id }, registrationEnabled: false }
}]
resource zoneGroups 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = [for (link, i) in connections: {
  parent: endpoints[i]
  name: 'default'
  properties: { privateDnsZoneConfigs: [{ name: link.name, properties: { privateDnsZoneId: zones[i].id } }] }
}]
var storageGrants = [
  { role: roles.blobOwner, worker: true, identity: worker.id }
  { role: roles.queueWriter, worker: true, identity: worker.id }
  { role: roles.tableWriter, worker: true, identity: worker.id }
  { role: roles.blobWriter, worker: false, identity: operatorObjectId }
]
resource storageAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for grant in storageGrants: {
  scope: storage
  name: guid(storage.id, grant.identity, grant.role)
  properties: { principalId: grant.worker ? worker.properties.principalId : operatorObjectId, principalType: grant.identity == operatorObjectId ? 'User' : 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', grant.role) }
}]
var vaultGrants = [
  { role: roles.secretReader, worker: true, identity: worker.id }
]
resource vaultAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for grant in vaultGrants: {
  scope: vault
  name: guid(vault.id, grant.identity, grant.role)
  properties: { principalId: grant.worker ? worker.properties.principalId : operatorObjectId, principalType: grant.identity == operatorObjectId ? 'User' : 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', grant.role) }
}]
resource busAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: sync
  name: guid(sync.id, worker.id, roles.busSender)
  properties: { principalId: worker.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.busSender) }
}
// Prerequisite for the next task's snapshot worker; scoped to this disposable queue.
resource snapshotReceiverAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: sync
  name: guid(sync.id, worker.id, roles.busReceiver)
  properties: { principalId: worker.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.busReceiver) }
}
var cosmosGrants = [
  { container: 'sources', identity: worker.id, worker: true, role: '00000000-0000-0000-0000-000000000001' }
  { container: 'jobs', identity: worker.id, worker: true, role: '00000000-0000-0000-0000-000000000002' }
  { container: 'sources', identity: operatorObjectId, worker: false, role: '00000000-0000-0000-0000-000000000002' }
  { container: 'jobs', identity: operatorObjectId, worker: false, role: '00000000-0000-0000-0000-000000000001' }
]
resource cosmosAccess 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-05-15' = [for grant in cosmosGrants: {
  parent: cosmos
  name: guid(cosmos.id, grant.container, grant.identity)
  properties: { principalId: grant.worker ? worker.properties.principalId : operatorObjectId, roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/${grant.role}', scope: '${cosmos.id}/dbs/foundry-operations/colls/${grant.container}' }
  dependsOn: [collections]
}]
resource plan 'Microsoft.Web/serverfarms@2024-11-01' = {
  name: prefix
  location: region
  tags: tags
  kind: 'functionapp'
  sku: { name: 'FC1', tier: 'FlexConsumption' }
  properties: { reserved: true }
}
resource app 'Microsoft.Web/sites@2024-11-01' = {
  name: prefix
  location: region
  tags: tags
  kind: 'functionapp,linux'
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${worker.id}': {} } }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    publicNetworkAccess: 'Enabled'
    virtualNetworkSubnetId: '${network.id}/subnets/functions'
    functionAppConfig: {
      runtime: { name: 'python', version: '3.12' }
      deployment: { storage: { type: 'blobContainer', value: '${storage.properties.primaryEndpoints.blob}function-packages', authentication: { type: 'UserAssignedIdentity', userAssignedIdentityResourceId: worker.id } } }
      scaleAndConcurrency: { maximumInstanceCount: 1, instanceMemoryMB: 512, triggers: { http: { perInstanceConcurrency: 1 } } }
    }
    siteConfig: {
      minTlsVersion: '1.2'
      scmMinTlsVersion: '1.2'
      ftpsState: 'Disabled'
      ipSecurityRestrictionsDefaultAction: 'Deny'
      ipSecurityRestrictions: [for (cidr, i) in concat(githubHookCidrs, ['${operatorIpv4}/32']): { ipAddress: cidr, action: 'Allow', priority: 100 + i, name: 'approved-${i}' }]
      appSettings: [
        { name: 'AZURE_CLIENT_ID', value: worker.properties.clientId }
        { name: 'AzureWebJobsStorage__credential', value: 'managedidentity' }
        { name: 'AzureWebJobsStorage__clientId', value: worker.properties.clientId }
        { name: 'AzureWebJobsStorage__blobServiceUri', value: 'https://${storage.name}.blob.${environment().suffixes.storage}' }
        { name: 'AzureWebJobsStorage__queueServiceUri', value: 'https://${storage.name}.queue.${environment().suffixes.storage}' }
        { name: 'AzureWebJobsStorage__tableServiceUri', value: 'https://${storage.name}.table.${environment().suffixes.storage}' }
        { name: 'FOUNDRY_COSMOS_ENDPOINT', value: 'https://${cosmos.name}.documents.azure.com' }
        { name: 'FOUNDRY_SERVICEBUS_NAMESPACE', value: '${bus.name}.servicebus.windows.net' }
        { name: 'FOUNDRY_T26_GITHUB', value: '0' }
      ]
    }
  }
  dependsOn: [storageAccess, vaultAccess, cosmosAccess, busAccess, zoneGroups, zoneLinks, containers]
}
var storageVersion = '2023-05-01'
var networkVersion = '2024-05-01'
var cosmosVersion = '2024-05-15'
var roleVersion = '2022-04-01'
var containersInventory = [for i in range(0, 2): { id: containers[i].id, apiVersion: storageVersion }]
var collectionsInventory = [for i in range(0, 2): { id: collections[i].id, apiVersion: cosmosVersion }]
var endpointsInventory = [for i in range(0, 6): { id: endpoints[i].id, apiVersion: networkVersion }]
var zonesInventory = [for i in range(0, 6): { id: zones[i].id, apiVersion: '2020-06-01' }]
var zoneLinksInventory = [for i in range(0, 6): { id: zoneLinks[i].id, apiVersion: '2020-06-01' }]
var zoneGroupsInventory = [for i in range(0, 6): { id: zoneGroups[i].id, apiVersion: networkVersion }]
var storageAccessInventory = [for i in range(0, 4): { id: storageAccess[i].id, apiVersion: roleVersion }]
var vaultAccessInventory = [for i in range(0, 1): { id: vaultAccess[i].id, apiVersion: roleVersion }]
var cosmosAccessInventory = [for i in range(0, 4): { id: cosmosAccess[i].id, apiVersion: cosmosVersion }]
output inventory array = concat([
  { id: worker.id, apiVersion: '2023-01-31' }
  { id: network.id, apiVersion: networkVersion }
  { id: storage.id, apiVersion: storageVersion }
  { id: blob.id, apiVersion: storageVersion }
  { id: queueService.id, apiVersion: storageVersion }
  { id: tableService.id, apiVersion: storageVersion }
  { id: cosmos.id, apiVersion: cosmosVersion }
  { id: database.id, apiVersion: cosmosVersion }
  { id: bus.id, apiVersion: '2024-01-01' }
  { id: sync.id, apiVersion: '2024-01-01' }
  { id: busAccess.id, apiVersion: roleVersion }
  { id: snapshotReceiverAccess.id, apiVersion: roleVersion }
  { id: plan.id, apiVersion: '2024-11-01' }
  { id: app.id, apiVersion: '2024-11-01' }
], containersInventory, collectionsInventory, endpointsInventory, zonesInventory, zoneLinksInventory, zoneGroupsInventory, storageAccessInventory, vaultAccessInventory, cosmosAccessInventory)
output settings object = { appName: app.name, vaultName: vault.name, storageName: storage.name, cosmosEndpoint: 'https://${cosmos.name}.documents.azure.com', workerClientId: worker.properties.clientId }
