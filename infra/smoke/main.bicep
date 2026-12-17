targetScope = 'resourceGroup'

@description('Only enable for one explicitly approved disposable synthetic run.')
param deployApproved bool = false
@minLength(6)
@maxLength(12)
param runId string
param expiresUtc string
param workerIdentityName string
param insightsName string
param foundryEndpoint string
param embeddingDeployment string
param answerDeployment string
@secure()
param runner string

module privateSmoke './resources.bicep' = if (deployApproved) {
  name: 'fdrsmk-${runId}'
  params: {
    runId: runId
    expiresUtc: expiresUtc
    runner: runner
    workerIdentityName: workerIdentityName
    insightsName: insightsName
    foundryEndpoint: foundryEndpoint
    embeddingDeployment: embeddingDeployment
    answerDeployment: answerDeployment
  }
}
