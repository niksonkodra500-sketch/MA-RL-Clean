# RL Protocol v1 — frozen train/evaluate/report pipeline

One protocol for every lesson, so results are comparable and reproducible.
Implemented in `rl_protocol.py`; activated with:

```bash
python3 rl_protocol.py --activate            # full run (single + multi-agent stages)
python3 rl_protocol.py --activate --quick    # smoke test, reduced budgets
python3 rl_protocol.py                       # print this protocol, run nothing
```

## Phases

| Phase | Name | Rule |
|-------|------|------|
| P0 | **Preflight** | Record Python/NumPy versions. Determinism gate: greedy evaluation with a fixed seed must reproduce exactly on a second call, else abort. (Lesson 4's frozen-46% eval bug is why this gate exists.) |
| P1 | **Config freeze** | All hyperparameters, budgets, and seeds are written to `config.json` *before* training and never mutated during the run. SHA-256 of the code files is recorded in the manifest. |
| P2 | **Collect** | Behaviour policy only: ε-greedy, ε decays `1.0 → 0.05` over the first 70% of the episode budget. No test data is touched here. |
| P3 | **Store** | Every transition `(s, a, r, s', terminal)` goes to replay. Terminal = true MDP terminal (goal reached), **not** time-limit truncation — truncated steps still bootstrap. |
| P4 | **Update** | Double-DQN: online net selects `a'`, soft-target net (τ=0.005) evaluates it; Adam on TD MSE; one gradient step per env step after warmup. |
| P5 | **Evaluate (selection)** | Greedy, fixed paired seed (`eval_selection`) every `eval_every` episodes, same starts for every eval point — comparisons across time are paired, not resampled luck. |
| P6 | **Checkpoint** | Best-on-selection weights are snapshotted in memory and persisted (`best_policy.npz`). Convergence stop: `eval_success ≥ 0.98` for 3 consecutive selection evals → stop early, restore best. |
| P7 | **Report (held-out)** | Final verdict on a **held-out seed never used for selection or stopping** (500 episodes). PASS if held-out success ≥ 0.95 per stage. Summary written to `summary.md` + `metrics.jsonl`. |

## Seed discipline

Separate RNG streams, never shared: `env`, `agent_i`, `replay` (inside agent),
`eval_selection`, `eval_heldout`. Changing the master `--seed` changes all derived
streams deterministically (`seed + offsets`), so a rerun with the same seed and
config reproduces the run bit-for-bit on the same NumPy version.

## Stopping and selection rules (frozen at P1)

- **Budget:** max episodes per stage (single 800, multi 3000; `--quick` shrinks both).
- **Early stop:** 3 consecutive selection evals ≥ 0.98 → converged, stop.
- **Selection:** highest selection-eval success wins; ties → earliest checkpoint
  (least training, simplest explanation).
- **Verdict:** held-out (P7) ≥ 0.95 → PASS. Selection numbers never appear as
  the headline result.

## Artifacts (per run, `--outdir`, default `results/protocol_run/`)

| File | Contents |
|------|----------|
| `config.json` | Frozen config: hyperparams, seeds, versions, code hashes, git HEAD |
| `metrics.jsonl` | One row per selection eval: episode, ε, train success, eval success, TD loss, elapsed |
| `best_policy.npz` | Best-checkpoint weights for every agent, both stages |
| `training_curve.svg` | Multi-agent selection-eval success curve |
| `summary.md` | Verdict per stage (held-out), stopping reason, artifact index |

## Why a protocol at all

Lessons 1–4 each invented their own loop. That makes cross-lesson claims
("neural beat tabular", "self-play overfits") rest on mismatched evaluation.
Under this protocol, a lesson is a *config* (env + agents + reward), and the
loop, seeds, stopping, selection, and reporting are identical — differences in
outcome are attributable to the config, not the harness.
