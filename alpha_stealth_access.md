# Alpha Stealth ACCESS — worldwide public recon report

Activated against **public** worldwide sources only (official docs, papers' public
code, GitHub API/raw files). No private systems, credentials, or unauthorized
access of any kind. Accessed 2026-12-15. Our local system under upgrade:
`alpha_stealth.py` (intruder vs cone-vision guard patrols, BFS P0 gate,
exhaustive certification) running under RL Protocol discipline.

## Access log (what was actually fetched)

| # | Source | URL | Verification |
|---|--------|-----|--------------|
| 1 | Farama **MPE2 `simple_tag_v4`** docs | https://mpe2.farama.org/environments/simple_tag/ | Fetched full doc page |
| 2 | **ViPER** (CoRL 2024) repo README | https://github.com/marmotlab/ViPER | Fetched raw README |
| 3 | OpenAI **Hide-and-Seek** (emergent tool use) | https://openai.com/index/emergent-tool-use/ | Fetched official blog |
| 4 | OpenAI emergence environments (archived) | https://github.com/openai/multi-agent-emergence-environments | Fetched raw README |
| 5 | **Multi-UAV Pursuit-Evasion** (thu-uav) README | https://github.com/thu-uav/Multi-UAV-pursuit-evasion | Fetched raw README (head) |
| 6 | GitHub API search: `pursuit evasion reinforcement learning` (26 repos), `multi-agent reinforcement learning stealth` (1 repo) | https://api.github.com/search/repositories | Search metadata only — leads below are marked as such |

Note: the generic web-search backend returned HTTP 403 during this activation;
all evidence above comes from direct fetches of the sources listed. One GitHub
API listing call hit the unauthenticated rate limit and was replaced by raw-file
and docs fetches. Repos marked **lead** were not fetched in depth.

## Worldwide systems mapped to Alpha Stealth

### 1. MPE2 `simple_tag_v4` — the benchmark-grade version of our mission (Farama)

Predator–prey: 1 good agent (faster, −10 per collision with adversaries) vs
3 slower adversaries (+10 per collision), 2 obstacles, 25-cycle episodes,
discrete or continuous actions. Features that map directly onto our gaps:

- **Partial observability, production-grade:** `radius` hides entities outside a
  shared observation radius; `num_agent_neighbors`/`num_landmark_neighbors` cap
  counts nearest-first; `knn_mode="compact"` (visible entities packed into slots)
  vs `"masked"` (stable slots, hidden entities zeroed). Our sensor (guard visible
  within distance 3, else a sentinel) is exactly the *masked* philosophy —
  stable slots beat shifting compacted slots for a fixed-size policy input.
- **Curriculum:** prey speed stages 50% → 75% → 100% (`advance_curriculum()`),
  the benchmark analogue of our A_vert → D_fast speed jump.
- **Obstacles + boundary penalty** instead of our shadow cells: physical blocking
  vs informational hiding. Both are "the guard can't use what it can't sense".

Import path when we reach the PettingZoo/MPE lesson: `from mpe2 import simple_tag_v4`
(MPE2 split out of PettingZoo into its own Farama package).

### 2. ViPER (CoRL 2024) — the guard's-eye view of stealth

Visibility-based pursuit–evasion where a *team of searchers* cooperatively clears
an environment: contaminated (possibly-occupied) space shrinks to cleared space
as frontiers expand, searching for a worst-case evader. This is Alpha Stealth
inverted: our intruder survives inside the guards' contaminated set.

- **Belief state, not positions:** ViPER agents act on a cleared/contaminated
  map, not on true evader position. Our guard is a scripted patrol with a cone;
  a belief-state guard (patrol reacts to last-seen cell, revisits uncleared
  areas) is the natural adversarial upgrade (see U2 below).
- **Worst-case evader evaluation** mirrors our exhaustive all-phases
  certification: measure against the hardest opponent, not the average one.
- MIT-licensed public code + pretrained models per repo README; PyTorch/Ray stack
  (heavier than our stdlib mission — study the formulation, don't vendor blindly).

### 3. OpenAI Hide-and-Seek (2019) — stealth learned at scale, self-play autocurriculum

Hiders avoid seeker line-of-sight; seekers keep hiders in vision; team rewards
±1; hiders get a preparation phase while seekers are immobilized; objects can be
grabbed/locked; rooms/walls randomly generated. Six emergent strategy stages
(camera/room defence, ramp building, box locking counterstrategies…) arose from
co-adaptation alone.

Direct protocol confirmations:

- **Line-of-sight gating = our cone.** Entities out of line-of-sight are masked
  from the policy — the same informational hiding as our sensor limit/shadows,
  at physics scale.
- **Privileged critic:** policies act on masked observations while the value
  function may use obscured information during training — CTDE, the exact design
  our roadmap reaches next (MAPPO lesson). Hide-and-Seek is prior evidence the
  pattern works for stealth games.
- **Self-play + population evaluation (Elo, transfer tests):** our Lesson 3
  finding (self-play partners flatter each other; cross-play vs unseen opponents
  is the evidence) is the same lesson, learned at far larger scale. Their
  transfer-task suite is the P7 held-out idea, generalized.
- Public environment-generation code is archived as-is (Python 3.6 era, MuJoCo
  worldgen): cite/study, budget real porting effort before running.

### 4. Multi-UAV Pursuit-Evasion (thu-uav, MIT) — generating the patrols we hand-wrote

Multi-UAV capture in unknown environments (Isaac Sim/OmniDrones based): system-ID
quadrotor dynamics, an **Adaptive Environment Generator** that auto-generates
training tasks, an evader-prediction network, two-stage reward refinement,
zero-shot transfer to real quadrotors.

- **Adaptive task generation** is the industrial version of our hand-made A/B/D
  patrol set (U4 below): sample patrols procedurally instead of enumerating three.
  Our P0 BFS gate is cheap on a 6×6 grid, so every generated patrol can be
  solvability-certified before entering training — a luxury continuous sims lack.
- **Evader prediction** = learning the guard heading/intent (our heading sensor,
  learned instead of sensed) — and, mirrored, a guard that predicts the intruder.

### 5. Leads (search metadata only — not fetched in depth)

| Lead | Signal | Why it matters | Caution |
|------|--------|----------------|---------|
| EPG_code — Equilibrium Policy Generalization (repo description claims NeurIPS 2025) | Cross-graph zero-shot generalization in pursuit–evasion | Directly addresses our Lesson-6 geometry overfit (A→D transfers, A→B fails) | Claim from repo description via search API; verify paper/code before citing as fact |
| MARL-StealthSwarm-3D | Name-match: stealth swarm infiltration, radar RCS/SNR probabilistic detection (description) | Probabilistic detection = stealth beyond binary cones (U5) | Brand-new tiny repo (0 stars at access); unverified claims, treat as idea source only |
| Grid DQL pursuit–evasion with obstacles (older GitHub repos) | Zero-sum grid chase, unknown map, neighbours as capture | Closest toy-scale analogue to Alpha Stealth | No license in metadata → study ideas only, do not copy code |

License discipline for all of the above: check each repo's LICENSE before reuse
(ViPER and Multi-UAV state MIT; others vary / unspecified).

## Gap analysis: Alpha Stealth (local) vs worldwide systems

| Dimension | Local Alpha Stealth | Worldwide reference | Gap |
|-----------|---------------------|---------------------|-----|
| Observation | Guard pos iff dist ≤ 3 (masked sentinel), ± heading | MPE2 radius + kNN masked/compact; Hide&Seek LOS masking; ViPER belief map | Adopt MPE2 vocabulary; belief-state guard is the big missing piece |
| Adversary | 3 scripted patrols (A/B/D) | Learning seekers (Hide&Seek self-play), clearing teams (ViPER), adaptive generator (UAV) | Guards never learn — self-play guard is U3 |
| Detection | Binary cone + shadows (BFS-certified 26/26) | LOS raycasts (Hide&Seek), collision (MPE2), SNR-probabilistic (StealthSwarm lead) | Binary cone is clean but brittle; probabilistic version changes P0 to reachability probability |
| Curriculum | Manual patrol set + speeds | MPE2 speed stages; UAV adaptive generation | Procedural patrol generator + per-sample BFS gate (U4) |
| Evaluation | Exhaustive phases (exact, small) | Elo/population + transfer tests (Hide&Seek); worst-case evader (ViPER) | Ours is stronger per-config; theirs scales. Population eval needed once guards learn |
| Transfer | Specialist geometry overfit measured (A→B 0/10) | EPG zero-shot claim (lead) | Zero-shot patrol/graph transfer is the open research-shaped gap |

## Upgrade roadmap opened by this access (ordered)

- **U1 — MPE2-shaped observation contract.** Rename/align our sensor to
  radius + masked stable slots (it already behaves that way); when the
  PettingZoo/MPE lesson lands, Alpha Stealth becomes a `simple_tag` variant
  config, not a separate universe.
- **U2 — Reactive belief guard.** Guard patrols waypoints but diverts to the
  intruder's last-seen cell for N steps (ViPER contamination, grid-scale).
  P0 BFS state must then include guard memory — still finite, still gated.
- **U3 — Learning guard (self-play league).** Train the guard's patrol policy
  against frozen intruder snapshots and vice versa, cross-play matrix per
  Lesson 3, CTDE critic per Hide&Seek precedent. This is the natural MAPPO
  application — stealth, not a generic gridworld.
- **U4 — Procedural patrol generator.** Sample random waypoint patrols per
  episode (UAV-style), BFS-certify each sample at P0, train the generalist on
  the stream instead of three hand-written loops.
- **U5 — Probabilistic detection.** Replace the binary cone with distance-based
  detection probability (StealthSwarm lead); P0 becomes "safe-route probability
  ≥ threshold" and certification becomes statistical — protocol extension, not
  a rewrite.

## Reproduce the local baseline

```bash
python3 alpha_stealth.py        # P0 BFS gate + specialist/generalist certification (~4s)
python3 rl_protocol.py --activate
```
