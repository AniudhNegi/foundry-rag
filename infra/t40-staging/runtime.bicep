targetScope = 'resourceGroup'

param deployApproved bool = false
@description('The offline caller must verify the exact protected scanner/publisher receipt before setting this.')
param privateImagesVerified bool = false
@minLength(8)
@maxLength(12)
param runId string
param expiresUtc string
param foundryName string
@allowed(['pdf', 'pdf,txt', 'pdf,txt,wav', 'pdf,txt,wav,png', 'pdf,txt,wav,png,mp4'])
@description('Default PDF-only. Enable reviewed T41 UTF-8 Blob path explicitly and match both API and worker.')
param privateBlobFormats string = 'pdf'
@description('Must be independently verified for the exact selected media profile.')
param privateProvidersVerified bool = false
param recoveryEnabled bool = false
param githubEnabled bool = false
param stagingAccessVerified bool = false
param githubAppId string = ''
param githubAppPemRef string = ''
@description('Exact owner-reviewed synthetic repository metadata; not an App credential.')
param githubFixturePin string = ''
param githubFixturePinSha256 string = ''
var pipelineVersion = privateBlobFormats == 'pdf' ? 'synthetic-t40-v1' : privateBlobFormats == 'pdf,txt' ? 'synthetic-t41-text-v1' : 'synthetic-t41-media-v1'
param entraApiClientId string
param entraTestClientId string
param seedSubjectId string
@secure()
param rerankerToken string
@minLength(71)
@maxLength(71)
param apiDigest string
@minLength(71)
@maxLength(71)
param rerankerDigest string
@minLength(71)
@maxLength(71)
param workerDigest string

var startable = deployApproved && (!startsWith(runId, 'c41f') || privateBlobFormats == 'pdf,txt,wav,png') && privateImagesVerified && startsWith(apiDigest, 'sha256:') && startsWith(rerankerDigest, 'sha256:') && startsWith(workerDigest, 'sha256:') && (!contains(privateBlobFormats, 'wav') || privateProvidersVerified) && ((!recoveryEnabled && !githubEnabled) || stagingAccessVerified) && (!githubEnabled || (!empty(githubAppId) && !empty(githubAppPemRef) && !empty(githubFixturePin) && length(githubFixturePinSha256) == 64))
var prefix = 'fdrt40-${runId}'
var imageHost = 'fdrt40${runId}.azurecr.io'
var tenant = subscription().tenantId
var tags = { purpose: 'foundry-rag-synthetic-t40', smokeRun: runId, expiresUtc: expiresUtc }

// The publisher owns creation of this one private environment; never create a second one here.
resource apps 'Microsoft.App/managedEnvironments@2025-01-01' existing = { name: prefix }
resource apiIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-api' }
resource dataWorkerIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-worker' }
resource registryReader 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-reader' }

var imagePull = [{ server: imageHost, identity: registryReader.id }]
var rankerSecret = [{ name: 'reranker-token', value: rerankerToken }]
var baseEnv = [
  { name: 'FOUNDRY_BLOB_ENDPOINT', value: 'https://fdrt40${runId}.blob.${environment().suffixes.storage}' }
  { name: 'FOUNDRY_COSMOS_ENDPOINT', value: 'https://${prefix}.documents.azure.com' }
  { name: 'FOUNDRY_SEARCH_ENDPOINT', value: 'https://${prefix}.search.windows.net' }
  { name: 'FOUNDRY_SEARCH_INDEX', value: 'synthetic-t22' }
  { name: 'FOUNDRY_EMBEDDING_DIMENSIONS', value: '1536' }
]

resource reranker 'Microsoft.App/containerApps@2025-01-01' = if (startable) {
  name: '${prefix}-reranker'
  location: 'uksouth'
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${registryReader.id}': {} } }
  properties: {
    environmentId: apps.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      registries: imagePull
      secrets: rankerSecret
      ingress: { external: false, allowInsecure: false, targetPort: 8001, transport: 'http' }
    }
    template: {
      scale: { minReplicas: 1, maxReplicas: 1 }
      containers: [{
        name: 'reranker'
        image: '${imageHost}/foundry-reranker@${rerankerDigest}'
        resources: { cpu: json('0.5'), memory: '1Gi' }
        env: [{ name: 'FOUNDRY_RERANK_TOKEN', secretRef: 'reranker-token' }]
        probes: [{ type: 'Readiness', httpGet: { path: '/healthz', port: 8001 } }]
      }]
    }
  }
}

resource api 'Microsoft.App/containerApps@2025-01-01' = if (startable) {
  name: '${prefix}-api'
  location: 'uksouth'
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${registryReader.id}': {}, '${apiIdentity.id}': {} }
  }
  properties: {
    environmentId: apps.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      registries: imagePull
      secrets: rankerSecret
      ingress: { external: false, allowInsecure: false, targetPort: 8000, transport: 'http' }
    }
    template: {
      scale: { minReplicas: 1, maxReplicas: 1 }
      containers: [{
        name: 'api'
        image: '${imageHost}/foundry-api@${apiDigest}'
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
        env: concat(baseEnv, [
          { name: 'AZURE_CLIENT_ID', value: apiIdentity.properties.clientId }
          { name: 'ENTRA_TENANT_ID', value: tenant }
          { name: 'ENTRA_API_CLIENT_ID', value: entraApiClientId }
          { name: 'ENTRA_ALLOWED_CLIENT_IDS', value: entraTestClientId }
          { name: 'FOUNDRY_PRIVATE_PDF_UPLOAD', value: '1' }
          { name: 'FOUNDRY_T41_PRIVATE_BLOB_FORMATS', value: privateBlobFormats }
          { name: 'FOUNDRY_PIPELINE_VERSION', value: pipelineVersion }
          { name: 'FOUNDRY_STAGE_OPERATION_LOGS', value: '1' }
          { name: 'FOUNDRY_T42_QUERY_RUN', value: startsWith(runId, 'c41') ? runId : '' }
          { name: 'FOUNDRY_OPENAI_ENDPOINT', value: 'https://${toLower(foundryName)}.openai.azure.com' }
          { name: 'FOUNDRY_EMBEDDING_DEPLOYMENT', value: 'foundry-rag-embedding-dev' }
          { name: 'FOUNDRY_ANSWER_DEPLOYMENT', value: 'foundry-rag-answer-dev' }
          { name: 'FOUNDRY_EMBEDDING_VERSION', value: 'text-embedding-3-small' }
          { name: 'FOUNDRY_INPUT_ENROLLMENTS', value: string([
            { tenant: tenant, collection: 'synthetic-t22', prefix: 'synthetic-t22/', policy: 'synthetic-t22' }
          ]) }
          { name: 'FOUNDRY_RERANK_ORIGIN', value: 'https://${reranker!.properties.configuration!.ingress!.fqdn!}' }
          { name: 'FOUNDRY_RERANK_TOKEN', secretRef: 'reranker-token' }
        ], recoveryEnabled ? [
          { name: 'FOUNDRY_T24_FAILURES', value: '1' }
        ] : [], githubEnabled ? [
          { name: 'FOUNDRY_T27_SNAPSHOTS', value: '1' }
          { name: 'FOUNDRY_GITHUB_APP_ID', value: githubAppId }
          { name: 'FOUNDRY_GITHUB_APP_PEM_REF', value: githubAppPemRef }
        ] : [])
      }]
    }
  }
}

// Use the verified worker image for fixture bootstrap, never its default queue consumer.
resource bootstrap 'Microsoft.App/jobs@2025-01-01' = if (startable) {
  name: '${prefix}-bootstrap'
  location: 'uksouth'
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${registryReader.id}': {}, '${dataWorkerIdentity.id}': {} }
  }
  properties: {
    environmentId: apps.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 120
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      registries: imagePull
    }
    template: {
      containers: [{
        name: 'synthetic-bootstrap'
        image: '${imageHost}/foundry-worker@${workerDigest}'
        command: ['python3', '-c']
        args: [loadTextContent('../t22-smoke/seed-synthetic.py'), '--execute']
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
        env: concat(baseEnv, [
          { name: 'PYTHONPATH', value: '/app/foundry-t22.pyz:/opt/deps' }
          { name: 'AZURE_CLIENT_ID', value: dataWorkerIdentity.properties.clientId }
          { name: 'SMOKE_RUN_ID', value: runId }
          { name: 'SMOKE_STAGE', value: 't40' }
          { name: 'SMOKE_SUBJECT_ID', value: seedSubjectId }
          { name: 'ENTRA_TENANT_ID', value: tenant }
        ], recoveryEnabled ? [
          { name: 'SMOKE_T41_RECOVERY_ENABLED', value: '1' }
        ] : [], githubEnabled ? [
          { name: 'SMOKE_T41_GITHUB_APP_ID', value: githubAppId }
          { name: 'SMOKE_T41_GITHUB_PIN', value: githubFixturePin }
          { name: 'SMOKE_T41_GITHUB_PIN_SHA256', value: githubFixturePinSha256 }
        ] : [])
      }]
    }
  }
}
