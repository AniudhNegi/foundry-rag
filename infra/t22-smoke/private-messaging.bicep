targetScope = 'resourceGroup'
param runId string
param expiresUtc string
param inputStorageName string
param testNetworkName string
param workerPrincipalId string
param workerIdentityId string
param stagingSmoke bool = false

var region = 'uksouth'
var prefix = stagingSmoke ? 'fdrt40-${runId}' : 'fdrt22-${runId}'
var tags = { purpose: stagingSmoke ? 'foundry-rag-synthetic-t40' : 'foundry-rag-synthetic-t22', smokeRun: runId, expiresUtc: expiresUtc }
var senderRole = '69a216fc-b8fb-44d8-bc22-1f3c2cd27a39'
var receiverRole = '4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0'

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: inputStorageName
}
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = {
  name: testNetworkName
}
resource subnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' existing = {
  parent: network
  name: 'private-services'
}
resource bus 'Microsoft.ServiceBus/namespaces@2024-01-01' = {
  name: prefix
  location: region
  tags: tags
  sku: { name: 'Premium', tier: 'Premium', capacity: 1 }
  properties: { minimumTlsVersion: '1.2', disableLocalAuth: true, publicNetworkAccess: 'Enabled' }
}
resource rules 'Microsoft.ServiceBus/namespaces/networkRuleSets@2024-01-01' = {
  parent: bus
  name: 'default'
  properties: {
    defaultAction: 'Deny'
    publicNetworkAccess: 'Enabled'
    trustedServiceAccessEnabled: true
    ipRules: []
    virtualNetworkRules: [{
      subnet: { id: subnet.id }
      ignoreMissingVnetServiceEndpoint: false
    }]
  }
}
resource queue 'Microsoft.ServiceBus/namespaces/queues@2024-01-01' = {
  parent: bus
  name: 'blob-ingest'
  properties: {
    lockDuration: 'PT5M'
    defaultMessageTimeToLive: 'PT30M'
    deadLetteringOnMessageExpiration: true
    maxDeliveryCount: 3
    requiresDuplicateDetection: true
    requiresSession: stagingSmoke
    duplicateDetectionHistoryTimeWindow: 'PT10M'
  }
  dependsOn: [rules]
}
resource topic 'Microsoft.EventGrid/systemTopics@2022-06-15' = {
  name: format('{0}-blob', prefix)
  location: region
  identity: { type: 'SystemAssigned' }
  tags: tags
  properties: { source: storage.id, topicType: 'Microsoft.Storage.StorageAccounts' }
}
resource sender 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: queue
  name: guid(queue.id, topic.id, senderRole)
  properties: {
    principalId: topic.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', senderRole)
  }
}
resource receiver 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: queue
  name: guid(queue.id, workerIdentityId, receiverRole)
  properties: {
    principalId: workerPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', receiverRole)
  }
}
resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: format('{0}-bus', prefix)
  location: region
  tags: tags
  properties: {
    subnet: { id: subnet.id }
    privateLinkServiceConnections: [{
      name: 'servicebus'
      properties: { privateLinkServiceId: bus.id, groupIds: ['namespace'] }
    }]
  }
}
resource dns 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: 'privatelink.servicebus.windows.net'
  location: 'global'
  tags: tags
}
resource dnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = {
  parent: dns
  name: prefix
  location: 'global'
  tags: tags
  properties: { virtualNetwork: { id: network.id }, registrationEnabled: false }
}
resource zoneGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = {
  name: 'default'
  parent: endpoint
  properties: {
    privateDnsZoneConfigs: [{ name: 'servicebus', properties: { privateDnsZoneId: dns.id } }]
  }
}
// T40 creates the topic and queue but no subscription in the foundation.
// A separate reviewed phase must verify the sole consumer before activating delivery.
resource events 'Microsoft.EventGrid/systemTopics/eventSubscriptions@2022-06-15' = if (!stagingSmoke) {
  parent: topic
  name: 'synthetic-inputs-created'
  properties: {
    eventDeliverySchema: 'EventGridSchema'
    filter: {
      includedEventTypes: ['Microsoft.Storage.BlobCreated']
      subjectBeginsWith: '/blobServices/default/containers/inputs/blobs/'
      isSubjectCaseSensitive: true
    }
    deliveryWithResourceIdentity: {
      identity: { type: 'SystemAssigned' }
      destination: { endpointType: 'ServiceBusQueue', properties: { resourceId: queue.id } }
    }
    retryPolicy: { maxDeliveryAttempts: 3, eventTimeToLiveInMinutes: 30 }
  }
  dependsOn: [sender, receiver, zoneGroup, dnsLink]
}
output namespace string = bus.name
