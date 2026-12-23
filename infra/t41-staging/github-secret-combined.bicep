targetScope = 'resourceGroup'

@description('Off until the protected disposable vault and synthetic App are exact and independently reviewed.')
param importApproved bool = false
@minLength(8)
@maxLength(12)
param runId string
@secure()
param fixturePem string = ''
@description('Unix expiry no later than the independently armed staging cutoff.')
param secretExpiresEpoch int = 0
param expiresUtc string = '1970-01-01T00:00:00Z'

var enabled = importApproved && startsWith(runId, 'c41') && !empty(fixturePem) && secretExpiresEpoch > 0 && secretExpiresEpoch <= dateTimeToEpoch(expiresUtc)
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' existing = { name: 'fdrt41kv${runId}' }
// ARM control-plane secret creation does not require a vault firewall change.
// This secret is the only fixture credential in the disposable vault; the
// independently armed parent-vault deletion is its cleanup boundary.
resource credential 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (enabled) {
  parent: vault
  name: 't41-github-${runId}'
  properties: {
    value: fixturePem
    contentType: 'application/x-pem-file'
    attributes: { enabled: true, exp: secretExpiresEpoch }
  }
}
output secretRef string = enabled ? credential!.properties.secretUriWithVersion : ''
