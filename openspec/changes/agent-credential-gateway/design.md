# Design

## Context

How the sandbox works on `main` at `432fbb9` (`src/sdlc/sandbox.py`):
- **One sandbox per agent step.** `agent.run_in_sandbox` enters a fresh `Sandbox` for each run of Claude Code, and a verification enters its own. A sandbox is an internal network with no route out, a network of its own for egress, and tinyproxy on both, built from `containers/proxy` on an Alpine base pinned by digest and tagged by the hash of its build directory. `_start` waits for tinyproxy's ready line in its `json-file` log.
- **The credential.** `Sandbox.run(token=...)` passes the Claude Code OAuth token to the runtime's process as `CLAUDE_CODE_OAUTH_TOKEN`, and to the container by name (`run_args`, `runtime_env`). A verification passes `token=None`. `child_env` strips every `ANTHROPIC_*`, `*TOKEN` and `*API_KEY` variable from the environment the host passes on.
- **The agent's network.** Every proxy variable names tinyproxy; `NO_PROXY` is localhost only. tinyproxy's allowlist admits `api.anthropic.com:443`, the registries Go and NuGet need, and nothing else. The agent image sets `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, so Claude Code talks to the model API alone.
- **Redaction.** The sandbox redacts every value in `_secrets` from the agent's stream, its output, the proxy's log and its refusals. The prepare searches each copied-back file for every token of the run (`run.tokens()`) before it can reach a PR.
- **Claude Code's credentials** ([env vars](https://code.claude.com/docs/en/env-vars), [gateway protocol](https://code.claude.com/docs/en/llm-gateway-protocol)): `ANTHROPIC_API_KEY` is sent as `x-api-key` and in `-p` mode is always used; `ANTHROPIC_AUTH_TOKEN` is sent as `Authorization: Bearer`. With `ANTHROPIC_BASE_URL` set, Claude Code posts to `<base>/v1/messages?beta=true` and may call `/v1/messages/count_tokens`; it reads the stream event by event and stalls when a gateway buffers it. A gateway must forward `anthropic-version`, `anthropic-beta` and the body unchanged.
- `sandbox.py` is 882 lines, over the module budget with a baseline entry; `Sandbox.run` and `run_args` are over the function budget too.

## Goals / Non-Goals

**Goals:**
- No container but the gateway's ever holds the real credential.
- What the agent holds works only through its own sandbox's gateway, only while that sandbox is up.
- The agent can reach the model by no route but the gateway.

**Non-Goals:**
- Counting tokens or cost, enforcing budgets or the model in the gateway; reporting what the gateway refused (see the proposal).
- Changing the copy-back search or redaction beyond adding the sandbox's key to what is redacted.
- A gateway for the verification sandbox, which has no credential.

## Decisions

### 1. nginx as the gateway

The gateway has to check one header against one value, replace it, and forward over verified TLS to one host, streaming the response. nginx does that in about twenty lines of configuration: a `server` listening on a fixed port, an exact `location` for each of `/v1/messages` and `/v1/messages/count_tokens` (a location matches the path without its query, so `?beta=true` still matches), in each an `if ($http_x_api_key != "<key>") { return 401; }` (a bare `return` is the one use of `if` nginx documents as safe), `proxy_set_header x-api-key "<credential>"`, `proxy_set_header Authorization ""`, and `proxy_pass https://api.anthropic.com` with `proxy_ssl_verify on`, `proxy_ssl_server_name on`, the base image's CA bundle as `proxy_ssl_trusted_certificate`, `proxy_buffering off` and `proxy_request_buffering off`; every other path returns 404. It logs no header and no body unless a log format names one, and the configuration has `access_log off` and an error log at `notice` on stderr, which holds startup, shutdown and upstream errors, each with no more than the request line.

It is Alpine's `nginx` package, pinned to its exact version, on the same Alpine base pinned by digest as the proxy, in a build directory of its own, `containers/gateway`, tagged by its hash like the others.

Alternatives:
- **Envoy.** The same behaviour needs a listener, an HTTP connection manager, a route with a header matcher, a header mutation and a cluster with a TLS transport socket and validation context: several times the configuration, and a much larger image from another registry.
- **Caddy.** About as short, and it verifies TLS and streams by default. But its request logs, when on, carry the request's headers and redact only a fixed list that `x-api-key` isn't on, and its admin API listens unless switched off: settings that must stay right for the secret to stay out of a public log, where nginx logs no header in any configuration that doesn't name one.
- **HAProxy.** Comparable in size. nginx is the one more maintainers can read at a glance, and its defaults log less.
- **LiteLLM** stays out, as the maintainer decided: it is a much larger dependency, and budgets and model checks are later changes.

nginx doesn't verify an upstream certificate unless told to. `proxy_ssl_verify on` is the line that makes the TLS real, and a test of the generated configuration holds it.

### 2. An API key, sent as `x-api-key`, checked and replaced in place

The agent's container gets `ANTHROPIC_API_KEY=<sandbox key>`, so Claude Code sends the key as `x-api-key`. The gateway checks that header and overwrites it with the real key, which the API takes in the same header. `ANTHROPIC_AUTH_TOKEN` would put the key in `Authorization` and leave the gateway to check one header and write another; giving both would make Claude Code send both. The gateway drops any `Authorization` header, so the agent can't send a credential of its own through it.

The real credential is an Anthropic API key, not the Claude Code OAuth token: an OAuth token travels in `Authorization` and needs an OAuth capability in `anthropic-beta`, which Claude Code adds only when it believes it holds an OAuth login. A gateway that fakes that pairing depends on behaviour Anthropic doesn't document for this use. The prepare refuses a credential that isn't one line of `[A-Za-z0-9_-]` starting with `sk-ant-api`: that catches an OAuth token (`sk-ant-oat…`) before the scan, and it guarantees the value can't break out of the quoted string in the generated configuration.

### 3. One gateway and one key per sandbox

The gateway starts in `Sandbox._start`, beside tinyproxy, when the sandbox is given a credential, and goes with the rest when the sandbox is taken down. Since a sandbox lives for one agent step, so does the key: `secrets.token_urlsafe(32)`, made when the sandbox starts, kept only in the `Sandbox` object and the generated configuration. The sandbox constructor takes the credential; `run` takes whether to give the container the key, never a value. A verification's sandbox is given no credential and starts no gateway.

The gateway container is started like tinyproxy: on the egress network, then connected to the internal network, `--cap-drop ALL`, `no-new-privileges`, `--read-only` with a memory `/tmp` for nginx's pid and temporary files, the `json-file` log driver, and the host user's uid and gid (`--userns=keep-id` under podman), so it can read a configuration file only that user can read. It listens on an unprivileged port. Readiness is nginx's `start worker process` line in its log, which nginx writes after it has bound its socket; the wait that exists for tinyproxy takes the container and the line.

The agent's container gets `ANTHROPIC_BASE_URL=http://<gateway address>:<port>` and the gateway's address in `NO_PROXY`, so Claude Code reaches the gateway directly on the internal network and not through tinyproxy, which refuses plain HTTP. `api.anthropic.com` leaves tinyproxy's allowlist, so a request around the gateway is refused and shows among the refused hosts.

Alternative: one gateway per prepare run, shared by its sandboxes. Rejected: sandboxes are per step, a shared gateway would need a network that joins them, and a key per step is shorter-lived for no extra code.

### 4. The configuration is a file only the prepare's user can read, for the sandbox's life

The host renders the configuration in Python, from the key and the credential, and writes it, mode 0600, into the sandbox's own temporary directory (made by `mkdtemp`, mode 0700, where the hosts file already lives), mounted read-only into the gateway's container alone. Taking the sandbox down deletes the directory. It is never under `runs/`, never logged and never on a command line.

Alternative: pass the credential to the gateway by name in its environment and render the configuration inside the container. That keeps it off the host's disk but needs a templating step and a shell in the gateway's image, and the credential would sit in the container's environment, visible to `inspect`, for nothing: the file lives no longer than the container, in a directory only the same user can open, and that user's process already holds the credential in its environment.

An error from starting the gateway is redacted for both values, as an agent's output is, and the gateway's log is read only for its ready line and never recorded.

### 5. The gateway lives in a module of its own

`src/sdlc/gateway.py` owns what is the gateway's: the credential's form check, the key, the configuration, and the gateway container's command line. `sandbox.py` starts and stops it as it does tinyproxy. `sandbox.py` is already over the module budget, and the gateway is a concept of its own that tests can exercise without a runtime. The CLI's credential check calls `gateway`, so one module owns what a credential may look like.

### 6. The record names the gateway image

`agent.Ran` carries the gateway's image; the agent step records it as `gateway_image` beside `image`; `Run.spend` names `nginx` with its version and that image among the run's tools, as it names Claude Code; and the record's consistency check requires `nginx` to be named for each agent step's gateway image, as it requires Claude Code. The record's schema gains the field in place: the record's schema isn't versioned while records don't outlive a run.

### 7. The variable becomes `SDLC_ANTHROPIC_API_KEY`

`SDLC_CLAUDE_TOKEN` becomes `SDLC_ANTHROPIC_API_KEY` everywhere at once: the CLI's constant and its messages, the keyring script's `--with` name (`anthropic`, keyring label `azure-egress-proxy-sdlc anthropic api key`), the workflow's prepare step and its search for token values, the live tests, and the docs. `run.claude_token` becomes `run.model_credential`. No alias for the old name: a run with only the old variable fails before scanning, saying which variable to set.

## Risks / Trade-offs

- [The agent asks the gateway for a request the code didn't intend, such as an expensive model] → The gateway admits only the Messages endpoints, and every request still runs against the key's Console spend limit. The per-step `--max-budget-usd` and the $5 cap per run hold as before; model allowlisting and budget enforcement in the gateway are later changes.
- [The gateway's 404 hides an endpoint Claude Code needs] → The live test runs Claude Code through the gateway, and the end-to-end task runs a real prepare. An endpoint Claude Code needs becomes an issue, not a quiet widening.
- [nginx buffers a stream or cuts a long one] → `proxy_buffering off`, `proxy_request_buffering off`, a read timeout of 600 seconds as tinyproxy's, and a request body limit of 32 MB, the API's own. The live test streams a real answer.
- [The real credential is on the host's disk while a sandbox is up] → In a 0700 directory of the prepare's user, deleted with the sandbox; on a runner the disk goes with the job. That user's process holds the credential in its environment anyway.
- [Billing moves from a subscription to per-token billing] → The Console workspace's spend limit is a hard cap beside the run's own; the maintainer sets it before the first run.
- [A key that stops working after Anthropic changes its prefix] → The prepare then fails before scanning, naming the variable; the check is one line to change.
- [Archiving: the `factory-hosting` delta needs `hosted-factory` archived first] → This change starts after the first hosted runs, which close `hosted-factory`.

## Migration Plan

1. The maintainer creates a Console workspace with a spend limit and an API key in it, adds the key to the keyring and as the `factory` environment's secret `SDLC_ANTHROPIC_API_KEY` (task 1.1).
2. The change merges; the next run uses the key through the gateway.
3. Once the end-to-end task has passed, the maintainer deletes the secret `SDLC_CLAUDE_TOKEN` and revokes the OAuth token.

Rollback: revert the change's PR and set `SDLC_CLAUDE_TOKEN` again; until step 3 the OAuth token still works.
