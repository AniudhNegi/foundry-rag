targetScope = 'resourceGroup'

@description('Exact combined staging proof only, separately included in reviewed cleanup manifest.')
param deployApproved bool = false
@minLength(8)
@maxLength(12)
param runId string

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
var databaseName = 'foundry-recovery-${runId}'
var enabled = deployApproved && startsWith(runId, 'c41')

resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-05-15' existing = { name: names.cosmos }
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: names.workerIdentity }
resource api 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: names.apiIdentity }
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = { name: names.inputs }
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
