targetScope = 'resourceGroup'

param deployApproved bool = false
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
param expiresEpoch string
@minLength(40)
@maxLength(40)
param sourceCommit string
param senderPrincipalId string
param fileHashes object
param receiptBase64 string
param receiptDigest string
param wireBytes string
param wireSha string
param functionPackageBytes string
param functionPackageSha string
param imageWireBytes string
param dualPackageManifestBase64 string = ''
param dualPackageManifestSha string = ''

// Foundation must already exist. Reuse its VNet, registry and exact identities.
module publisher '../release/t39-private-proof.bicep' = if (deployApproved) {
  name: runId == 'c41f23d12' ? '${names.prefix}-publisher' : 'fdrt40-publisher-${runId}'
  params: {
    deployApproved: deployApproved
    stagingSmoke: true
    runId: runId
    expiresUtc: expiresUtc
    expiresEpoch: expiresEpoch
    sourceCommit: sourceCommit
    senderPrincipalId: senderPrincipalId
    fileHashes: fileHashes
    receiptBase64: receiptBase64
    receiptDigest: receiptDigest
    wireBytes: wireBytes
    wireSha: wireSha
    functionPackageBytes: functionPackageBytes
    functionPackageSha: functionPackageSha
    imageWireBytes: imageWireBytes
    dualPackageManifestBase64: dualPackageManifestBase64
    dualPackageManifestSha: dualPackageManifestSha
  }
}

output resourceIds array = deployApproved ? publisher!.outputs.resourceIds : []
