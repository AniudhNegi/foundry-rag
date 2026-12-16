targetScope = 'resourceGroup'
param settings object
resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: settings.workspaceName
  location: settings.location
  properties: {
    sku: { name: settings.workspaceSku }
    retentionInDays: settings.retentionDays
    publicNetworkAccessForIngestion: 'Disabled'
    publicNetworkAccessForQuery: 'Disabled'
  }
}
resource insights 'Microsoft.Insights/components@2020-02-02' = {
  name: settings.insightsName
  location: settings.location
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: workspace.id
    DisableLocalAuth: true
    publicNetworkAccessForIngestion: 'Disabled'
    publicNetworkAccessForQuery: 'Disabled'
  }
}
