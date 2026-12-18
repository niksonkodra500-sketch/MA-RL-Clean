# rl-protocol-v1 run summary

- master_seed: `0`  |  git: `uncommitted`
- config: `config.json` (frozen at P1)  |  metrics: `metrics.jsonl`

| stage | verdict | held-out success | best selection | stopped | episodes |
|-------|---------|------------------|----------------|---------|----------|
| single | **PASS** | 100% | 100% | converged: 98% x3 at ep 500 | 500 |
| multi | **PASS** | 100% | 100% | converged: 98% x3 at ep 1000 | 1000 |

Headline numbers are held-out (P7, seed never used for selection/stopping).
Selection-eval curve and best-checkpoint weights are in this directory.
