# Proposal

## Why

The agent's container holds the real Claude credential (`CLAUDE_CODE_OAUTH_TOKEN`, `src/sdlc/sandbox.py` at `432fbb9`) while it reads untrusted upstream text, so text that steers it can make it leak that credential. Redaction and the copy-back search guard it only as long as the agent doesn't encode or split it, and the hosted factory now publishes agent logs and artifacts in a public repository. [#103](https://github.com/alanta/azure-egress-proxy-sdlc/issues/103) proposes a gateway that keeps the real credential out of the sandbox altogether; the maintainer decided to build its thinnest real version once the first hosted runs have run.

## What Changes

- **A gateway per sandbox.** Each agent sandbox starts a reverse proxy (nginx, pinned like the other tools) beside the allowlisting proxy. It sits on the sandbox's internal network with its own route out, accepts only requests to the Messages endpoints that carry the sandbox's own key, swaps that key for the real one, and forwards them over verified TLS to `api.anthropic.com` alone. It logs nothing of a request's headers or body.
- **A key that is worthless outside its sandbox.** The sandbox makes a random key with `secrets` when it starts and forgets it when it is taken down. The agent's container gets `ANTHROPIC_BASE_URL` (the gateway) and `ANTHROPIC_API_KEY` (that key), and no real credential. The real credential reaches only the gateway's container.
- **The agent can no longer reach the model API directly.** `api.anthropic.com` leaves the allowlisting proxy's allowlist; the gateway is the only way to the model.
- **BREAKING: the credential becomes an Anthropic API key.** It replaces the Claude Code OAuth token, because a gateway can swap an API key with one documented header (`x-api-key`), while swapping an OAuth token depends on headers Anthropic doesn't document for that use. The variable `SDLC_CLAUDE_TOKEN` becomes `SDLC_ANTHROPIC_API_KEY`: in the CLI, the keyring script, the factory workflow, its search for token values, and the docs. The maintainer creates the key in a Console workspace with a spend limit, a second hard cap beside the run's own.
- **The record names the gateway image,** among the run's tools and on each agent step.
- The per-step `--max-budget-usd` and the $5 cap per run are unchanged.

Out of scope, each a later change: budget enforcement and cost counting in the gateway, which needs the gateway to read streamed responses; allowing only the model the code chose; an LLM proxy such as LiteLLM; reporting which requests the gateway refused.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `update-application`: the agent reaches the model only through its sandbox's gateway, with a key that works only there; the record names the gateway's image for an agent step.
- `run-progress`: the secret redacted from the agent's log lines is now the sandbox's key, which is what the agent holds.
- `factory-hosting`: the model credential's secret and variable are `SDLC_ANTHROPIC_API_KEY`, in the run's environment and in the search for token values. This capability comes from `hosted-factory`, which is archived before this change starts.

## Impact

- Code: `src/sdlc/sandbox.py` (the gateway, the key, the allowlist), a new build directory `src/sdlc/containers/gateway/`, `src/sdlc/containers/proxy/allowlist`, `src/sdlc/agent.py` (`Ran`, the agent step), `src/sdlc/prepare/run.py` and `src/sdlc/prepare_record.py` (the gateway among the tools), `src/sdlc/schemas/prepare-record.json`, `src/sdlc/cli.py` and the prepare's callers of `run.claude_token`.
- Scripts and CI: `scripts/with-github-token.py`, `.github/workflows/factory.yml`.
- Docs: `docs/running-a-prepare.md`, `docs/code-map.md`, the sandbox's docstring.
- Setup by the maintainer: an Anthropic Console workspace with a spend limit, an API key in it, in the keyring and as the `factory` environment's secret `SDLC_ANTHROPIC_API_KEY`; the old secret and the OAuth token are removed and revoked.
- Billing moves from the Claude subscription to per-token API billing on the Console account.
