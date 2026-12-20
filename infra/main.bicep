// AI fabric infrastructure: Microsoft Foundry with Claude model deployments, one managed identity per
// agent role, monitoring, optional Key Vault and optional Managed Grafana.
// Scope: resource group.  Deploy with infra/scripts/deploy.sh or the pipeline in infra/pipelines.
targetScope = 'resourceGroup'

@description('Short lowercase prefix used in resource names, 2-10 characters.')
@minLength(2)
@maxLength(10)
param prefix string = 'aif'

param location string = resourceGroup().location

@description('Legal name of the organization using the models. Required by Anthropic models on Foundry and must be accurate.')
param organizationName string

@description('ISO 3166-1 alpha-2 country code of the organization, for example PT.')
@minLength(2)
@maxLength(2)
param countryCode string

@description('Industry of the organization in lowercase, for example technology.')
param industry string = 'technology'

@description('Claude model deployments. name is the deployment name; model and version come from the Foundry model catalog; capacity is in thousands of tokens per minute.')
param models array = [
  {
    name: 'claude-sonnet'
    model: 'claude-sonnet-4-6'
    version: '1'
    capacity: 25
  }
  {
    name: 'claude-opus'
    model: 'claude-opus-5-5'
    version: '1'
    capacity: 40
  }
  {
    name: 'claude-sonnet-55'
    model: 'claude-sonnet-5-5'
    version: '2'
    capacity: 25
  }
]

@description('Roles that get their own identity. Each is a role an agent pipeline runs as.')
param roles array = [
  'groom'
  'spec'
  'implement'
  'review'
]

@description('Roles allowed to call the models.')
param modelCallingRoles array = [
  'groom'
  'spec'
  'implement'
  'review'
]

@description('Azure DevOps organization GUID. Leave empty to skip federated credentials (create them later).')
param adoOrganizationId string = ''

@description('Azure DevOps organization name (the part after dev.azure.com/).')
param adoOrganizationName string = ''

@description('Azure DevOps project name.')
param adoProjectName string = ''

@description('Service connection name per role. Must match the connections you create in Azure DevOps.')
param serviceConnectionNames object = {
  groom: 'aif-groom'
  spec: 'aif-spec'
  implement: 'aif-implement'
  review: 'aif-review'
}

param deployKeyVault bool = true
param deployGrafana bool = false

@description('Self-hosted Azure DevOps runner as Container Apps jobs (infra/runner.bicep). Needs deployKeyVault and adoOrganizationName.')
param deployRunner bool = false
@description('Runner image by digest, after az acr build of infra/runner. Empty: the registry only, no job yet.')
param runnerImage string = ''
@description('Agent pool of the runner. Create the pool in Azure DevOps before the first run.')
param runnerPoolName string = 'aif-agents'
@description('Runner jobs at the same time. Each needs a self-hosted parallel job in Azure DevOps.')
@minValue(1)
@maxValue(10)
param runnerMaxExecutions int = 2

@description('Region of the runner (registry, identity, Container Apps environment). Empty: same as location. Set another region when Container Apps has no capacity in location.')
param runnerLocation string = ''

@description('Monthly budget in the billing currency; 0 disables the budget alert.')
param monthlyBudget int = 0

@description('Email addresses for budget alerts.')
param budgetContactEmails array = []

@description('First day of the month the budget starts, yyyy-MM-01. Required when monthlyBudget > 0.')
param budgetStartDate string = ''

@description('Set true to disable key-based access to the Foundry account so only Entra identities can call it.')
param disableLocalAuth bool = true

param tags object = {
  workload: 'ai-fabric'
}

var suffix = uniqueString(resourceGroup().id)
var foundryName = '${prefix}-foundry-${suffix}'
var projectName = '${prefix}-project'
var foundryUserRoleId = '53ca6127-db72-4b80-b1b0-d745d6d5456d'
var monitoringReaderRoleId = '43d0d8ad-25c7-4714-9337-8ba259a9fe05'
var keyVaultSecretsUserRoleId = '4633458b-17de-408a-b874-0445c86b69e6'

// ---------------------------------------------------------------- monitoring
resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-logs-${suffix}'
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

resource insights 'Microsoft.Insights/components@2020-02-02' = {
  name: '${prefix}-appi-${suffix}'
  location: location
  kind: 'web'
  tags: tags
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logs.id
  }
}

// ---------------------------------------------------------------- Foundry
resource foundry 'Microsoft.CognitiveServices/accounts@2025-10-01-preview' = {
  name: foundryName
  location: location
  kind: 'AIServices'
  tags: tags
  sku: {
    name: 'S0'
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    customSubDomainName: foundryName
    allowProjectManagement: true
    publicNetworkAccess: 'Enabled'
    disableLocalAuth: disableLocalAuth
  }
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-10-01-preview' = {
  parent: foundry
  name: projectName
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    displayName: 'AI fabric'
    description: 'Agents for the Azure Boards driven development loop.'
  }
}

// Deployments must be created one at a time on the same account.
@batchSize(1)
resource deployments 'Microsoft.CognitiveServices/accounts/deployments@2025-10-01-preview' = [for m in models: {
  parent: foundry
  name: m.name
  // The account accepts one operation at a time: wait for the project before the first deployment.
  dependsOn: [
    project
  ]
  sku: {
    name: 'GlobalStandard'
    capacity: m.capacity
  }
  properties: {
    model: {
      format: 'Anthropic'
      name: m.model
      version: m.version
    }
    // Anthropic models require it; the published Bicep type does not list it yet.
    #disable-next-line BCP037
    modelProviderData: {
      organizationName: organizationName
      countryCode: countryCode
      industry: industry
    }
  }
}]

resource foundryDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: foundry
  dependsOn: [
    deployments
  ]
  properties: {
    workspaceId: logs.id
    logs: [
      {
        categoryGroup: 'allLogs'
        enabled: true
      }
    ]
    metrics: [
      {
        category: 'AllMetrics'
        enabled: true
      }
    ]
  }
}

// ---------------------------------------------------------------- identities, one per role
resource identities 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = [for r in roles: {
  name: '${prefix}-id-${r}-${suffix}'
  location: location
  tags: union(tags, {
    role: r
  })
}]

// Trust the Azure DevOps service connection of each role (workload identity federation, no secrets).
resource federated 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = [for (r, i) in roles: if (!empty(adoOrganizationId) && !empty(adoOrganizationName) && !empty(adoProjectName)) {
  parent: identities[i]
  name: 'ado-${r}'
  properties: {
    issuer: 'https://vstoken.dev.azure.com/${adoOrganizationId}'
    subject: 'sc://${adoOrganizationName}/${adoProjectName}/${serviceConnectionNames[r]}'
    audiences: [
      'api://AzureADTokenExchange'
    ]
  }
}]

resource foundryUsers 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (r, i) in roles: if (contains(modelCallingRoles, r)) {
  name: guid(foundry.id, identities[i].id, foundryUserRoleId)
  scope: foundry
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUserRoleId)
    principalId: identities[i].properties.principalId
    principalType: 'ServicePrincipal'
  }
}]

// ---------------------------------------------------------------- Key Vault (optional)
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = if (deployKeyVault) {
  name: '${prefix}kv${take(suffix, 10)}'
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 14
    publicNetworkAccess: 'Enabled'
  }
}

resource vaultReaders 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (r, i) in roles: if (deployKeyVault) {
  name: guid(vault.id, identities[i].id, keyVaultSecretsUserRoleId)
  scope: vault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsUserRoleId)
    principalId: identities[i].properties.principalId
    principalType: 'ServicePrincipal'
  }
}]

// ---------------------------------------------------------------- Managed Grafana (optional)
resource grafana 'Microsoft.Dashboard/grafana@2023-09-01' = if (deployGrafana) {
  name: '${prefix}-gf-${take(suffix, 8)}'
  location: location
  tags: tags
  sku: {
    name: 'Standard'
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    publicNetworkAccess: 'Enabled'
    zoneRedundancy: 'Disabled'
    grafanaIntegrations: {
      azureMonitorWorkspaceIntegrations: []
    }
  }
}

resource grafanaReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployGrafana) {
  name: guid(resourceGroup().id, 'grafana', monitoringReaderRoleId)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', monitoringReaderRoleId)
    principalId: grafana.?identity.principalId ?? ''
    principalType: 'ServicePrincipal'
  }
}

// ---------------------------------------------------------------- self-hosted runner (optional)
module runner 'runner.bicep' = if (deployRunner && deployKeyVault) {
  name: 'runner'
  params: {
    prefix: prefix
    location: empty(runnerLocation) ? location : runnerLocation
    tags: tags
    logsName: logs.name
    vaultName: vault.name
    adoOrganizationUrl: 'https://dev.azure.com/${adoOrganizationName}'
    runnerPoolName: runnerPoolName
    runnerImage: runnerImage
    runnerMaxExecutions: runnerMaxExecutions
  }
}

// ---------------------------------------------------------------- budget (optional)
resource budget 'Microsoft.Consumption/budgets@2023-05-01' = if (monthlyBudget > 0 && !empty(budgetContactEmails) && !empty(budgetStartDate)) {
  name: '${prefix}-monthly'
  properties: {
    category: 'Cost'
    amount: monthlyBudget
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: budgetStartDate
    }
    notifications: {
      actual80: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: budgetContactEmails
      }
      forecast100: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: budgetContactEmails
      }
    }
  }
}

// ---------------------------------------------------------------- outputs
output foundryResourceName string = foundry.name
output foundryEndpoint string = 'https://${foundry.name}.services.ai.azure.com/anthropic'
output projectName string = project.name
output deploymentNames array = [for (m, i) in models: deployments[i].name]
output logAnalyticsWorkspaceId string = logs.id
output appInsightsConnectionString string = insights.properties.ConnectionString
output keyVaultName string = deployKeyVault ? vault.name : ''
output grafanaEndpoint string = grafana.?properties.endpoint ?? ''
output identities array = [for (r, i) in roles: {
  role: r
  name: identities[i].name
  clientId: identities[i].properties.clientId
  principalId: identities[i].properties.principalId
}]
output runnerRegistry string = runner.?outputs.registryName ?? ''
output runnerPlaceholderJob string = runner.?outputs.placeholderJob ?? ''
output tenantId string = subscription().tenantId
output subscriptionId string = subscription().subscriptionId
