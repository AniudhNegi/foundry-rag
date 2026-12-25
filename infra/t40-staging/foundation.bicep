targetScope = 'resourceGroup'

@description('Off by default. This partial foundation does not authorize a live deployment.')
param deployApproved bool = false
@description('Only with separately approved T41 trusted-service exception; default PDF storage remains private.')
param stagingDeadLetterExceptionApproved bool = false

@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string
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

// Establish the network and data identities before creating any dependents.
module data '../t22-smoke/private-data.bicep' = if (deployApproved) {
  name: runId == 'c41f23d12' ? '${names.prefix}-data' : 'fdrt40-data-${runId}'
  params: {
    runId: runId
    expiresUtc: expiresUtc
    stagingSmoke: true
    stagingDeadLetterExceptionApproved: stagingDeadLetterExceptionApproved
  }
}

module registry '../release/t39-private-acr.bicep' = if (deployApproved) {
  name: runId == 'c41f23d12' ? '${names.prefix}-registry' : 'fdrt40-registry-${runId}'
  params: {
    runId: runId
    expiresUtc: expiresUtc
    deployApproved: deployApproved
    stagingSmoke: true
  }
  dependsOn: [data]
}

module messaging '../t22-smoke/private-messaging.bicep' = if (deployApproved) {
  name: runId == 'c41f23d12' ? '${names.prefix}-messaging' : 'fdrt40-messaging-${runId}'
  params: {
    runId: runId
    expiresUtc: expiresUtc
    inputStorageName: data!.outputs.inputStorageName
    testNetworkName: data!.outputs.networkName
    workerPrincipalId: data!.outputs.workerPrincipalId
    workerIdentityId: data!.outputs.workerIdentityId
    stagingSmoke: true
  }
}

output targets object = deployApproved ? {
  functionsSubnetId: data!.outputs.functionsSubnetId
  appsSubnetId: data!.outputs.appSubnetId
  registryId: registry!.outputs.registryId
  publisher: registry!.outputs.publisherIdentity
  pullOnly: registry!.outputs.readbackIdentity
  namespace: messaging!.outputs.namespace
} : {}
