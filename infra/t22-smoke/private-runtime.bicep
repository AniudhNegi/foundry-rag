targetScope = 'resourceGroup'

param runId string
param expiresUtc string
param appSubnetId string
param apiIdentityId string
param apiClientId string
param apiPrincipalId string
param workerIdentityId string
param workerClientId string
param workerPrincipalId string
param inputStorageName string
param searchName string
param cosmosEndpoint string
param serviceBusName string
param foundryName string
param entraApiClientId string
param entraBrowserClientId string
param seedSubjectId string
param allowVnetBrowser bool = false

var prefix = 'fdrt22-${runId}'
var region = 'uksouth'
var tags = { purpose: 'foundry-rag-synthetic-t22', smokeRun: runId, expiresUtc: expiresUtc }
var image = 'ghcr.io/aniudhnegi/foundry-rag-t22-smoke-0553a55@sha256:1f4c5dac92f48335e4cc4b6a34a72d251dad7443ee377a7e9df64ee7cbaae974'
var tenant = subscription().tenantId
var sharedSettings = [
  { name: 'FOUNDRY_BLOB_ENDPOINT', value: 'https://${inputStorageName}.blob.${environment().suffixes.storage}' }
  { name: 'FOUNDRY_COSMOS_ENDPOINT', value: cosmosEndpoint }
  { name: 'FOUNDRY_SEARCH_ENDPOINT', value: 'https://${searchName}.search.windows.net' }
  { name: 'FOUNDRY_SEARCH_INDEX', value: 'synthetic-t22' }
  { name: 'FOUNDRY_OPENAI_ENDPOINT', value: 'https://${toLower(foundryName)}.openai.azure.com' }
  { name: 'FOUNDRY_EMBEDDING_DEPLOYMENT', value: 'foundry-rag-embedding-dev' }
  { name: 'FOUNDRY_ANSWER_DEPLOYMENT', value: 'foundry-rag-answer-dev' }
  { name: 'FOUNDRY_EMBEDDING_DIMENSIONS', value: '1536' }
  { name: 'FOUNDRY_EMBEDDING_VERSION', value: 'text-embedding-3-small' }
  { name: 'FOUNDRY_INPUT_ENROLLMENTS', value: string([
    { tenant: tenant, collection: 'synthetic-t22', prefix: 'synthetic-t22/', policy: 'synthetic-t22' }
  ]) }
]

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = {
  name: foundryName
}
var inferenceRole = '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
resource inference 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for item in [
  { id: apiIdentityId, principal: apiPrincipalId }
  { id: workerIdentityId, principal: workerPrincipalId }
]: {
  name: guid(foundry.id, item.id, inferenceRole)
  scope: foundry
  properties: {
    principalId: item.principal
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', inferenceRole)
  }
}]

resource appsEnv 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: prefix
  location: region
  tags: tags
  properties: {
    workloadProfiles: [{ name: 'Consumption', workloadProfileType: 'Consumption' }]
    vnetConfiguration: { internal: true, infrastructureSubnetId: appSubnetId }
    appLogsConfiguration: { destination: 'azure-monitor' }
  }
}

resource api 'Microsoft.App/containerApps@2025-01-01' = {
  name: '${prefix}-api'
  location: region
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${apiIdentityId}': {} }
  }
  properties: {
    environmentId: appsEnv.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        // The managed environment remains internal. This only expands ingress
        // from this environment to clients that can reach its private VNet IP.
        external: allowVnetBrowser
        allowInsecure: false
        targetPort: 8000
        transport: 'http'
        traffic: [{ latestRevision: true, weight: 100 }]
      }
    }
    template: {
      scale: { minReplicas: 1, maxReplicas: 1 }
      containers: [{
        name: 'api'
        image: image
        command: ['python', '-c']
        args: [loadTextContent('./protected-runtime.py')]
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
        env: concat(sharedSettings, [
          { name: 'AZURE_CLIENT_ID', value: apiClientId }
          { name: 'ENTRA_TENANT_ID', value: tenant }
          { name: 'ENTRA_API_CLIENT_ID', value: entraApiClientId }
          { name: 'ENTRA_ALLOWED_CLIENT_IDS', value: entraBrowserClientId }
          { name: 'FOUNDRY_PRIVATE_PDF_UPLOAD', value: '1' }
        ])
      }]
    }
  }
  dependsOn: [inference]
}

resource worker 'Microsoft.App/containerApps@2025-01-01' = {
  name: '${prefix}-worker'
  location: region
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${workerIdentityId}': {} }
  }
  properties: {
    environmentId: appsEnv.id
    workloadProfileName: 'Consumption'
    configuration: { activeRevisionsMode: 'Single' }
    template: {
      scale: { minReplicas: 1, maxReplicas: 1 }
      containers: [{
        name: 'worker'
        image: image
        args: ['worker', 'consume']
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
        env: concat(sharedSettings, [
          { name: 'AZURE_CLIENT_ID', value: workerClientId }
          { name: 'FOUNDRY_SERVICEBUS_NAMESPACE', value: '${serviceBusName}.servicebus.windows.net' }
          { name: 'FOUNDRY_PIPELINE_VERSION', value: 'synthetic-t22-v1' }
          { name: 'FOUNDRY_PROCESS_PRIVATE_PDF', value: '1' }
        ])
      }]
    }
  }
  dependsOn: [inference]
}

// Explicit manual start is required. It never runs as part of deployment.
resource bootstrap 'Microsoft.App/jobs@2025-01-01' = {
  name: '${prefix}-bootstrap'
  location: region
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${workerIdentityId}': {} }
  }
  properties: {
    environmentId: appsEnv.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 120
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
    }
    template: {
      containers: [{
        name: 'synthetic-bootstrap'
        image: image
        command: ['python', '-c']
        args: [loadTextContent('./seed-synthetic.py'), '--execute']
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
        env: concat(sharedSettings, [
          { name: 'AZURE_CLIENT_ID', value: workerClientId }
          { name: 'SMOKE_RUN_ID', value: runId }
          { name: 'SMOKE_SUBJECT_ID', value: seedSubjectId }
          { name: 'ENTRA_TENANT_ID', value: tenant }
        ])
      }]
    }
  }
}

output apiHost string = api.properties.configuration!.ingress!.fqdn!
output internalEnvironmentIp string = appsEnv.properties.staticIp!
