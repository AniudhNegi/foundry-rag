targetScope = 'resourceGroup'
param deployApproved bool = false
@minLength(6)
@maxLength(12)
param runId string
param expiresUtc string
param operatorObjectId string
param operatorIpv4 string
param githubHookCidrs array
param vaultName string
module resources './resources.bicep' = if (deployApproved) {
  name: 'fdrt26-resources-${runId}'
  params: {
    runId: runId
    expiresUtc: expiresUtc
    operatorObjectId: operatorObjectId
    operatorIpv4: operatorIpv4
    githubHookCidrs: githubHookCidrs
    vaultName: vaultName
  }
}
output inventory array = deployApproved ? resources!.outputs.inventory : []
output settings object = deployApproved ? resources!.outputs.settings : {}
