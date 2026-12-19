targetScope = 'resourceGroup'

@description('Keep false until a scoped independent teardown run has been verified.')
param deployApproved bool = false

@description('Enable one fixed-volume dummy-only transfer instead of the tiny probe.')
param bulkTransfer bool = false
@minLength(8)
@maxLength(16)
param suffix string
@description('UTC expiry for the exact disposable test stack.')
param expiresUtc string
@description('Operator-pinned identity of the GitHub sender, not a resource writer.')
param senderPrincipalId string
@description('Digest-pinned Microsoft .NET SDK image.')
param sdkImage string
@minLength(40)
@maxLength(40)
param sourceCommit string
param projectSha string
param lockSha string
param programSha string

var loc = 'uksouth'
var name = 'fdrt39r-${suffix}'
var tags = {purpose: 'foundry-rag-t39-relay-proof', smokeRun: suffix, expiresUtc: expiresUtc}

resource relay 'Microsoft.Relay/namespaces@2024-01-01' = if (deployApproved) {
  name: name
  location: loc
  tags: tags
  sku: {name: 'Standard', tier: 'Standard'}
  properties: {}
}

resource connection 'Microsoft.Relay/namespaces/hybridConnections@2024-01-01' = if (deployApproved) {
  parent: relay
  name: 'synthetic'
  properties: {requiresClientAuthorization: true}
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = if (deployApproved) {
  name: '${name}-listen'
  location: loc
  tags: tags
}

resource senderRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployApproved) {
  name: guid(connection.id, senderPrincipalId, 'relay-send')
  scope: connection
  properties: {
    principalId: senderPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '26baccc8-eea7-41f1-98f4-1762cc7f685d')
  }
}

resource listenerRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployApproved) {
  name: guid(connection.id, identity.id, 'relay-listen')
  scope: connection
  properties: {
    principalId: identity!.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '26e0b698-aa6d-4085-9386-aadae190014d')
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = if (deployApproved) {
  name: name
  location: loc
  tags: tags
  properties: {
    addressSpace: {addressPrefixes: ['10.89.24.0/24']}
    subnets: [{
      name: 'jobs'
      properties: {
        addressPrefix: '10.89.24.0/26'
        delegations: [{name: 'containerapps', properties: {serviceName: 'Microsoft.App/environments'}}]
      }
    }]
  }
}

resource environment 'Microsoft.App/managedEnvironments@2025-01-01' = if (deployApproved) {
  name: name
  location: loc
  tags: tags
  properties: {
    infrastructureResourceGroup: '${name}-infra'
    workloadProfiles: [{name: 'Consumption', workloadProfileType: 'Consumption'}]
    vnetConfiguration: {
      internal: true
      infrastructureSubnetId: '${vnet.id}/subnets/jobs'
    }
  }
}

var listenerBoot = '''
set -eu
umask 077
cd "$(mktemp -d)"
case "$PROBE_COMMIT" in *[!0-9a-f]*|'') exit 2;; esac
test "${#PROBE_COMMIT}" -eq 40
base="https://raw.githubusercontent.com/AniudhNegi/foundry-rag/$PROBE_COMMIT/tools/t39-relay-probe"
for f in Program.cs RelayProbe.csproj packages.lock.json; do
  curl --fail --silent --show-error --max-time 30 "$base/$f" -o "$f"
done
printf '%s  %s\n' "$PROGRAM_SHA" Program.cs "$PROJECT_SHA" RelayProbe.csproj "$LOCK_SHA" packages.lock.json | sha256sum --check --strict
dotnet restore RelayProbe.csproj --locked-mode
case "$PROBE_MODE" in listen|listen-bulk) ;; *) exit 2 ;; esac
dotnet run --project RelayProbe.csproj --no-restore -- "$PROBE_MODE" "$RELAY_ADDRESS" "$RELAY_LISTENER_ID"
'''

resource job 'Microsoft.App/jobs@2024-03-01' = if (deployApproved) {
  name: name
  location: loc
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {'${identity.id}': {}}
  }
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaRetryLimit: 0
      replicaTimeout: 600
      manualTriggerConfig: {parallelism: 1, replicaCompletionCount: 1}
    }
    template: {
      containers: [{
        name: 'synthetic-listener'
        image: sdkImage
        command: ['/bin/bash', '-c']
        args: [listenerBoot]
        env: [
          {name: 'PROBE_COMMIT', value: sourceCommit}
          {name: 'PROBE_MODE', value: bulkTransfer ? 'listen-bulk' : 'listen'}
          {name: 'PROGRAM_SHA', value: programSha}
          {name: 'PROJECT_SHA', value: projectSha}
          {name: 'LOCK_SHA', value: lockSha}
          {name: 'RELAY_ADDRESS', value: 'sb://${name}.servicebus.windows.net/synthetic'}
          {name: 'RELAY_LISTENER_ID', value: identity!.properties.clientId}
          {name: 'DOTNET_CLI_TELEMETRY_OPTOUT', value: '1'}
        ]
        resources: {cpu: json('1.0'), memory: '2Gi'}
      }]
    }
  }
}

output resourceIds array = deployApproved ? [
  relay.id
  connection.id
  identity.id
  senderRole.id
  listenerRole.id
  vnet.id
  environment.id
  job.id
] : []
