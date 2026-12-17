targetScope = 'resourceGroup'

@description('Default-off gate for one explicitly approved synthetic run.')
param deployApproved bool = false
@minLength(6)
@maxLength(12)
param runId string
param expiresUtc string
module data './private-data.bicep' = if (deployApproved) {
  name: 'fdrt22-data-${runId}'
  params: {
    runId: runId
    expiresUtc: expiresUtc
  }
}

module messaging './private-messaging.bicep' = if (deployApproved) {
  name: format('fdrt22-messaging-{0}', runId)
  params: {
    runId: runId
    expiresUtc: expiresUtc
    inputStorageName: data!.outputs.inputStorageName
    testNetworkName: data!.outputs.networkName
    workerPrincipalId: data!.outputs.workerPrincipalId
  }
}
