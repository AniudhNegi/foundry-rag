targetScope = 'resourceGroup'

@description('Off by default. This partial foundation does not authorize a live deployment.')
param deployApproved bool = false
@description('Only with separately approved T41 trusted-service exception; default PDF storage remains private.')
param stagingDeadLetterExceptionApproved bool = false

@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string

// Establish the network and data identities before creating any dependents.
module data '../t22-smoke/private-data.bicep' = if (deployApproved) {
  name: 'fdrt40-data-${runId}'
  params: {
    runId: runId
    expiresUtc: expiresUtc
    stagingSmoke: true
    stagingDeadLetterExceptionApproved: stagingDeadLetterExceptionApproved
  }
}

module registry '../release/t39-private-acr.bicep' = if (deployApproved) {
  name: 'fdrt40-registry-${runId}'
  params: {
    runId: runId
    expiresUtc: expiresUtc
    deployApproved: deployApproved
    stagingSmoke: true
  }
  dependsOn: [data]
}

module messaging '../t22-smoke/private-messaging.bicep' = if (deployApproved) {
  name: 'fdrt40-messaging-${runId}'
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
