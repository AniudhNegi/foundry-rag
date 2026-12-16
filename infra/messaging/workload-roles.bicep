targetScope = 'resourceGroup'
param storageName string
param bindings array

resource blob 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' existing = {
  name: format('{0}/default', storageName)
}

resource containers 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' existing = [for binding in bindings: {
  parent: blob
  name: binding.container
}]

resource roles 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (binding, i) in bindings: {
  scope: containers[i]
  name: guid(containers[i].id, binding.principalId, binding.roleId)
  properties: {
    principalId: binding.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', binding.roleId)
  }
}]
