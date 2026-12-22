targetScope = 'resourceGroup'

param deployApproved bool = false
@description('A separate readiness check must confirm the function package, session-enabled binding and private dependencies.')
param soleConsumerVerified bool = false
@description('Only after separately approved dead-letter destination, scoped identity and trusted-service delivery are verified.')
param recoveryVerified bool = false
@minLength(8)
@maxLength(12)
param runId string

var prefix = 'fdrt40-${runId}'
resource topic 'Microsoft.EventGrid/systemTopics@2022-06-15' existing = { name: '${prefix}-blob' }
resource bus 'Microsoft.ServiceBus/namespaces@2024-01-01' existing = { name: prefix }
resource queue 'Microsoft.ServiceBus/namespaces/queues@2024-01-01' existing = {
  parent: bus
  name: 'blob-ingest'
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = { name: 'fdrt40${runId}' }
resource events 'Microsoft.EventGrid/systemTopics/eventSubscriptions@2022-06-15' = if (deployApproved && soleConsumerVerified && recoveryVerified) {
  parent: topic
  name: 'synthetic-inputs-created'
  properties: {
    eventDeliverySchema: 'EventGridSchema'
    filter: {
      includedEventTypes: ['Microsoft.Storage.BlobCreated']
      subjectBeginsWith: '/blobServices/default/containers/inputs/blobs/synthetic-t22/'
      isSubjectCaseSensitive: true
    }
    deliveryWithResourceIdentity: {
      identity: { type: 'SystemAssigned' }
      destination: {
        endpointType: 'ServiceBusQueue'
        properties: {
          resourceId: queue.id
          deliveryAttributeMappings: [{
            name: 'SessionId'
            type: 'Static'
            properties: { value: 't40-synthetic-${runId}', isSecret: false }
          }]
        }
      }
    }
    retryPolicy: { maxDeliveryAttempts: 3, eventTimeToLiveInMinutes: 30 }
    deadLetterWithResourceIdentity: {
      identity: { type: 'SystemAssigned' }
      deadLetterDestination: {
        endpointType: 'StorageBlob'
        properties: { resourceId: storage.id, blobContainerName: 'eventgrid-failed' }
      }
    }
  }
}
