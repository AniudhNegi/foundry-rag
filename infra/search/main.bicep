targetScope = 'resourceGroup'

@allowed(['dev', 'staging', 'prod'])
param environment string
param deployApproved bool = false
@description('No model, routing, region, SKU or quota decisions are defaulted.')
param settings object

module search './resources.bicep' = if (deployApproved) {
  name: format('foundry-search-{0}', environment)
  params: { settings: settings }
}
