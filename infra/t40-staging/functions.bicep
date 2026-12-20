targetScope = 'resourceGroup'

param deployApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string
param foundryName string

var prefix = 'fdrt40-${runId}'
var suffix = environment().suffixes.storage
var tenant = subscription().tenantId
var hostStorage = 'fdrt40fn${runId}'
var tags = { purpose: 'foundry-rag-synthetic-t40', smokeRun: runId, expiresUtc: expiresUtc }

resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: prefix }
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-worker' }

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = if (deployApproved) {
  name: '${prefix}-fn'
  location: 'uksouth'
  tags: tags
  kind: 'linux'
  sku: { name: 'FC1', tier: 'FlexConsumption' }
  properties: { reserved: true }
}

resource durable 'Microsoft.Web/sites@2024-04-01' = if (deployApproved) {
  name: '${prefix}-fn'
  location: 'uksouth'
  tags: tags
  kind: 'functionapp,linux'
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${worker.id}': {} } }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    publicNetworkAccess: 'Disabled'
    virtualNetworkSubnetId: '${network.id}/subnets/functions'
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: 'https://${hostStorage}.blob.${suffix}/function-packages'
          authentication: {
            type: 'UserAssignedIdentity'
            userAssignedIdentityResourceId: worker.id
          }
        }
      }
      runtime: { name: 'python', version: '3.12' }
      // No always-ready allocation. One fixed broker session limits starter
      // concurrency even if the platform creates more than one host instance.
      scaleAndConcurrency: { maximumInstanceCount: 40, instanceMemoryMB: 2048 }
    }
    siteConfig: {
      minTlsVersion: '1.2'
      scmMinTlsVersion: '1.2'
      ftpsState: 'Disabled'
      appSettings: [
        { name: 'AZURE_CLIENT_ID', value: worker.properties.clientId }
        { name: 'AzureWebJobsStorage__accountName', value: hostStorage }
        { name: 'AzureWebJobsStorage__credential', value: 'managedidentity' }
        { name: 'AzureWebJobsStorage__clientId', value: worker.properties.clientId }
        { name: 'AzureFunctionsJobHost__extensions__durableTask__hubName', value: 'FoundryT40${runId}' }
        { name: 'FoundryServiceBus__fullyQualifiedNamespace', value: '${prefix}.servicebus.windows.net' }
        { name: 'FoundryServiceBus__credential', value: 'managedidentity' }
        { name: 'FoundryServiceBus__clientId', value: worker.properties.clientId }
        { name: 'FOUNDRY_T23_DURABLE_WORKER', value: '1' }
        { name: 'FOUNDRY_CHECKPOINT_PRIVATE_PDF', value: '1' }
        { name: 'FOUNDRY_T40_QUEUE_SESSIONS', value: '1' }
        { name: 'FOUNDRY_STAGE_OPERATION_LOGS', value: '1' }
        { name: 'FOUNDRY_BLOB_ENDPOINT', value: 'https://fdrt40${runId}.blob.${suffix}' }
        { name: 'FOUNDRY_COSMOS_ENDPOINT', value: 'https://${prefix}.documents.azure.com' }
        { name: 'FOUNDRY_SEARCH_ENDPOINT', value: 'https://${prefix}.search.windows.net' }
        { name: 'FOUNDRY_SEARCH_INDEX', value: 'synthetic-t22' }
        { name: 'FOUNDRY_OPENAI_ENDPOINT', value: 'https://${toLower(foundryName)}.openai.azure.com' }
        { name: 'FOUNDRY_EMBEDDING_DEPLOYMENT', value: 'foundry-rag-embedding-dev' }
        { name: 'FOUNDRY_ANSWER_DEPLOYMENT', value: 'foundry-rag-answer-dev' }
        { name: 'FOUNDRY_EMBEDDING_DIMENSIONS', value: '1536' }
        { name: 'FOUNDRY_EMBEDDING_VERSION', value: 'text-embedding-3-small' }
        { name: 'FOUNDRY_PIPELINE_VERSION', value: 'synthetic-t40-v1' }
        { name: 'FOUNDRY_INPUT_ENROLLMENTS', value: string([
          { tenant: tenant, collection: 'synthetic-t22', prefix: 'synthetic-t22/', policy: 'synthetic-t22' }
        ]) }
      ]
    }
  }
}

resource disableScmCredentials 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-04-01' = if (deployApproved) {
  parent: durable
  name: 'scm'
  properties: { allow: false }
}
resource disableFtpCredentials 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-04-01' = if (deployApproved) {
  parent: durable
  name: 'ftp'
  properties: { allow: false }
}
