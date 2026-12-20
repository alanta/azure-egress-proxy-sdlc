# Spec Delta

## ADDED Requirements

### Requirement: Take an Anthropic API key as the model credential

The prepare SHALL take the model credential from `SDLC_ANTHROPIC_API_KEY`. Before scanning, it SHALL refuse a value that is not one line of letters, digits, `-` and `_` starting with `sk-ant-api`, naming the variable and never the value, and nothing SHALL be scanned or written. The credential SHALL be passed to a container only by name, never in a command line.

#### Scenario: A Claude Code OAuth token in the variable

- **WHEN** `SDLC_ANTHROPIC_API_KEY` holds a Claude Code OAuth token, which starts with `sk-ant-oat`
- **THEN** the prepare exits 1 before scanning, saying that `SDLC_ANTHROPIC_API_KEY` isn't an Anthropic API key, and its output doesn't hold the value

#### Scenario: The old variable is set

- **WHEN** only `SDLC_CLAUDE_TOKEN` is set
- **THEN** the prepare exits 1 before scanning, saying that `SDLC_ANTHROPIC_API_KEY` isn't set

### Requirement: Reach the model only through the sandbox's gateway

The agent's container SHALL hold no model credential. Each agent sandbox SHALL make a random key when it starts and forget it when it is taken down, and SHALL give the agent's container only the gateway's address and that key. The real credential SHALL reach the gateway's container and no other. The allowlisting proxy SHALL refuse the model API, so the gateway is the agent's only way to it. A verification's sandbox SHALL have no gateway and no key.

#### Scenario: The agent's environment

- **WHEN** the agent lists its container's environment
- **THEN** it finds the gateway's address and the sandbox's key, and neither the real credential nor any other token

#### Scenario: The agent goes around the gateway

- **WHEN** the agent asks the allowlisting proxy for `api.anthropic.com:443`
- **THEN** the proxy refuses it, and the record lists `api.anthropic.com:443` among the refused hosts

#### Scenario: A key from an earlier sandbox

- **WHEN** a request carries the key of a sandbox that has been taken down
- **THEN** no gateway accepts it, as that sandbox's gateway is gone and every other gateway has a key of its own

#### Scenario: A verification

- **WHEN** a change is verified
- **THEN** its sandbox starts no gateway, and its container holds neither a key nor a credential

### Requirement: Forward only the sandbox's own model requests

The gateway SHALL forward a request only when it is for the model API's Messages endpoints and its `x-api-key` header is the sandbox's key. It SHALL then put the real credential in that header, drop any `Authorization` header, and forward it over TLS, with the server's certificate verified, to `api.anthropic.com` alone. It SHALL pass responses back as they stream. Any other request SHALL be refused without being forwarded.

#### Scenario: Claude Code answers through the gateway

- **WHEN** the agent runs Claude Code with a prompt in its sandbox
- **THEN** Claude Code's requests reach the model through the gateway, and it streams its answer

#### Scenario: A request without the key

- **WHEN** a request to the gateway carries another `x-api-key`, none, or only an `Authorization` header
- **THEN** the gateway refuses it, and nothing is sent to `api.anthropic.com`

#### Scenario: A request for another endpoint

- **WHEN** a request with the sandbox's key asks the gateway for an endpoint other than the Messages endpoints, such as `/v1/files`
- **THEN** the gateway refuses it, and nothing is sent to `api.anthropic.com`

### Requirement: Keep the gateway's secrets out of logs and records

The gateway SHALL log nothing of a request's or a response's headers or body. Its configuration, which holds the real credential and the sandbox's key, SHALL be readable only by the user running the prepare, SHALL never be under the run directory, in a log or on a command line, and SHALL be deleted when the sandbox is taken down. An error about the gateway SHALL have both values redacted.

#### Scenario: The run directory after an agent step

- **WHEN** an agent step has run and its sandbox has been taken down
- **THEN** no file under the run directory holds the real credential or the sandbox's key, and the gateway's configuration no longer exists

#### Scenario: The gateway doesn't start

- **WHEN** the gateway's container doesn't become ready
- **THEN** the sandbox fails with an error that holds neither the real credential nor the sandbox's key, and everything it started is removed

## MODIFIED Requirements

### Requirement: Record who made each change

The record SHALL state, for each change, whether a deterministic applier or the agent made it. For the agent, it SHALL state the model, pinned to Sonnet 5.5 (`claude-sonnet-5-5`), together with the Claude Code version, the image digest, the gateway's image digest and the input it was given. The run's tools SHALL name the gateway with its version and image.

#### Scenario: A repaired unit

- **WHEN** a unit was applied deterministically and then repaired by the agent
- **THEN** the record lists both steps, with the model for the repair

#### Scenario: The gateway among the tools

- **WHEN** an agent step ran
- **THEN** the step names the gateway's image by its digest, and the run's tools name the gateway with its version and that image
