targetScope = 'resourceGroup'

param deployApproved bool = false
@description('Set only after the protected sender and private publishing job verify the exact package SHA.')
param privatePackageVerified bool = false
@minLength(8)
@maxLength(12)
param runId string

resource durable 'Microsoft.Web/sites@2024-04-01' existing = { name: 'fdrt40-${runId}-fn' }
resource oneDeploy 'Microsoft.Web/sites/extensions@2022-09-01' = if (deployApproved && privatePackageVerified) {
  parent: durable
  name: 'onedeploy'
  // Documented Flex OneDeploy fields not modeled in Bicep's extension schema:
  // https://learn.microsoft.com/azure/azure-functions/functions-infrastructure-as-code
  #disable-next-line BCP187
  location: 'uksouth'
  #disable-next-line BCP187
  properties: {
    packageUri: 'https://fdrt40fn${runId}.blob.${environment().suffixes.storage}/function-incoming/released-package.zip'
    remoteBuild: false
  }
}
