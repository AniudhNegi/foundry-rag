targetScope = 'resourceGroup'

@description('Enable only after the exact run manifest is approved and independent teardown is armed.')
param deployApproved bool = false
param stagingSmoke bool = false
@minLength(8)
@maxLength(14)
param runId string
param expiresUtc string
param expiresEpoch string
@minLength(40)
@maxLength(40)
param sourceCommit string
param senderPrincipalId string
@description('Operator-pinned SHA256 hashes keyed by exact source file basename.')
param fileHashes object
@description('Small receipt only, not the image bytes. Set from the exact protected GitHub run.')
param receiptBase64 string
param receiptDigest string
param wireBytes string
param wireSha string
param functionPackageBytes string = ''
param functionPackageSha string = ''
param imageWireBytes string = ''
param dualPackageManifestBase64 string = ''
param dualPackageManifestSha string = ''

var dotnetImage = 'mcr.microsoft.com/dotnet/sdk@sha256:cfc63bfc6fbaab90db58e073df75f84b89b19fae78dcd685e4f4ab60a2de1e17'
var cliImage = 'mcr.microsoft.com/azure-cli@sha256:e69d29b75d1473f69e94de04c43f85e93d0257621b0f018369b91540ba48bf6a'
var orasTarSha = '6cdc692f929100feb08aa8de584d02f7bcc30ec7d88bc2adc2054d782db57c64'

// Exact D12-only name policy; inline to preserve legacy ARM resource arrays.
// Verified against foundry_rag.staging_names by offline parity tests.
var names = runId == 'c41f23d12' ? {
  prefix: 'foundry-rag-stg-d12'
  network: 'foundry-rag-stg-d12-vnet'
  registry: 'fdragstgd12acr64010'
  inputs: 'fdragstgd12docs64010'
  functionStorage: 'fdragstgd12func64010'
  search: 'foundry-rag-stg-d12-search-64010'
  cosmos: 'foundry-rag-stg-d12-cosmos-64010'
  bus: 'foundry-rag-stg-d12-bus-64010'
  relay: 'foundry-rag-stg-d12-relay-64010'
  speech: 'foundry-rag-stg-d12-speech-64010'
  ocr: 'foundry-rag-stg-d12-ocr-64010'
  functionApp: 'foundry-rag-stg-d12-worker-fn-64010'
  functionPlan: 'foundry-rag-stg-d12-fn-plan'
  apps: 'foundry-rag-stg-d12-apps'
  topic: 'foundry-rag-stg-d12-blob-events'
  vault: 'frg-stg-d12-kv-64010'
  apiIdentity: 'foundry-rag-stg-d12-api-id'
  workerIdentity: 'foundry-rag-stg-d12-worker-id'
  readerIdentity: 'foundry-rag-stg-d12-acr-reader-id'
  writerIdentity: 'foundry-rag-stg-d12-acr-writer-id'
  publishIdentity: 'foundry-rag-stg-d12-publish-gh-id'
  teardownIdentity: 'foundry-rag-stg-d12-teardown-gh-id'
  dnsLink: 'foundry-rag-stg-d12-vnet-link'
  pePrefix: 'foundry-rag-stg-d12-pe'
} : {
  prefix: 'fdrt40-${runId}'
  network: 'fdrt40-${runId}'
  registry: 'fdrt40${runId}'
  inputs: 'fdrt40${runId}'
  functionStorage: 'fdrt40fn${runId}'
  search: 'fdrt40-${runId}'
  cosmos: 'fdrt40-${runId}'
  bus: 'fdrt40-${runId}'
  relay: 'fdrt40-${runId}-relay'
  speech: 'fdrt40-${runId}-speech'
  ocr: 'fdrt40-${runId}-ocr'
  functionApp: 'fdrt40-${runId}-fn'
  functionPlan: 'fdrt40-${runId}-fn'
  apps: 'fdrt40-${runId}'
  topic: 'fdrt40-${runId}-blob'
  vault: 'fdrt41kv${runId}'
  apiIdentity: 'fdrt40-${runId}-api'
  workerIdentity: 'fdrt40-${runId}-worker'
  readerIdentity: 'fdrt40-${runId}-reader'
  writerIdentity: 'fdrt40-${runId}-writer'
  publishIdentity: 'fdrt40-${runId}-publish-gh'
  teardownIdentity: 'fdrt40-${runId}-teardown-gh'
  dnsLink: 'fdrt40-${runId}'
  pePrefix: 'fdrt40-${runId}'
}
var name = stagingSmoke ? names.prefix : 'fdrt39p-${runId}'
var acr = stagingSmoke ? names.registry : 'fdrt39p${runId}'
var relayName = stagingSmoke ? names.relay : name
var locationName = 'uksouth'
resource foundationVnet 'Microsoft.Network/virtualNetworks@2024-05-01' existing = { name: stagingSmoke ? names.network : name }
resource foundationWriter 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: stagingSmoke ? names.writerIdentity : '${name}-writer' }
resource foundationReader 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: stagingSmoke ? names.readerIdentity : '${name}-reader' }
var tags = { purpose: stagingSmoke ? 'foundry-rag-synthetic-t40' : 'foundry-rag-t39-private-publish-proof', smokeRun: runId, expiresUtc: expiresUtc }

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = if (deployApproved && !stagingSmoke) {
  name: name
  location: locationName
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: ['10.89.25.0/24'] }
    subnets: [
      {
        name: 'jobs'
        properties: {
          addressPrefix: '10.89.25.0/26'
          delegations: [{ name: 'apps', properties: { serviceName: 'Microsoft.App/environments' } }]
        }
      }
      {
        name: 'registry-private-endpoint'
        properties: { addressPrefix: '10.89.25.64/27', privateEndpointNetworkPolicies: 'Disabled' }
      }
    ]
  }
}

module privateAcr 't39-private-acr.bicep' = if (deployApproved && !stagingSmoke) {
  name: '${name}-registry'
  params: { deployApproved: true, runId: runId, expiresUtc: expiresUtc }
  dependsOn: [vnet]
}

// ARM resource names must be calculable before deployment. Role GUIDs use
// this deterministic ID; deploy-time identity properties come from the module.
var writerId = resourceId('Microsoft.ManagedIdentity/userAssignedIdentities', stagingSmoke ? names.writerIdentity : '${name}-writer')
var readerId = resourceId('Microsoft.ManagedIdentity/userAssignedIdentities', stagingSmoke ? names.readerIdentity : '${name}-reader')

resource environment 'Microsoft.App/managedEnvironments@2025-01-01' = if (deployApproved) {
  name: stagingSmoke ? names.apps : name
  location: locationName
  tags: tags
  properties: {
    infrastructureResourceGroup: '${name}-infra'
    workloadProfiles: [{ name: 'Consumption', workloadProfileType: 'Consumption' }]
    vnetConfiguration: {
      internal: true
      infrastructureSubnetId: stagingSmoke ? '${foundationVnet.id}/subnets/apps' : '${vnet.id}/subnets/jobs'
    }
  }
}

resource relay 'Microsoft.Relay/namespaces@2024-01-01' = if (deployApproved) {
  name: relayName
  location: locationName
  tags: tags
  sku: { name: 'Standard', tier: 'Standard' }
  properties: {}
}
resource connection 'Microsoft.Relay/namespaces/hybridConnections@2024-01-01' = if (deployApproved) {
  parent: relay
  name: 'release'
  properties: { requiresClientAuthorization: true }
}

resource sender 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployApproved) {
  name: guid(connection.id, senderPrincipalId, 'relay-send')
  scope: connection
  properties: {
    principalId: senderPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '26baccc8-eea7-41f1-98f4-1762cc7f685d')
  }
}

resource listener 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployApproved) {
  name: guid(connection.id, writerId, 'relay-listen')
  scope: connection
  properties: {
    principalId: stagingSmoke ? foundationWriter.properties.principalId : privateAcr!.outputs.publisherIdentity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '26e0b698-aa6d-4085-9386-aadae190014d')
  }
}

var relayBoot = '''
set -eu
umask 077
cd "$(mktemp -d)"
[[ "$SOURCE" =~ ^[a-f0-9]{40}$ ]]
base="https://raw.githubusercontent.com/AniudhNegi/foundry-rag/$SOURCE/tools/t39-relay-probe"
for f in Program.cs RelayProbe.csproj packages.lock.json; do
  curl -fsS --max-time 45 "$base/$f" -o "$f"
done
printf '%s  %s\n' "$PROGRAM_SHA" Program.cs "$PROJECT_SHA" RelayProbe.csproj "$LOCK_SHA" packages.lock.json | sha256sum --check --strict
dotnet restore RelayProbe.csproj --locked-mode
dotnet run --project RelayProbe.csproj --no-restore -- listen-release "$RELAY_ADDRESS" "$CLIENT_ID" "$WIRE_BYTES" "$WIRE_SHA" /handoff/release.oci
'''

var acrBoot = '''
set -eu
umask 077
cd "$(mktemp -d)"
[[ "$SOURCE" =~ ^[a-f0-9]{40}$ ]]
base="https://raw.githubusercontent.com/AniudhNegi/foundry-rag/$SOURCE/scripts"
for f in freeze_t39_release.py t39_registry_transfer.py t39_registry_job.sh; do
  curl -fsS --max-time 45 "$base/$f" -o "$f"
done
printf '%s  %s\n' "$FREEZE_SHA" freeze_t39_release.py "$TRANSFER_SHA" t39_registry_transfer.py "$JOB_SHA" t39_registry_job.sh | sha256sum --check --strict
curl -fsSL --max-time 60 https://github.com/oras-project/oras/releases/download/v1.3.0/oras_1.3.0_linux_amd64.tar.gz -o oras.tar.gz
printf '%s  %s\n' "$ORAS_SHA" oras.tar.gz | sha256sum --check --strict
python3 -c 'import pathlib, tarfile; out=pathlib.Path("oras"); archive=tarfile.open("oras.tar.gz", "r:gz"); entry=archive.getmember("oras"); assert entry.isfile() and 0 < entry.size < 50000000; out.write_bytes(archive.extractfile(entry).read()); out.chmod(0o700)'
export PATH="$PWD:$PATH"
[[ "$T39_EXPIRES" =~ ^[0-9]{10}$ ]]
printf '%s' "$RECEIPT_B64" | base64 -d > receipt.json
export T39_PRIVATE_REGISTRY_APPROVED=yes
if [[ "$FOUNDRY_STAGING_PROOF" = t40 ]]; then
  # Bind the exact run explicitly; D12's meaningful names cannot be decoded
  # from the registry string. Verify the frozen name-policy source before use.
  [[ "$FOUNDRY_STAGING_RUN" =~ ^[a-z0-9]{8,12}$ && "$STAGING_NAMES_SHA" =~ ^[a-f0-9]{64}$ ]]
  curl -fsS --max-time 45 "https://raw.githubusercontent.com/AniudhNegi/foundry-rag/$SOURCE/src/foundry_rag/staging_names.py" -o staging_names.py
  printf '%s  %s\n' "$STAGING_NAMES_SHA" staging_names.py | sha256sum --check --strict
  [[ "$REGISTRY" == "$(python3 -c 'import os; from staging_names import names_for; print(names_for(os.environ["FOUNDRY_STAGING_RUN"]).registry)')" ]]
  account="$(python3 -c 'import os; from staging_names import names_for; print(names_for(os.environ["FOUNDRY_STAGING_RUN"]).host_storage)')"
  run="$FOUNDRY_STAGING_RUN"
fi
if [[ "$MODE" = publish ]]; then
  for (( i=0; i<510; i++ )); do
    [[ -f /handoff/release.oci ]] && break
    (( $(date -u +%s) < T39_EXPIRES )) || exit 1
    sleep 1
  done
  [[ -f /handoff/release.oci ]]
  input=/handoff/release.oci
  if [[ "$FOUNDRY_STAGING_PROOF" = t40 ]]; then
    curl -fsS --max-time 45 "$base/t40_function_package.py" -o t40_function_package.py
    printf '%s  %s\n' "$PACKAGE_TOOL_SHA" t40_function_package.py | sha256sum --check --strict
    if [[ "$run" == c41f* ]]; then
      [[ "$run" =~ ^c41f[a-z0-9]{4,8}$ ]]
      [[ "$DUAL_MANIFEST_SHA" =~ ^[a-f0-9]{64}$ && "$DUAL_TOOL_SHA" =~ ^[a-f0-9]{64}$ ]]
      [[ -n "$DUAL_MANIFEST_B64" ]]
      curl -fsS --max-time 45 "$base/t43_dual_package.py" -o t43_dual_package.py
      printf '%s  %s\n' "$DUAL_TOOL_SHA" t43_dual_package.py | sha256sum --check --strict
      printf '%s' "$DUAL_MANIFEST_B64" | base64 -d > dual-package-manifest.json
      printf '%s  %s\n' "$DUAL_MANIFEST_SHA" dual-package-manifest.json | sha256sum --check --strict
      python3 t43_dual_package.py split "$input" dual-package-manifest.json "$WIRE_SHA" "$DUAL_MANIFEST_SHA" "$run" "$SOURCE" images.oci baseline-package.zip candidate-package.zip
      printf '%s  %s\n' "$PACKAGE_SHA" candidate-package.zip | sha256sum --check --strict
      [[ "$(stat -c%s candidate-package.zip)" == "$PACKAGE_BYTES" && "$(stat -c%s images.oci)" == "$IMAGE_WIRE_BYTES" ]]
    else
      [[ -z "$DUAL_MANIFEST_B64" && -z "$DUAL_MANIFEST_SHA" ]]
      python3 t40_function_package.py split "$input" images.oci released-package.zip "$PACKAGE_BYTES" "$PACKAGE_SHA" "$IMAGE_WIRE_BYTES" "$SOURCE"
    fi
    input=images.oci
  fi
  bash t39_registry_job.sh "$MODE" "$CLIENT_ID" "$REGISTRY" "$T39_EXPIRES" receipt.json "$RECEIPT_SHA" < "$input"
  if [[ "$FOUNDRY_STAGING_PROOF" = t40 ]]; then
    (( $(date -u +%s) < T39_EXPIRES ))
    export AZURE_CONFIG_DIR="$(mktemp -d)"
    trap 'rm -rf -- "$AZURE_CONFIG_DIR"' EXIT
    az login --identity --client-id "$CLIENT_ID" --allow-no-subscriptions --only-show-errors >/dev/null
    if [[ "$run" == c41f* ]]; then
      for role in baseline candidate; do
        (( $(date -u +%s) < T39_EXPIRES ))
        package="$role-package.zip"
        package_sha=$(sha256sum "$package" | cut -d ' ' -f1)
        blob="upgrade-$package_sha.zip"
        python3 t43_dual_package.py verify-package "$package" dual-package-manifest.json "$DUAL_MANIFEST_SHA" "$run" "$SOURCE" "$role"
        az storage blob upload --auth-mode login --account-name "$account" --container-name function-incoming --name "$blob" --file "$package" --overwrite false --only-show-errors --output none
        az storage blob download --auth-mode login --account-name "$account" --container-name function-incoming --name "$blob" --file "verified-$package" --only-show-errors --output none
        python3 t43_dual_package.py verify-package "verified-$package" dual-package-manifest.json "$DUAL_MANIFEST_SHA" "$run" "$SOURCE" "$role"
        printf 't43-private-%s-package-staged sha256:%s\n' "$role" "$package_sha"
      done
      # Only the approved old package is initially deployed. The candidate is
      # staged for a separately approved, drained worker-upgrade execution.
      baseline_sha=$(sha256sum verified-baseline-package.zip | cut -d ' ' -f1)
      python3 t40_function_package.py submit-private verified-baseline-package.zip "$baseline_sha" "$run" "$T39_EXPIRES"
      echo 't43-baseline-scm-accepted; candidate-not-submitted'
    else
      az storage blob upload --auth-mode login --account-name "$account" --container-name function-incoming --name released-package.zip --file released-package.zip --overwrite false --only-show-errors --output none
      az storage blob download --auth-mode login --account-name "$account" --container-name function-incoming --name released-package.zip --file verified-package.zip --only-show-errors --output none
      printf '%s  %s\n' "$PACKAGE_SHA" verified-package.zip | sha256sum --check --strict
      printf 't40-private-function-package-verified sha256:%s\n' "$PACKAGE_SHA"
      python3 t40_function_package.py submit-private verified-package.zip "$PACKAGE_SHA" "$run" "$T39_EXPIRES"
    fi
  fi
  echo 't39-private-publish-three-images-verified-before-upload'
else
  [[ "$MODE" = readback ]]
  bash t39_registry_job.sh "$MODE" "$CLIENT_ID" "$REGISTRY" "$T39_EXPIRES" receipt.json "$RECEIPT_SHA"
  echo 't39-private-readback-three-digests-verified'
fi
'''

var commonEnv = [
  { name: 'FOUNDRY_STAGING_PROOF', value: stagingSmoke ? 't40' : 't39' }
  { name: 'FOUNDRY_STAGING_RUN', value: stagingSmoke ? runId : '' }
  { name: 'STAGING_NAMES_SHA', value: stagingSmoke ? fileHashes.?stagingNames ?? '' : '' }
  { name: 'SOURCE', value: sourceCommit }
  { name: 'REGISTRY', value: acr }
  { name: 'T39_EXPIRES', value: expiresEpoch }
  { name: 'RECEIPT_B64', value: receiptBase64 }
  { name: 'RECEIPT_SHA', value: receiptDigest }
  { name: 'FREEZE_SHA', value: fileHashes.freeze }
  { name: 'TRANSFER_SHA', value: fileHashes.transfer }
  { name: 'JOB_SHA', value: fileHashes.job }
  { name: 'ORAS_SHA', value: orasTarSha }
  { name: 'PACKAGE_TOOL_SHA', value: stagingSmoke ? fileHashes.t40Package : '' }
  { name: 'PACKAGE_BYTES', value: functionPackageBytes }
  { name: 'PACKAGE_SHA', value: functionPackageSha }
  { name: 'IMAGE_WIRE_BYTES', value: imageWireBytes }
  { name: 'DUAL_MANIFEST_B64', value: dualPackageManifestBase64 }
  { name: 'DUAL_MANIFEST_SHA', value: dualPackageManifestSha }
  { name: 'DUAL_TOOL_SHA', value: fileHashes.?t43DualPackage ?? '' }
  { name: 'WIRE_SHA', value: wireSha }
]

var modes = ['publish', 'readback']

resource jobs 'Microsoft.App/jobs@2025-01-01' = [for (mode, i) in modes: if (deployApproved) {
  name: '${name}-${mode}'
  location: locationName
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${i == 0 ? writerId : readerId}': {} }
  }
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaRetryLimit: 0
      replicaTimeout: 1500
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
    }
    template: {
      volumes: i == 0 ? [{ name: 'handoff', storageType: 'EmptyDir' }] : []
      containers: concat([
        {
          name: mode
          image: cliImage
          command: ['/bin/bash', '-c']
          args: [acrBoot]
          env: concat(commonEnv, [
            { name: 'MODE', value: mode }
            { name: 'CLIENT_ID', value: stagingSmoke
                ? (i == 0 ? foundationWriter.properties.clientId : foundationReader.properties.clientId)
                : (i == 0 ? privateAcr!.outputs.publisherIdentity.clientId : privateAcr!.outputs.readbackIdentity.clientId) }
          ])
          volumeMounts: i == 0 ? [{ volumeName: 'handoff', mountPath: '/handoff' }] : []
          resources: { cpu: json('1.0'), memory: '2Gi' }
        }
      ], i == 0 ? [{
        name: 'listener'
        image: dotnetImage
        command: ['/bin/bash', '-c']
        args: [relayBoot]
        env: [
          { name: 'SOURCE', value: sourceCommit }
          { name: 'CLIENT_ID', value: stagingSmoke ? foundationWriter.properties.clientId : privateAcr!.outputs.publisherIdentity.clientId }
          { name: 'PROGRAM_SHA', value: fileHashes.program }
          { name: 'PROJECT_SHA', value: fileHashes.project }
          { name: 'LOCK_SHA', value: fileHashes.lock }
          { name: 'RELAY_ADDRESS', value: 'sb://${relayName}.servicebus.windows.net/release' }
          { name: 'WIRE_BYTES', value: wireBytes }
          { name: 'WIRE_SHA', value: wireSha }
        ]
        volumeMounts: [{ volumeName: 'handoff', mountPath: '/handoff' }]
        resources: { cpu: json('1.0'), memory: '2Gi' }
      }] : [])
    }
  }
  dependsOn: [listener]
}]

output resourceIds array = deployApproved ? concat(stagingSmoke ? [] : concat(privateAcr!.outputs.resourceIds, [vnet.id]), [
  environment.id
  relay.id
  connection.id
  sender.id
  listener.id
  jobs[0].id
  jobs[1].id
]) : []
