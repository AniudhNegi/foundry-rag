targetScope = 'resourceGroup'

@description('Default off. Exact inventory, private network, cost and independent cleanup must be approved separately.')
param deployApproved bool = false
param recoveryApproved bool = false
param githubApproved bool = false
@description('Explicitly approved trusted Azure service access to the disposable input storage is required for real Event Grid dead-letter delivery. This module never changes its network ACL.')
param deadLetterNetworkVerified bool = false
@description('Exact role grants and private Key Vault access verified outside this disposable stack.')
param githubAccessVerified bool = false
param privateImagesVerified bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string
param foundryName string
param githubAppId string = ''
param githubAppPemRef string = ''
param githubConnections string = ''
param githubJobId string = ''
param githubCommit string = ''
param workerDigest string = ''
param pipelineVersion string = 'synthetic-t41-media-v1'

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
var prefix = names.prefix
var location = 'uksouth'
var tags = { purpose: 'foundry-rag-synthetic-t41', smokeRun: runId, expiresUtc: expiresUtc }
var recovery = deployApproved && recoveryApproved && deadLetterNetworkVerified
var github = deployApproved && githubApproved && githubAccessVerified && privateImagesVerified && startsWith(workerDigest, 'sha256:') && length(workerDigest) == 71 && !empty(githubAppId) && !empty(githubAppPemRef) && !empty(githubConnections) && length(githubJobId) == 64 && length(githubCommit) == 40
var blobOwner = 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
var blobWriter = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
var queueWriter = '974c5e8b-45b9-4653-ba55-5f855dd0fb88'

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = { name: names.inputs }
resource blobs 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' existing = { parent: storage, name: 'default' }
resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-05-15' existing = { name: names.cosmos }
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: names.workerIdentity }
resource api 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: names.apiIdentity }
resource reader 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: names.readerIdentity }
resource topic 'Microsoft.EventGrid/systemTopics@2022-06-15' existing = { name: names.topic }
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: names.network }
resource zone 'Microsoft.Network/privateDnsZones@2020-06-01' existing = { name: 'privatelink.queue.${environment().suffixes.storage}' }
resource apps 'Microsoft.App/managedEnvironments@2025-01-01' existing = { name: names.apps }

resource failed 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = if (recovery) {
  parent: blobs
  name: 'eventgrid-failed'
  properties: { publicAccess: 'None' }
}
resource gridWrite 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (recovery) {
  scope: failed
  name: guid(failed.id, topic.id, blobWriter)
  properties: { principalId: topic.identity.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobWriter) }
}
resource workerFailed 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (recovery) {
  scope: failed
  name: guid(failed.id, worker.id, blobOwner)
  properties: { principalId: worker.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobOwner) }
}
// The blob-trigger extension needs queue access on this disposable input account.
resource workerQueue 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (recovery) {
  scope: storage
  name: guid(storage.id, worker.id, queueWriter)
  properties: { principalId: worker.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', queueWriter) }
}
resource queueEndpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = if (recovery) {
  name: '${names.pePrefix}-input-queue'
  location: location
  tags: tags
  properties: {
    subnet: { id: '${network.id}/subnets/private-services' }
    privateLinkServiceConnections: [{ name: 'queue', properties: { privateLinkServiceId: storage.id, groupIds: ['queue'] } }]
  }
}
resource endpointDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = if (recovery) {
  parent: queueEndpoint
  name: 'default'
  properties: { privateDnsZoneConfigs: [{ name: 'queue', properties: { privateDnsZoneId: zone.id } }] }
}
resource apiJobs 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-05-15' = if (recovery || github) {
  parent: cosmos
  name: guid(cosmos.id, 'jobs', api.id)
  properties: {
    principalId: api.properties.principalId
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/00000000-0000-0000-0000-000000000002'
    scope: '${cosmos.id}/dbs/foundry-operations/colls/jobs'
  }
}
resource snapshots 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = if (github) {
  parent: blobs
  name: 'snapshots'
  properties: { publicAccess: 'None' }
}
resource snapshotWriter 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (github) {
  scope: snapshots
  name: guid(snapshots.id, worker.id, blobWriter)
  properties: { principalId: worker.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobWriter) }
}
// Manual, one exact reserved snapshot, no public webhook or standing timer.
resource gitJob 'Microsoft.App/jobs@2025-01-01' = if (github) {
  name: '${prefix}-git-fixture'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${worker.id}': {}, '${reader.id}': {} } }
  properties: {
    environmentId: apps.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 600
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      registries: [{ server: '${names.registry}.azurecr.io', identity: reader.id }]
    }
    template: {
      containers: [{
        name: 'git-fixture'
        image: '${names.registry}.azurecr.io/foundry-worker@${workerDigest}'
        command: ['python3', '-m', 'foundry_rag.t41_git_fixture']
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
        env: [
          { name: 'PYTHONPATH', value: '/app/foundry-t22.pyz:/opt/deps' }
          { name: 'AZURE_CLIENT_ID', value: worker.properties.clientId }
          { name: 'FOUNDRY_T41_GIT_JOB', value: '1' }
          { name: 'FOUNDRY_T27_SNAPSHOTS', value: '1' }
          { name: 'FOUNDRY_T29_GIT_SYNC', value: '1' }
          { name: 'FOUNDRY_T41_GIT_JOB_ID', value: githubJobId }
          { name: 'FOUNDRY_T41_GIT_SHA', value: githubCommit }
          { name: 'FOUNDRY_GIT_CONNECTIONS', value: githubConnections }
          { name: 'FOUNDRY_GITHUB_APP_ID', value: githubAppId }
          { name: 'FOUNDRY_GITHUB_APP_PEM_REF', value: githubAppPemRef }
          { name: 'FOUNDRY_BLOB_ENDPOINT', value: 'https://${names.inputs}.blob.${environment().suffixes.storage}' }
          { name: 'FOUNDRY_COSMOS_ENDPOINT', value: 'https://${names.cosmos}.documents.azure.com' }
          { name: 'FOUNDRY_SEARCH_ENDPOINT', value: 'https://${names.search}.search.windows.net' }
          { name: 'FOUNDRY_SEARCH_INDEX', value: 'synthetic-t22' }
          { name: 'FOUNDRY_OPENAI_ENDPOINT', value: 'https://${toLower(foundryName)}.openai.azure.com' }
          { name: 'FOUNDRY_EMBEDDING_DEPLOYMENT', value: 'foundry-rag-embedding-dev' }
          { name: 'FOUNDRY_ANSWER_DEPLOYMENT', value: 'foundry-rag-answer-dev' }
          { name: 'FOUNDRY_EMBEDDING_DIMENSIONS', value: '1536' }
          { name: 'FOUNDRY_EMBEDDING_VERSION', value: 'text-embedding-3-small' }
          { name: 'FOUNDRY_PIPELINE_VERSION', value: pipelineVersion }
        ]
      }]
    }
  }
  dependsOn: [snapshotWriter]
}
