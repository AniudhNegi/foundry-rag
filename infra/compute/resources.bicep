targetScope = 'resourceGroup'

param location string
param namePrefix string
param registryName string
param storageName string
param vaultName string
param registrySku string
param storageSku string
param vaultSku string
param functionPlanSku object
param functionRuntime object
param functionScale object
param network object
param workloads array
param job object

var roleRoot = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')
var hostStorageRoles = [
  'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
  '974c5e8b-45b9-4653-ba55-5f855dd0fb88'
  '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
]

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: registryName
  location: location
  sku: { name: registrySku }
  properties: {
    adminUserEnabled: false
    publicNetworkAccess: 'Disabled'
  }
}

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: vaultName
  location: location
  properties: {
    tenantId: tenant().tenantId
    sku: { family: 'A', name: vaultSku }
    enableRbacAuthorization: true
    enablePurgeProtection: true
    publicNetworkAccess: 'Disabled'
  }
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  kind: 'StorageV2'
  sku: { name: storageSku }
  properties: {
    supportsHttpsTrafficOnly: true
    minimumTlsVersion: 'TLS1_2'
    allowSharedKeyAccess: false
    allowBlobPublicAccess: false
    publicNetworkAccess: 'Disabled'
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource deploymentPackages 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: 'function-packages'
  properties: { publicAccess: 'None' }
}

resource containerEnvironment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: format('{0}-cae', namePrefix)
  location: location
  properties: {
    vnetConfiguration: {
      internal: true
      infrastructureSubnetId: network.containerAppsSubnetId
    }
    workloadProfiles: network.workloadProfiles
  }
}

resource identities 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = [for workload in workloads: {
  name: format('{0}-{1}-id', namePrefix, workload.name)
  location: location
}]

resource pull 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (workload, i) in workloads: {
  name: guid(registry.id, identities[i].id, roleRoot)
  scope: registry
  properties: {
    principalId: identities[i].properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roleRoot
  }
}]

resource apps 'Microsoft.App/containerApps@2024-03-01' = [for (workload, i) in workloads: {
  name: format('{0}-{1}', namePrefix, workload.name)
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identities[i].id}': {} }
  }
  properties: {
    managedEnvironmentId: containerEnvironment.id
    workloadProfileName: workload.profile
    configuration: {
      ingress: {
        external: false
        allowInsecure: false
        targetPort: workload.port
        transport: 'auto'
      }
      registries: [{
        server: registry.properties.loginServer
        identity: identities[i].id
      }]
    }
    template: {
      containers: [{
        name: workload.name
        image: workload.image
        resources: workload.resources
        env: [{ name: 'AZURE_CLIENT_ID', value: identities[i].properties.clientId }]
      }]
      scale: workload.scale
    }
  }
  dependsOn: [pull]
}]

resource jobIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: format('{0}-job-id', namePrefix)
  location: location
}

resource jobPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, jobIdentity.id, roleRoot)
  scope: registry
  properties: {
    principalId: jobIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roleRoot
  }
}

resource processingJob 'Microsoft.App/jobs@2024-03-01' = {
  name: format('{0}-process', namePrefix)
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${jobIdentity.id}': {} }
  }
  properties: {
    environmentId: containerEnvironment.id
    workloadProfileName: job.profile
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: job.timeoutSeconds
      replicaRetryLimit: job.retryLimit
      manualTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
      }
      registries: [{ server: registry.properties.loginServer, identity: jobIdentity.id }]
    }
    template: {
      containers: [{
        name: 'processing'
        image: job.image
        resources: job.resources
        env: [{ name: 'AZURE_CLIENT_ID', value: jobIdentity.properties.clientId }]
      }]
    }
  }
  dependsOn: [jobPull]
}

resource functionIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: format('{0}-func-id', namePrefix)
  location: location
}

resource hostRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for id in hostStorageRoles: {
  name: guid(storage.id, functionIdentity.id, id)
  scope: storage
  properties: {
    principalId: functionIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', id)
  }
}]

resource functionPlan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: format('{0}-functions-plan', namePrefix)
  location: location
  kind: 'linux'
  sku: functionPlanSku
  properties: { reserved: true }
}

resource orchestration 'Microsoft.Web/sites@2024-04-01' = {
  name: format('{0}-orchestrate', namePrefix)
  location: location
  kind: 'functionapp,linux'
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${functionIdentity.id}': {} }
  }
  properties: {
    serverFarmId: functionPlan.id
    httpsOnly: true
    publicNetworkAccess: 'Disabled'
    virtualNetworkSubnetId: network.functionsSubnetId
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: uri(storage.properties.primaryEndpoints.blob, deploymentPackages.name)
          authentication: {
            type: 'UserAssignedIdentity'
            userAssignedIdentityResourceId: functionIdentity.id
          }
        }
      }
      runtime: functionRuntime
      scaleAndConcurrency: functionScale
    }
    siteConfig: {
      minTlsVersion: '1.2'
      ftpsState: 'Disabled'
      appSettings: [
        { name: 'AzureWebJobsStorage__accountName', value: storage.name }
        { name: 'AzureWebJobsStorage__credential', value: 'managedidentity' }
        { name: 'AzureWebJobsStorage__clientId', value: functionIdentity.properties.clientId }
        { name: 'DURABLE_TASK_HUB', value: network.taskHub }
      ]
    }
  }
  dependsOn: [hostRole]
}
