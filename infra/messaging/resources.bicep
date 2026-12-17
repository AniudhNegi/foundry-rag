targetScope = 'resourceGroup'
param settings object

var inputName = 'inputs'
var snapshotName = 'snapshots'
var derivedName = 'derived'
var failedName = 'eventgrid-failed'
var queueNames = ['blob-ingest', 'github-sync']
var senderRole = '69a216fc-b8fb-44d8-bc22-1f3c2cd27a39'
var receiverRole = '4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0'
var blobReader = '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1'
var blobWriter = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: settings.storageName
  location: settings.location
  kind: 'StorageV2'
  sku: { name: settings.storageSku }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    publicNetworkAccess: 'Enabled'
    networkAcls: { defaultAction: 'Deny', bypass: 'AzureServices' }
  }
}

resource blob 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    isVersioningEnabled: true
    cors: {
      corsRules: [for origin in (settings.?uploadOrigins ?? []): {
        allowedOrigins: [origin]
        allowedMethods: ['PUT', 'OPTIONS']
        allowedHeaders: ['content-type', 'if-none-match', 'x-ms-blob-type', 'x-ms-version']
        exposedHeaders: ['etag', 'x-ms-version-id']
        maxAgeInSeconds: 300
      }]
    }
    deleteRetentionPolicy: { enabled: true, days: settings.softDeleteDays }
  }
}

resource input 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blob
  name: inputName
  properties: { publicAccess: 'None' }
}

resource snapshots 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blob
  name: snapshotName
  properties: { publicAccess: 'None' }
}

resource derived 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blob
  name: derivedName
  properties: { publicAccess: 'None' }
}

resource failed 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blob
  name: failedName
  properties: { publicAccess: 'None' }
}

resource retention 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    policy: {
      rules: [for spec in [
        { name: snapshotName, days: settings.snapshotRetentionDays }
        { name: derivedName, days: settings.derivedRetentionDays }
        { name: failedName, days: settings.failedRetentionDays }
      ]: {
        name: format('{0}-retention', spec.name)
        enabled: true
        type: 'Lifecycle'
        definition: {
          filters: { blobTypes: ['blockBlob'], prefixMatch: [format('{0}/', spec.name)] }
          actions: {
            baseBlob: { delete: { daysAfterModificationGreaterThan: spec.days } }
            version: { delete: { daysAfterCreationGreaterThan: spec.days } }
          }
        }
      }]
    }
  }
}

resource bus 'Microsoft.ServiceBus/namespaces@2024-01-01' = {
  name: settings.busName
  location: settings.location
  sku: settings.busSku
  properties: {
    minimumTlsVersion: '1.2'
    disableLocalAuth: true
    publicNetworkAccess: 'Enabled'
  }
}

resource busNetwork 'Microsoft.ServiceBus/namespaces/networkRuleSets@2024-01-01' = {
  parent: bus
  name: 'default'
  properties: {
    defaultAction: 'Deny'
    publicNetworkAccess: 'Enabled'
    trustedServiceAccessEnabled: true
  }
}

resource queues 'Microsoft.ServiceBus/namespaces/queues@2024-01-01' = [for name in queueNames: {
  parent: bus
  name: name
  properties: {
    lockDuration: 'PT1M'
    defaultMessageTimeToLive: settings.messageTtl
    deadLetteringOnMessageExpiration: true
    maxDeliveryCount: settings.maxDeliveryCount
    requiresDuplicateDetection: true
    duplicateDetectionHistoryTimeWindow: settings.duplicateWindow
  }
}]

resource topic 'Microsoft.EventGrid/systemTopics@2022-06-15' = {
  name: settings.topicName
  location: settings.location
  identity: { type: 'SystemAssigned' }
  properties: { source: storage.id, topicType: 'Microsoft.Storage.StorageAccounts' }
}

resource gridSender 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: queues[0]
  name: guid(queues[0].id, topic.id, senderRole)
  properties: {
    principalId: topic.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', senderRole)
  }
}

resource gridDeadLetter 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: failed
  name: guid(failed.id, topic.id, blobWriter)
  properties: {
    principalId: topic.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobWriter)
  }
}

resource events 'Microsoft.EventGrid/systemTopics/eventSubscriptions@2022-06-15' = {
  parent: topic
  name: 'input-blobs-only'
  properties: {
    eventDeliverySchema: 'EventGridSchema'
    filter: {
      includedEventTypes: ['Microsoft.Storage.BlobCreated', 'Microsoft.Storage.BlobDeleted']
      subjectBeginsWith: format('/blobServices/default/containers/{0}/blobs/', inputName)
      isSubjectCaseSensitive: true
    }
    deliveryWithResourceIdentity: {
      identity: { type: 'SystemAssigned' }
      destination: { endpointType: 'ServiceBusQueue', properties: { resourceId: queues[0].id } }
    }
    deadLetterWithResourceIdentity: {
      identity: { type: 'SystemAssigned' }
      deadLetterDestination: {
        endpointType: 'StorageBlob'
        properties: { resourceId: storage.id, blobContainerName: failedName }
      }
    }
    retryPolicy: {
      maxDeliveryAttempts: settings.eventMaxAttempts
      eventTimeToLiveInMinutes: settings.eventTtlMinutes
    }
  }
  dependsOn: [gridSender, gridDeadLetter, busNetwork]
}

resource uploadDelegator 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: storage
  name: guid(storage.id, settings.principals.api, 'blob-delegator')
  properties: {
    principalId: settings.principals.api
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'db58b8e5-c6ad-4a2a-8342-4190687cbf4a')
  }
}

module dataRoles './workload-roles.bicep' = {
  name: 'foundry-blob-workload-roles'
  params: {
    storageName: storage.name
    bindings: [
      { container: inputName, principalId: settings.principals.api, roleId: blobWriter }
      { container: inputName, principalId: settings.principals.processor, roleId: blobReader }
      { container: inputName, principalId: settings.principals.orchestrator, roleId: blobReader }
      { container: snapshotName, principalId: settings.principals.githubWorker, roleId: blobWriter }
      { container: snapshotName, principalId: settings.principals.processor, roleId: blobReader }
      { container: derivedName, principalId: settings.principals.processor, roleId: blobWriter }
      { container: derivedName, principalId: settings.principals.api, roleId: blobReader }
    ]
  }
  dependsOn: [input, snapshots, derived]
}

resource consumers 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (name, i) in queueNames: {
  scope: queues[i]
  name: guid(queues[i].id, settings.principals.orchestrator, receiverRole)
  properties: {
    principalId: settings.principals.orchestrator
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', receiverRole)
  }
}]

resource webhookSender 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: queues[1]
  name: guid(queues[1].id, settings.principals.webhook, senderRole)
  properties: {
    principalId: settings.principals.webhook
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', senderRole)
  }
}

resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-05-15' = {
  name: settings.cosmosName
  location: settings.location
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    consistencyPolicy: { defaultConsistencyLevel: 'Strong' }
    locations: [{ locationName: settings.location, failoverPriority: 0 }]
    publicNetworkAccess: 'Disabled'
    disableLocalAuth: true
  }
}

resource db 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-05-15' = {
  parent: cosmos
  name: 'foundry-operations'
  properties: { resource: { id: 'foundry-operations' } }
}

var records = ['sources', 'jobs', 'publication']
resource tables 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-05-15' = [for name in records: {
  parent: db
  name: name
  properties: {
    resource: {
      id: name
      partitionKey: { paths: ['/sourceKey'], kind: 'Hash' }
      defaultTtl: name == 'jobs' ? settings.jobTtlSeconds : -1
    }
    options: { throughput: settings.cosmosThroughputByContainer[name] }
  }
}]

resource cosmosRole 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-05-15' = [for binding in [
  { principal: settings.principals.orchestrator, role: '00000000-0000-0000-0000-000000000002' }
  { principal: settings.principals.api, role: '00000000-0000-0000-0000-000000000001' }
]: {
  parent: cosmos
  name: guid(cosmos.id, db.name, binding.principal, binding.role)
  properties: {
    principalId: binding.principal
    roleDefinitionId: resourceId('Microsoft.DocumentDB/databaseAccounts/sqlRoleDefinitions', cosmos.name, binding.role)
    scope: format('{0}/dbs/{1}', cosmos.id, db.name)
  }
  dependsOn: [tables]
}]
