targetScope = 'resourceGroup'
param deployApproved bool = false
param vaultName string
param operatorObjectId string
param operatorIpv4 string
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = if (deployApproved) {
  name: vaultName
  location: 'uksouth'
  tags: { project: 'foundry-rag', purpose: 'github-app-credentials', retention: 'project-credential-vault' }
  properties: {
    tenantId: tenant().tenantId
    sku: { name: 'standard', family: 'A' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
    enablePurgeProtection: true
    publicNetworkAccess: 'Enabled'
    networkAcls: { defaultAction: 'Deny', bypass: 'None', ipRules: [{ value: operatorIpv4 }] }
  }
}
var role = 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
resource operatorAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployApproved) {
  scope: vault!
  name: guid(vault!.id, operatorObjectId, role)
  properties: { principalId: operatorObjectId, principalType: 'User', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', role) }
}
