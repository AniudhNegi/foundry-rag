targetScope = 'resourceGroup'

param deployApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string
param foundryName string
@allowed(['pdf', 'pdf,txt', 'pdf,txt,wav', 'pdf,txt,wav,png', 'pdf,txt,wav,png,mp4'])
@description('Default PDF-only. Enable reviewed T41 UTF-8 Blob path explicitly and match both API and worker.')
param privateBlobFormats string = 'pdf'
@description('Separate exact provider/access readiness proof required; no media provider created here.')
param privateProvidersVerified bool = false
param recoveryEnabled bool = false
param stagingAccessVerified bool = false
param speechEndpoint string = ''
param speechProviderVersion string = ''
param ocrEndpoint string = ''
param visionDeployment string = ''
param visionProviderVersion string = ''
param videoIndexerResourceId string = ''
param videoIndexerAccountId string = ''
param videoIndexerLocation string = ''
param videoIndexerProviderVersion string = ''
var mediaReady = (!startsWith(runId, 'c41f') || (privateBlobFormats == 'pdf,txt,wav,png' && empty(videoIndexerResourceId) && empty(videoIndexerAccountId) && empty(videoIndexerLocation) && empty(videoIndexerProviderVersion))) && (!contains(privateBlobFormats, 'wav') || (privateProvidersVerified && !empty(speechEndpoint) && !empty(speechProviderVersion))) && (!contains(privateBlobFormats, 'png') || (!empty(ocrEndpoint) && !empty(visionDeployment) && !empty(visionProviderVersion))) && (!contains(privateBlobFormats, 'mp4') || (!empty(videoIndexerResourceId) && !empty(videoIndexerAccountId) && !empty(videoIndexerLocation) && videoIndexerProviderVersion == 'arm-2025-04-01'))
var startable = deployApproved && mediaReady && (!recoveryEnabled || stagingAccessVerified)
var pipelineVersion = privateBlobFormats == 'pdf' ? 'synthetic-t40-v1' : privateBlobFormats == 'pdf,txt' ? 'synthetic-t41-text-v1' : 'synthetic-t41-media-v1'

var prefix = 'fdrt40-${runId}'
var suffix = environment().suffixes.storage
var tenant = subscription().tenantId
var hostStorage = 'fdrt40fn${runId}'
var tags = { purpose: 'foundry-rag-synthetic-t40', smokeRun: runId, expiresUtc: expiresUtc }

resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: prefix }
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-worker' }

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = if (startable) {
  name: '${prefix}-fn'
  location: 'uksouth'
  tags: tags
  kind: 'linux'
  sku: { name: 'FC1', tier: 'FlexConsumption' }
  properties: { reserved: true }
}

resource durable 'Microsoft.Web/sites@2024-04-01' = if (startable) {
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
      appSettings: concat([
        { name: 'AZURE_CLIENT_ID', value: worker.properties.clientId }
        { name: 'AzureWebJobsStorage__accountName', value: hostStorage }
        // Explicit identity-based host endpoints let Flex trigger scaling resolve
        // all three private services without relying on account-name inference.
        { name: 'AzureWebJobsStorage__blobServiceUri', value: 'https://${hostStorage}.blob.${suffix}' }
        { name: 'AzureWebJobsStorage__queueServiceUri', value: 'https://${hostStorage}.queue.${suffix}' }
        { name: 'AzureWebJobsStorage__tableServiceUri', value: 'https://${hostStorage}.table.${suffix}' }
        { name: 'AzureWebJobsStorage__credential', value: 'managedidentity' }
        { name: 'AzureWebJobsStorage__clientId', value: worker.properties.clientId }
        { name: 'AzureFunctionsJobHost__extensions__durableTask__hubName', value: 'FoundryT40${runId}' }
        { name: 'FoundryServiceBus__fullyQualifiedNamespace', value: '${prefix}.servicebus.windows.net' }
        { name: 'FoundryServiceBus__credential', value: 'managedidentity' }
        { name: 'FoundryServiceBus__clientId', value: worker.properties.clientId }
        { name: 'FOUNDRY_T23_DURABLE_WORKER', value: '1' }
        { name: 'FOUNDRY_CHECKPOINT_PRIVATE_PDF', value: '1' }
        { name: 'FOUNDRY_T41_PRIVATE_BLOB_FORMATS', value: privateBlobFormats }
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
        { name: 'FOUNDRY_PIPELINE_VERSION', value: pipelineVersion }
        { name: 'FOUNDRY_INPUT_ENROLLMENTS', value: string([
          { tenant: tenant, collection: 'synthetic-t22', prefix: 'synthetic-t22/', policy: 'synthetic-t22' }
        ]) }
      ], contains(privateBlobFormats, 'wav') ? [
        { name: 'FOUNDRY_SPEECH_ENDPOINT', value: speechEndpoint }
        { name: 'FOUNDRY_SPEECH_PROVIDER_VERSION', value: speechProviderVersion }
      ] : [], contains(privateBlobFormats, 'png') ? [
        { name: 'FOUNDRY_OCR_ENDPOINT', value: ocrEndpoint }
        { name: 'FOUNDRY_VISION_DEPLOYMENT', value: visionDeployment }
        { name: 'FOUNDRY_VISION_PROVIDER_VERSION', value: visionProviderVersion }
      ] : [], contains(privateBlobFormats, 'mp4') ? [
        { name: 'FOUNDRY_VIDEO_INDEXER_RESOURCE_ID', value: videoIndexerResourceId }
        { name: 'FOUNDRY_VIDEO_INDEXER_ACCOUNT_ID', value: videoIndexerAccountId }
        { name: 'FOUNDRY_VIDEO_INDEXER_LOCATION', value: videoIndexerLocation }
        { name: 'FOUNDRY_VIDEO_INDEXER_PROVIDER_VERSION', value: videoIndexerProviderVersion }
      ] : [], recoveryEnabled ? [
        { name: 'FOUNDRY_T24_FAILURES', value: '1' }
        { name: 'FOUNDRY_T25_RECONCILE', value: '1' }
        { name: 'FoundryDeadLetters__blobServiceUri', value: 'https://fdrt40${runId}.blob.${suffix}' }
        { name: 'FoundryDeadLetters__queueServiceUri', value: 'https://fdrt40${runId}.queue.${suffix}' }
        { name: 'FoundryDeadLetters__credential', value: 'managedidentity' }
        { name: 'FoundryDeadLetters__clientId', value: worker.properties.clientId }
      ] : [])
    }
  }
}

resource disableScmCredentials 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-04-01' = if (startable) {
  parent: durable
  name: 'scm'
  properties: { allow: false }
}
resource disableFtpCredentials 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-04-01' = if (startable) {
  parent: durable
  name: 'ftp'
  properties: { allow: false }
}

// Inbound private SCM and app share one sites private endpoint. Public access
// and password publishing remain disabled; the deployer uses Entra.
resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = if (startable) {
  name: '${prefix}-func-scm'
  location: 'uksouth'
  tags: tags
  properties: {
    subnet: { id: '${network.id}/subnets/private-services' }
    privateLinkServiceConnections: [{
      name: 'sites'
      properties: { privateLinkServiceId: durable.id, groupIds: ['sites'] }
    }]
  }
}
resource webDns 'Microsoft.Network/privateDnsZones@2020-06-01' = if (startable) {
  name: 'privatelink.azurewebsites.net'
  location: 'global'
  tags: tags
}
resource webDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = if (startable) {
  parent: webDns
  name: prefix
  location: 'global'
  tags: tags
  properties: { virtualNetwork: { id: network.id }, registrationEnabled: false }
}
resource endpointDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = if (startable) {
  parent: endpoint
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [{ name: 'sites', properties: { privateDnsZoneId: webDns.id } }]
  }
}
resource writer 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-writer' }
resource publishRole 'Microsoft.Authorization/roleDefinitions@2022-04-01' = if (startable) {
  name: guid(resourceGroup().id, 't40-scm-submit')
  properties: {
    roleName: '${prefix} SCM package submit'
    type: 'CustomRole'
    assignableScopes: [resourceGroup().id]
    permissions: [{ actions: ['Microsoft.Web/sites/publish/action'], notActions: [], dataActions: [], notDataActions: [] }]
  }
}
resource publishAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (startable) {
  scope: durable
  name: guid(durable.id, writer.id, 't40-scm-submit')
  properties: {
    principalId: writer.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: publishRole.id
  }
}
