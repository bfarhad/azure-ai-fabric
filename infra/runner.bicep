// Self-hosted Azure Pipelines agents as Container Apps jobs: a registry for the runner image, a Container Apps
// environment that sends its logs to the existing Log Analytics workspace, and one event job that KEDA starts
// for every queued job of the pool. Called by main.bicep when deployRunner is true.
targetScope = 'resourceGroup'

@minLength(2)
@maxLength(10)
param prefix string
param location string
param tags object
param logsName string
param vaultName string
param adoOrganizationUrl string
param runnerPoolName string
@description('Empty: no runner job yet (the first deployment creates the registry; then az acr build and deploy again with the digest).')
param runnerImage string = ''
@minValue(1)
@maxValue(10)
param runnerMaxExecutions int = 3

var suffix = uniqueString(resourceGroup().id)
var acrPullRoleId = '7f951dda-4ed3-4680-a7ca-43fe172d538d'
var keyVaultSecretsUserRoleId = '4633458b-17de-408a-b874-0445c86b69e6'

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: logsName
}

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: vaultName
}

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: '${replace(prefix, '-', '')}acr${take(suffix, 10)}'
  location: location
  tags: tags
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: false   // anonymous pull is off by default on a registry
    publicNetworkAccess: 'Enabled'
  }
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-runner-id'
  location: location
  tags: tags
}

resource pullRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, identity.id, acrPullRoleId)
  scope: registry
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPullRoleId)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource secretsRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vault.id, identity.id, keyVaultSecretsUserRoleId)
  scope: vault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsUserRoleId)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource environment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: '${prefix}-runner-env'
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

// The agent's PAT (scope Agent Pools, read and manage) comes from Key Vault, never from a plain value.
var patSecret = {
  name: 'azp-token'
  keyVaultUrl: '${vault.properties.vaultUri}secrets/azp-token'
  identity: identity.id
}

var agentEnv = [
  { name: 'AZP_URL', value: adoOrganizationUrl }
  { name: 'AZP_POOL', value: runnerPoolName }
  { name: 'AZP_TOKEN', secretRef: 'azp-token' }
]

// Placeholder: registers one agent so the pool exists and can be picked in YAML. Start it once by hand.
resource placeholder 'Microsoft.App/jobs@2024-03-01' = if (!empty(runnerImage)) {
  name: '${prefix}-runner-placeholder'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  dependsOn: [ pullRole, secretsRole ]
  properties: {
    environmentId: environment.id
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 600
      replicaRetryLimit: 0
      manualTriggerConfig: {
        replicaCompletionCount: 1
        parallelism: 1
      }
      registries: [ { server: registry.properties.loginServer, identity: identity.id } ]
      secrets: [ patSecret ]
    }
    template: {
      containers: [ {
        name: 'runner'
        image: runnerImage
        resources: { cpu: json('0.5'), memory: '1Gi' }
        env: concat(agentEnv, [ { name: 'AZP_PLACEHOLDER', value: '1' }, { name: 'AZP_AGENT_NAME', value: '${prefix}-runner-placeholder' } ])
      } ]
    }
  }
}

// One replica per queued job of the pool, up to runnerMaxExecutions at a time. Zero when the queue is empty.
resource runner 'Microsoft.App/jobs@2024-03-01' = if (!empty(runnerImage)) {
  name: '${prefix}-runner'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  dependsOn: [ pullRole, secretsRole ]
  properties: {
    environmentId: environment.id
    configuration: {
      triggerType: 'Event'
      replicaTimeout: 3600
      replicaRetryLimit: 0
      eventTriggerConfig: {
        replicaCompletionCount: 1
        parallelism: 1
        scale: {
          minExecutions: 0
          maxExecutions: runnerMaxExecutions
          pollingInterval: 30
          rules: [ {
            name: 'azure-pipelines'
            type: 'azure-pipelines'
            metadata: {
              poolName: runnerPoolName
              targetPipelinesQueueLength: '1'
              organizationURL: adoOrganizationUrl
            }
            auth: [ { secretRef: 'azp-token', triggerParameter: 'personalAccessToken' } ]
          } ]
        }
      }
      registries: [ { server: registry.properties.loginServer, identity: identity.id } ]
      secrets: [ patSecret ]
    }
    template: {
      containers: [ {
        name: 'runner'
        image: runnerImage
        resources: { cpu: json('2'), memory: '4Gi' }
        env: agentEnv
      } ]
    }
  }
}

output registryLoginServer string = registry.properties.loginServer
output identityId string = identity.id
