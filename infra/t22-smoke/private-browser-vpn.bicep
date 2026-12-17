targetScope = 'resourceGroup'

param runId string
param expiresUtc string
param networkName string
param rootCertificate string

var prefix = 'fdrt22-${runId}'
var tags = { purpose: 'foundry-rag-synthetic-t22', smokeRun: runId, expiresUtc: expiresUtc }

resource network 'Microsoft.Network/virtualNetworks@2024-05-01' existing = {
  name: networkName
}
resource gatewaySubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' existing = {
  parent: network
  name: 'GatewaySubnet'
}
resource vpnIp 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: '${prefix}-vpn-ip'
  location: 'uksouth'
  tags: tags
  zones: ['1', '2', '3']
  sku: { name: 'Standard', tier: 'Regional' }
  properties: { publicIPAllocationMethod: 'Static', publicIPAddressVersion: 'IPv4' }
}
resource vpn 'Microsoft.Network/virtualNetworkGateways@2024-05-01' = {
  name: '${prefix}-vpn'
  location: 'uksouth'
  tags: tags
  properties: {
    gatewayType: 'Vpn'
    vpnType: 'RouteBased'
    vpnGatewayGeneration: 'Generation1'
    sku: { name: 'VpnGw1AZ', tier: 'VpnGw1AZ' }
    activeActive: false
    enableBgp: false
    ipConfigurations: [{
      name: 'mac-point-to-site'
      properties: {
        privateIPAllocationMethod: 'Dynamic'
        publicIPAddress: { id: vpnIp.id }
        subnet: { id: gatewaySubnet.id }
      }
    }]
    vpnClientConfiguration: {
      vpnClientAddressPool: { addressPrefixes: ['172.30.53.0/24'] }
      vpnClientProtocols: ['IkeV2']
      vpnAuthenticationTypes: ['Certificate']
      vpnClientRootCertificates: [{
        name: 'single-use-t22-root'
        properties: { publicCertData: rootCertificate }
      }]
    }
  }
}
output gatewayName string = vpn.name
