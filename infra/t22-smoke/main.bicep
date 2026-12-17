targetScope = 'resourceGroup'

@description('Default-off gate for one explicitly approved synthetic run.')
param deployApproved bool = false
@description('Enable private Mac browser access only after separate VPN cost approval.')
param deployVpnApproved bool = false
@description('Base64 DER public root certificate. Never pass a private key.')
param vpnRootCertificate string = ''
@minLength(6)
@maxLength(12)
param runId string
param expiresUtc string
@minLength(2)
param foundryName string
@minLength(36)
@maxLength(36)
param entraApiClientId string
@minLength(36)
@maxLength(36)
param entraBrowserClientId string
@minLength(36)
@maxLength(36)
param seedSubjectId string
module data './private-data.bicep' = if (deployApproved) {
  name: 'fdrt22-data-${runId}'
  params: {
    runId: runId
    expiresUtc: expiresUtc
    includeGatewaySubnet: deployVpnApproved
  }
}

module messaging './private-messaging.bicep' = if (deployApproved) {
  name: format('fdrt22-messaging-{0}', runId)
  params: {
    runId: runId
    expiresUtc: expiresUtc
    inputStorageName: data!.outputs.inputStorageName
    testNetworkName: data!.outputs.networkName
    workerPrincipalId: data!.outputs.workerPrincipalId
    workerIdentityId: data!.outputs.workerIdentityId
  }
}

// This remains an offline readiness template until test sign-in, fixture
// bootstrap, a private browser route and teardown have been verified.
module runtime './private-runtime.bicep' = if (deployApproved) {
  name: 'fdrt22-runtime-${runId}'
  params: {
    runId: runId
    expiresUtc: expiresUtc
    appSubnetId: data!.outputs.appSubnetId
    apiIdentityId: data!.outputs.apiIdentityId
    apiClientId: data!.outputs.apiClientId
    apiPrincipalId: data!.outputs.apiPrincipalId
    workerIdentityId: data!.outputs.workerIdentityId
    workerClientId: data!.outputs.workerClientId
    workerPrincipalId: data!.outputs.workerPrincipalId
    inputStorageName: data!.outputs.inputStorageName
    searchName: data!.outputs.searchName
    cosmosEndpoint: data!.outputs.cosmosEndpoint
    serviceBusName: messaging!.outputs.namespace
    foundryName: foundryName
    entraApiClientId: entraApiClientId
    entraBrowserClientId: entraBrowserClientId
    seedSubjectId: seedSubjectId
    allowVnetBrowser: deployVpnApproved
  }
}

module browserVpn './private-browser-vpn.bicep' = if (deployApproved && deployVpnApproved) {
  name: 'fdrt22-vpn-${runId}'
  params: {
    runId: runId
    expiresUtc: expiresUtc
    networkName: data!.outputs.networkName
    rootCertificate: vpnRootCertificate
  }
}
