# Agent Work Protocol

This file sets the default collaboration workflow for AI assistants and other contributors working in this repository. It is guidance for project work, not executable code, a new capability, or permission to use external services.

The supplied multi-agent orchestrator sketch is **reference material only**. Its role decomposition and review ideas are adapted here; the API-backed implementation is not installed or part of the MARL runtime.

## Follow the repository's existing boundaries

- [`AI_USAGE.md`](AI_USAGE.md) defines authorization, security, external-source, and AI-use boundaries. This protocol cannot loosen them.
- [`PROTOCOL.md`](PROTOCOL.md) is the frozen RL train/evaluate/report procedure (P0–P7). Do not treat it as a general agent-work guide or change its experimental rules to improve a result after seeing held-out data.
- [`CODEBASE.md`](CODEBASE.md) and [`external/LOCKFILE.md`](external/LOCKFILE.md) describe the local agent registry and external source pins/licenses. Preserve their provenance and license requirements.
- Existing tests, readiness checks, and source documentation are evidence about the code. Agent agreement or a critique is not a substitute for them.

## Collaboration roles

For the current four-agent project group, use these default responsibilities:

| Role | Default focus |
|---|---|
| **Lux** | Architecture, priorities, scope, and design trade-offs |
| **Vayne** | Implementation, tests, regressions, and failure analysis |
| **Kalista** | Documentation, usability, and contributor-facing clarity |
| **Coordinator / integrator** | Task definition, cross-role discussion, integration, final diff, and verification |

Roles are starting points, not silos. For substantial work, each role should share concise findings with the others before implementation and request a challenge or review where another role has relevant expertise. If an agent is unavailable, the coordinator covers the gap.

## Working sequence

1. **Orient.** Check the branch and working tree, then read the relevant project docs and nearby implementation/tests. State the intended outcome and constraints before changing files.
2. **Plan and divide.** For non-trivial work, define acceptance criteria and assign small, bounded tasks that can be pursued independently. Agree file ownership first; avoid concurrent edits to the same file. Share useful discoveries, assumptions, and blockers across roles.
3. **Design before implementation.** Ask the architecture role to identify affected components, invariants, and the smallest viable change. Resolve material design disagreements before merging parallel work.
4. **Implement and test.** Make reviewable changes. The implementation role should add or update focused tests for changed behavior and report exact commands and outcomes. Do not silently broaden scope to unrelated cleanup.
5. **Challenge the result.** Have a different role inspect consequential changes for edge cases, security boundaries, regressions, and unsupported claims. Treat this as a prompt to verify—not as proof that the change is correct.
6. **Integrate and report.** The coordinator resolves conflicts, reviews the complete diff, checks documentation links and test results, and reports what changed, what was verified, and any remaining uncertainty.

For small, isolated changes, use the same checks without forcing a multi-agent workflow.

## MARL and experiment safeguards

- Keep experiments reproducible and follow the existing P0–P7 pipeline in [`PROTOCOL.md`](PROTOCOL.md). Preserve frozen configs, seed separation, checkpoint selection, and held-out evaluation.
- Never tune against held-out results or present selection metrics as held-out verdicts. If an experimental protocol changes, document the rationale and update relevant tests and reporting together.
- Distinguish measured results from hypotheses. Include seed counts, evaluation setup, and known limitations when making performance claims.
- Do not overwrite recorded results or generated artifacts unrelated to the task.

## AI, tools, and persistence

- The attached orchestrator imports `openai` and makes provider calls. Do not add it as a root Python agent or weaken `ai_usage_gate.py` to admit it: the repository's local-agent policy requires local computation without API/network imports. Any future provider-backed feature needs a separate, explicit design and review under `AI_USAGE.md`.
- Agent spawning, shared notes, consensus, or adversarial critique are collaboration techniques only. They do not grant access, establish independent truth, or authorize external calls, costs, credential use, or changes outside the existing project controls.
- Keep decisions, evidence, and reusable project lessons in reviewable project artifacts such as tests or documentation after human review. Do not silently persist prompts, user data, or unverified model-generated heuristics as project memory.
- Follow the existing execution sandbox and approval boundaries. Do not bypass a failed gate, license check, authentication control, or applicable usage policy.

## Verification guide

Choose checks based on the files changed and report what ran:

- Python logic: run the closest regression/test scripts and syntax checks where applicable.
- Local agent registry or AI-use policy: run `python3 agent_codebase.py authorize` and the relevant gate/regression checks.
- Android readiness or provenance: run `python3 tools/readiness_attestation.py` and the focused regression scripts affected by the change.
- RL experiment code: run the relevant focused check, then the appropriate `rl_protocol.py` mode when a full experiment result is claimed; distinguish smoke tests from full runs.

If a check is expensive, unavailable, or unsafe in the current environment, say so and provide the exact reason rather than implying it passed.
