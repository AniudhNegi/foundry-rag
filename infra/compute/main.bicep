targetScope = 'resourceGroup'

@allowed(['dev', 'staging', 'prod'])
param environment string
@description('Leave false for offline examples. Setting true is not authorized by this repository.')
param deployApproved bool = false
param location string
@minLength(1)
@maxLength(18)
param namePrefix string
@minLength(5)
@maxLength(50)
param registryName string
@minLength(3)
@maxLength(24)
param storageName string
@minLength(3)
@maxLength(24)
param vaultName string
param registrySku string
param storageSku string
param vaultSku string
param functionPlanSku object
param functionRuntime object
param functionScale object
param network object
param workloads array
param job object

module compute './resources.bicep' = if (deployApproved) {
  name: format('foundry-compute-{0}', environment)
  params: {
    location: location
    namePrefix: namePrefix
    registryName: registryName
    storageName: storageName
    vaultName: vaultName
    registrySku: registrySku
    storageSku: storageSku
    vaultSku: vaultSku
    functionPlanSku: functionPlanSku
    functionRuntime: functionRuntime
    functionScale: functionScale
    network: network
    workloads: workloads
    job: job
  }
}
