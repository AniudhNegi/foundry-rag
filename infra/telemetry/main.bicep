targetScope = 'resourceGroup'
param settings object
param deployApproved bool = false

module monitoring './resources.bicep' = if (deployApproved) {
  name: 'foundry-monitoring'
  params: { settings: settings }
}
