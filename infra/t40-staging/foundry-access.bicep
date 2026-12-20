targetScope = 'resourceGroup'

// Run only in the existing model account's resource group, separately reviewed.
param grantApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
var prefix = 'fdrt40-${runId}'
var scopeAllowed = grantApproved && resourceGroup().name == 'rag_foundry_test'
var inferenceRole = '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = {
  name: 'anirudhFoundryTest'
}
resource runtimeIdentities 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = [for application in ['api', 'worker']: {
  name: '${prefix}-${application}'
  scope: resourceGroup('${prefix}-proof')
}]
resource inference 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (application, i) in ['api', 'worker']: if (scopeAllowed) {
  name: guid(foundry.id, runtimeIdentities[i].id, inferenceRole)
  scope: foundry
  properties: {
    principalId: runtimeIdentities[i].properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', inferenceRole)
  }
}]
