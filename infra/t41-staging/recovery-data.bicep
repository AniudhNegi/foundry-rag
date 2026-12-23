targetScope = 'resourceGroup'

@description('Exact combined staging proof only, separately included in reviewed cleanup manifest.')
param deployApproved bool = false
@minLength(8)
@maxLength(12)
param runId string

var prefix = 'fdrt40-${runId}'
var databaseName = 'foundry-recovery-${runId}'
var enabled = deployApproved && startsWith(runId, 'c41')

resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-05-15' existing = { name: prefix }
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-worker' }
resource api 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-api' }
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = { name: 'fdrt40${runId}' }
resource blobs 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' existing = { parent: storage, name: 'default' }

// Separate shared throughput database in same account. Include its 400 RU/s
// minimum in the reviewed cost estimate; never create a second Cosmos account.
resource database 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-05-15' = if (enabled) {
  parent: cosmos
  name: databaseName
  properties: { resource: { id: databaseName }, options: { throughput: 400 } }
}
resource collections 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-05-15' = [for name in ['sources', 'jobs', 'publication']: if (enabled) {
  parent: database
  name: name
  properties: { resource: { id: name, partitionKey: { paths: ['/sourceKey'], kind: 'Hash' } } }
}]
var grants = [
  { container: 'sources', api: true }
  { container: 'publication', api: true }
  { container: 'sources', api: false }
  { container: 'jobs', api: false }
  { container: 'publication', api: false }
]
resource dataGrant 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-05-15' = [for entry in grants: if (enabled) {
  parent: cosmos
  name: guid(cosmos.id, databaseName, entry.container, entry.api ? api.id : worker.id)
  properties: {
    principalId: entry.api ? api.properties.principalId : worker.properties.principalId
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/${entry.api ? '00000000-0000-0000-0000-000000000001' : '00000000-0000-0000-0000-000000000002'}'
    scope: '${cosmos.id}/dbs/${databaseName}/colls/${entry.container}'
  }
  dependsOn: [collections]
}]
resource derived 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = if (enabled) {
  parent: blobs
  name: 'derived-t43'
  properties: { publicAccess: 'None' }
}
var blobWriter = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
var blobReader = '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1'
resource derivedGrant 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for entry in [
  { api: false, role: blobWriter }
  { api: true, role: blobReader }
]: if (enabled) {
  scope: derived
  name: guid(derived.id, entry.api ? api.id : worker.id, entry.role)
  properties: {
    principalId: entry.api ? api.properties.principalId : worker.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', entry.role)
  }
}]
