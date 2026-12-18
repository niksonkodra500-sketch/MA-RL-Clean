# AI Usage Policy — this codebase

Activated by `ai_usage_gate.py` (also: `python3 agent_codebase.py authorize`).
This policy **unlocks authorized AI usage** of the agents in this workspace and
keeps **unauthorized AI usage locked**. It grants no rights over any third-party
system, account, service, or content beyond what their owners already grant.

## Authorized (unlocked by the gate)

| Category | Scope | Basis |
|----------|-------|-------|
| Local agents | Everything under this repo's root (`lesson*.py`, `rl_protocol.py`, `alpha_stealth.py`, `agent_codebase.py`) | Code written in this workspace; runs locally, no account, API key, or network access required |
| Public docs | Public documentation fetched without credentials (e.g. Farama MPE2 docs, official blogs) | Publicly served content |
| Public codebases, study | `external/ViPER`, `external/multi-agent-emergence-environments` | Public repos under their own LICENSE files (see `external/LOCKFILE.md`); study/compile access only in this environment |
| Public packages, install | `external/MPE2`, `pip install mpe2` | Owner-published package; install/run under its license and terms |

Conditions that travel with every authorized use:

1. **License compliance** — each external repo's `LICENSE` governs reuse; the
   lockfile records which file applies. No license file = no reuse beyond reading.
2. **Terms of the source** — upstream repos, package indexes, and doc sites are
   used within their published terms (public endpoints, rate limits respected).
3. **Your own obligations** — employer/school/platform AI-use policies that apply
   to *you* are yours to check and follow. This gate verifies the codebase, it
   does not and cannot authorize you under someone else's policy.

## Local Executioner scope

The server-side Executioner is a local orchestration layer, not a remote AI
provider and not unrestricted execution. Its first capability set is limited to
project-owned text search and the fixed quick presets of local registry agents.
Plans are validated as typed dependency graphs, stored locally, and held until
the connected owner explicitly approves them. External `install`/`study`
entries, full-budget runs, caller-supplied arguments, shell commands, arbitrary
paths, and arbitrary Python are not capabilities. Search skips external clones,
build outputs, generated results, and credential-like filenames.

Dataflow uses only explicit scalar bindings from a declared direct dependency.
Structured project-search outputs (`query` and a bounded relative result path) or
public web-search outputs (`answer` and first citation title) may feed only the
local `project.search.query` input. The derived value is revalidated and stored
before dispatch. Quick-agent stdout is not referenceable, and data bindings can
never populate `online.web_search`; its query stays literal in the reviewed plan.
Missing or out-of-range values fail before the dependent step starts.

The server's legacy Agent API, Executioner, and direct `agent_codebase.py run`
entry point share `execution_sandbox.py`. On Linux they fail closed unless
bubblewrap can create user, PID, and network namespaces. The agent receives a
filtered, read-only source projection; symlinks, `.git`, external clones, Android,
model/native/release assets, generated results, and credential-like names or
contents are excluded. The inherited environment is cleared, capabilities are
dropped, and each run gets private HOME and `/tmp` tmpfs plus a separate writable
results mount. Artifacts are copied back to a unique `results/agent-hub-runs/`
directory without replacing existing results. Windows and other unsupported
systems do not fall back to unsandboxed execution.

Kernel controls bound each process to 900 CPU seconds, 2 GiB address space, 64
MiB per file, 128 open file descriptors, no core dumps, and no locked memory;
temporary and output storage are bounded separately. These are per-process
limits, not aggregate cgroup memory or process-count enforcement, and Windows
descendant cleanup remains unvalidated. The server task is still bounded to eight
steps, at most two parallel steps, a 900-second task deadline, 2,000-byte output
tails per step, and a shared three-process server semaphore. Task metadata and
bounded results are persisted in the private server control directory; audit
events record state transitions only, not bearer tokens or free-form prompts.
Restarted queued/running tasks are marked interrupted and are never automatically
restarted. This is a meaningful isolation foundation, not proof of complete
system readiness or superintelligence.

## Optional external planning and web search

OpenRouter model planning and web search are disabled unless the server operator
explicitly opts in. Model planning receives only the user's goal and the public
capability catalog (IDs, titles, descriptions, input/output schemas, and supported
binding fields); it does not
receive project source snippets. The app must disclose this sharing and possible
model charges before sending a goal. Planner output is parsed as JSON and passed
through the same typed capability validator as manually submitted plans; unknown
capabilities, unsupported inputs, invalid dependencies, and unbounded plans are
rejected. A valid draft remains `awaiting_approval` until the owner separately
approves execution.

The optional `online.web_search` capability sends only the approved search query
and optional domain filters to OpenRouter. The current adapter uses Exa instant
mode, permits one search call and at most three results, caps retrieved text, and
returns citation URLs. It is not available in the capability catalog unless
explicitly enabled and configured. Search-provider charges may be separate from
model-token charges; no provider call is made by default. See OpenRouter's
[server web-search documentation](https://openrouter.ai/docs/guides/features/server-tools/web-search)
and [Responses API reference](https://openrouter.ai/docs/api_reference/responses/overview).

These provider calls are implemented by the server, not by local simulation
agents. The local-agent policy gate still requires those agents to compute
locally and have no API/network imports. The planner cannot create arbitrary
commands, paths, code, agent arguments, or new capabilities.

## Unauthorized (locked — this gate never unlocks these)

- Using anyone else's API keys, accounts, credentials, or tokens.
- Bypassing authentication, paywalls, license checks, rate limits, or other
  access controls on any AI service, database, codebase, or system.
- Accessing non-public systems/codebases — including anything reached with
  "stealth," spoofing, or credential-free probing of private endpoints.
- Copying or redistributing third-party code outside its license.
- Presenting gated-tool output as a way around an applicable usage policy
  (academic, employer, or platform). If a policy forbids a use, it stays forbidden
  regardless of this file.

## What the gate actually checks (`ai_usage_gate.py`)

1. **Source pin + license presence** — each external registry entry's upstream URL
   and 40-character commit in `external/LOCKFILE.md` must match the registry and
   checked-out Git `HEAD`; a root LICENSE/LICENCE/COPYING file must also exist.
   This checks the pinned source identity and license-file presence, not the terms
   of separately licensed assets or dependencies; those remain bound by their own
   provenance and terms.
2. **Secret scan** — local sources (root `*.py`/`*.md`, external clones excluded)
   contain no credential material (API-key-shaped strings, private-key blocks).
3. **Credential files** — no `.env`, `*.pem`/`*.key`, `id_rsa*`, or credential
   files anywhere in the workspace (`.git`/`external` excluded), except the one
   reviewed Keynote ZIP at `android-app/third_party/llama.cpp/docs/development/llama-star/idea-arch.key`.
   Its exact SHA-256 and archive shape are pinned in the gate; any changed bytes,
   unrelated `.key`, or `.pem` file remain a finding.
4. **Network dependence** — AST scan of local agents for network/API imports
   (`requests`, `urllib`, `socket`, `openai`, `anthropic`, …). Expected result:
   none — every local agent computes locally, which is what makes
   "authorized, no-account local use" literally true.

Report written to `results/ai_usage_report.md`. Exit code 0 = authorized usage
unlocked and no unauthorized-usage findings in the scanned scope. The gate
verifies this codebase only; it cannot attest to anything outside it.

## Spooner's rule of thumb

If using it needs someone else's permission, key, or a workaround to get in,
it's unauthorized — stop. If it's our code, public code under its license, or
public docs within terms, the gate says go.
