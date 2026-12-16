targetScope = 'resourceGroup'
param settings object

resource search 'Microsoft.Search/searchServices@2023-11-01' = {
  name: settings.searchName
  location: settings.location
  sku: { name: settings.searchSku }
  properties: {
    publicNetworkAccess: 'disabled'
    disableLocalAuth: true
    replicaCount: settings.replicaCount
    partitionCount: settings.partitionCount
  }
}

resource foundry 'Microsoft.CognitiveServices/accounts@2024-10-01' existing = {
  name: settings.foundryAccountName
}

resource model 'Microsoft.CognitiveServices/accounts/deployments@2024-10-01' = [for deployment in [
  settings.embedding
  settings.generation
]: {
  parent: foundry
  name: deployment.deploymentName
  sku: { name: deployment.sku, capacity: deployment.capacity }
  properties: {
    model: { format: deployment.format, name: deployment.model, version: deployment.version }
  }
}]

resource extraction 'Microsoft.CognitiveServices/accounts@2024-10-01' = if (settings.createDocumentIntelligence) {
  name: settings.documentIntelligenceName
  location: settings.location
  kind: 'FormRecognizer'
  sku: { name: settings.documentIntelligenceSku }
  properties: {
    publicNetworkAccess: 'Disabled'
    disableLocalAuth: true
    customSubDomainName: settings.documentIntelligenceName
  }
}

var roles = [
  { principal: settings.queryPrincipal, id: '1407120a-92aa-4202-b7e9-c0e197c71c8f' }
  { principal: settings.indexerPrincipal, id: '8ebe5a00-799e-43f5-93ac-243d3dce84a7' }
]
resource dataRoles 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for binding in roles: {
  scope: search
  name: guid(search.id, binding.principal, binding.id)
  properties: {
    principalId: binding.principal
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', binding.id)
  }
}]

output searchEndpoint string = format('https://{0}.search.windows.net', search.name)
output embeddingDimension int = settings.embedding.dimensions
