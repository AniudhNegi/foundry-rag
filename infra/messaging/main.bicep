targetScope = 'resourceGroup'

@allowed(['dev', 'staging', 'prod'])
param environment string
param deployApproved bool = false
@description('Owner-provided environment plan. No defaults for tiers, capacity or retention.')
param settings object

module messaging './resources.bicep' = if (deployApproved) {
  name: format('foundry-data-{0}', environment)
  params: { settings: settings }
}
