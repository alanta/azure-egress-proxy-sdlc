# Spec Delta

## ADDED Requirements

### Requirement: Name a dependency's source repository

The inventory SHALL name the GitHub repository a dependency is built from when the lookup gives one, and SHALL leave it out otherwise.

#### Scenario: The registry names a repository

- **WHEN** the lookup of `Aspire.AppHost.Sdk` gives the source `https://github.com/microsoft/aspire`
- **THEN** its inventory entry names the repository `microsoft/aspire`

#### Scenario: No repository is known

- **WHEN** the lookup of a Bicep resource type gives no source, or one that isn't on github.com
- **THEN** its inventory entry names no repository
