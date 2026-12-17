targetScope = 'resourceGroup'

@description('Default-off gate for one explicitly approved synthetic run.')
param deployApproved bool = false
@minLength(6)
@maxLength(12)
param runId string
param expiresUtc string
param inputStorageName string
param testNetworkName string
param workerPrincipalId string

module messaging './private-messaging.bicep' = if (deployApproved) {
  name: format('fdrt22-messaging-{0}', runId)
  params: {
    runId: runId
    expiresUtc: expiresUtc
    inputStorageName: inputStorageName
    testNetworkName: testNetworkName
    workerPrincipalId: workerPrincipalId
  }
}
