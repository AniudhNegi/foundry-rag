targetScope = 'resourceGroup'

@description('Default off; an approved exact cost and independently armed cleanup are required.')
param deployApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string

var prefix = 'fdrt40-${runId}'
var region = 'uksouth'
var enabled = deployApproved && startsWith(runId, 'c41f')
var tags = { purpose: 'foundry-rag-synthetic-t41', smokeRun: runId, expiresUtc: expiresUtc }
var speechRole = 'f2dc8367-1007-4938-bd23-fe263f013447'
var ocrRole = 'a97b65f3-24c7-4388-baec-2e87135dc908'
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-worker' }
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: prefix }
var cognitiveSettings = [
  { name: 'speech', kind: 'SpeechServices', role: speechRole }
  { name: 'ocr', kind: 'FormRecognizer', role: ocrRole }
]
resource cognitive 'Microsoft.CognitiveServices/accounts@2023-05-01' = [for entry in cognitiveSettings: if (enabled) {
  name: '${prefix}-${entry.name}'
  location: region
  tags: tags
  kind: entry.kind
  sku: { name: 'S0' }
  properties: {
    customSubDomainName: '${prefix}-${entry.name}'
    disableLocalAuth: true
    publicNetworkAccess: 'Disabled'
    networkAcls: { defaultAction: 'Deny', ipRules: [], virtualNetworkRules: [] }
  }
}]
resource cognitiveGrant 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (entry, i) in cognitiveSettings: if (enabled) {
  scope: cognitive[i]
  name: guid(cognitive[i].id, worker.id, entry.role)
  properties: {
    principalId: worker.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', entry.role)
  }
}]
var zones = [
  'privatelink.cognitiveservices.azure.com'
]
resource dns 'Microsoft.Network/privateDnsZones@2020-06-01' = [for zone in zones: if (enabled) {
  name: zone
  location: 'global'
  tags: tags
}]
resource links 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = [for (zone, i) in zones: if (enabled) {
  parent: dns[i]
  name: prefix
  location: 'global'
  tags: tags
  properties: { virtualNetwork: { id: network.id }, registrationEnabled: false }
}]
var privateTargets = [
  { label: 'speech', target: resourceId('Microsoft.CognitiveServices/accounts', '${prefix}-speech'), group: 'account', zone: 0 }
  { label: 'ocr', target: resourceId('Microsoft.CognitiveServices/accounts', '${prefix}-ocr'), group: 'account', zone: 0 }
]
resource endpoints 'Microsoft.Network/privateEndpoints@2024-05-01' = [for entry in privateTargets: if (enabled) {
  name: '${prefix}-${entry.label}'
  location: region
  tags: tags
  properties: {
    subnet: { id: '${network.id}/subnets/private-services' }
    privateLinkServiceConnections: [{ name: entry.label, properties: { privateLinkServiceId: entry.target, groupIds: [entry.group] } }]
  }
  dependsOn: [cognitive]
}]
resource endpointDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = [for (entry, i) in privateTargets: if (enabled) {
  parent: endpoints[i]
  name: 'default'
  properties: { privateDnsZoneConfigs: [{ name: entry.label, properties: { privateDnsZoneId: dns[entry.zone].id } }] }
}]
