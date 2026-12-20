targetScope = 'resourceGroup'

param deployApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string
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

// Foundation must already exist. Reuse its VNet, registry and exact identities.
module publisher '../release/t39-private-proof.bicep' = if (deployApproved) {
  name: 'fdrt40-publisher-${runId}'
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
  }
}

output resourceIds array = deployApproved ? publisher!.outputs.resourceIds : []
