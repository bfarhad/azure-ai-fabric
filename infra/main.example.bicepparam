using 'main.bicep'

// Copy to main.bicepparam (git-ignored) and fill in your own values.
param organizationName = 'Your Organization Legal Name'
param countryCode = 'US'
param industry = 'technology'

// Optional: create federated credentials so Azure DevOps service connections can sign in without secrets.
param adoOrganizationId = ''     // GUID of your Azure DevOps organization
param adoOrganizationName = ''   // the name in https://dev.azure.com/<name>
param adoProjectName = ''

param deployKeyVault = true
param deployGrafana = false
