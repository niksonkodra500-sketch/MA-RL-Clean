"""
Lesson 2 — Breaking Independent Q-Learning (on purpose)

Run:  python3 lesson02_breaking_it.py

Lesson 1's agents succeeded at 100%. Same algorithm, same hyperparameters —
now we change ONE thing at a time in the environment/reward/observation and
watch coordination collapse. Each failure maps to a core MARL concept:

  A baseline             shared reward, `stay` allowed, fixed goal     -> ~100%
  B no `stay` action     shared reward, interior goal, must keep moving -> sync problem
  C individual reward    +10 for arriving yourself, nothing for waiting -> credit assignment
  D hidden goal          goal random each episode, agents can't see it  -> partial observability
  E observed goal        same as D, but goal is in the observation      -> back to ~100%

Notes
- Goal is interior (2,2), not the corner from Lesson 1. In a corner, bumping
  into the wall is a free `stay`, which would cheat experiment B.
- Every config runs 5 seeds x 200 greedy eval episodes. In MARL a single seed
  is anecdote, not evidence — watch config C's variance.
- An earlier variant (a tempting "+4 decoy goal" next to the real "+10 goal")
  did NOT break tabular Q-learning; it still found the +10. Honest negative
  result: not every textbook failure mode shows up in every toy env.
"""

import random
import statistics

W = H = 4
FIXED_GOAL = (2, 2)
CORNERS = [(0, 0), (3, 0), (0, 3), (3, 3)]
MAX_STEPS = 50
EPISODES = 6000
DELTAS_ALL = [(0, -1), (0, 1), (-1, 0), (1, 0), (0, 0)]  # up down left right stay


class Agent:
    def __init__(self, n_states, n_actions, alpha=0.2, gamma=0.95):
        self.q = [[0.0] * n_actions for _ in range(n_states)]
        self.n_actions = n_actions
        self.alpha, self.gamma = alpha, gamma
        self.epsilon = 1.0

    def act(self, state, greedy=False):
        if not greedy and random.random() < self.epsilon:
            return random.randrange(self.n_actions)
        best = max(self.q[state])
        return random.choice([a for a, v in enumerate(self.q[state]) if v == best])

    def learn(self, s, a, r, ns, done):
        target = r if done else r + self.gamma * max(self.q[ns])
        self.q[s][a] += self.alpha * (target - self.q[s][a])


def run_one(seed, *, stay=True, reward_mode="shared", goal_mode="fixed"):
    """Train 2 independent Q-agents under one config, return greedy success rate."""
    random.seed(seed)
    deltas = DELTAS_ALL if stay else DELTAS_ALL[:4]
    # Observation: own position (+ goal index only in 'observed_random').
    # 'hidden_random' uses the same state encoding as 'fixed' — the goal is aliased away.
    n_states = W * H * (4 if goal_mode == "observed_random" else 1)
    agents = [Agent(n_states, len(deltas)), Agent(n_states, len(deltas))]

    def encode(pos, goal_idx):
        base = pos[1] * W + pos[0]
        return base * 4 + goal_idx if goal_mode == "observed_random" else base

    def sample_goal():
        if goal_mode == "fixed":
            return FIXED_GOAL, 0
        idx = random.randrange(4)
        return CORNERS[idx], idx

    def reset(goal):
        cells = [(x, y) for x in range(W) for y in range(H) if (x, y) != goal]
        return random.sample(cells, 2)

    def step(pos, acts, goal):
        nxt = []
        for (x, y), a in zip(pos, acts):
            dx, dy = deltas[a]
            nxt.append((min(max(x + dx, 0), W - 1), min(max(y + dy, 0), H - 1)))
        both_on_goal = all(p == goal for p in nxt)
        rewards = [-0.05, -0.05]
        if reward_mode == "shared":
            if both_on_goal:
                rewards = [10.0, 10.0]
            elif nxt[0] == nxt[1]:
                rewards = [-1.0, -1.0]
        elif reward_mode == "individual_arrival":
            for i in range(2):
                if nxt[i] == goal and pos[i] != goal:
                    rewards[i] = 10.0          # rewarded for arriving — even if partner is nowhere near
            if nxt[0] == nxt[1] and not both_on_goal:
                rewards = [-1.0, -1.0]
        return nxt, rewards, both_on_goal

    # ---- training ----
    for ep in range(1, EPISODES + 1):
        eps = max(0.05, 1.0 - ep / EPISODES * 0.95)
        for ag in agents:
            ag.epsilon = eps
        goal, gi = sample_goal()
        pos = reset(goal)
        for _ in range(MAX_STEPS):
            states = [encode(pos[i], gi) for i in range(2)]
            acts = [agents[i].act(states[i]) for i in range(2)]
            npos, rewards, done = step(pos, acts, goal)
            for i in range(2):
                agents[i].learn(states[i], acts[i], rewards[i], encode(npos[i], gi), done)
            pos = npos
            if done:
                break

    # ---- greedy evaluation (team success = both on goal simultaneously) ----
    random.seed(1000 + seed)
    successes = 0
    for _ in range(200):
        goal, gi = sample_goal()
        pos = reset(goal)
        for _ in range(MAX_STEPS):
            acts = [agents[i].act(encode(pos[i], gi), greedy=True) for i in range(2)]
            pos, _, done = step(pos, acts, goal)
            if done:
                successes += 1
                break
    return successes / 200


CONFIGS = [
    ("A baseline: shared, stay, fixed goal",        dict()),
    ("B no-stay (must keep moving)",                dict(stay=False)),
    ("C individual arrival reward",                 dict(reward_mode="individual_arrival")),
    ("D hidden random goal (unobservable)",         dict(goal_mode="hidden_random")),
    ("E observed random goal",                      dict(goal_mode="observed_random")),
]

TAKEAWAY = {
    "A": "works: go to goal + stay there is a stable joint convention",
    "B": "FAIL: first arrival can't wait; bouncing in/out must sync by luck (phase unknown — partner unobserved)",
    "C": "FAIL: reward pays for arriving, not for supporting the team; waiting is never reinforced. High seed variance",
    "D": "FAIL: same observation needs different actions under different hidden goals -> Q averages them away (state aliasing)",
    "E": "works: identical env to D, only the observation changed. Information, not algorithm, was the bottleneck",
}

if __name__ == "__main__":
    print("Lesson 2 — same Independent Q-Learning, one change at a time")
    print(f"({EPISODES} train episodes/config, 5 seeds, 200 greedy eval episodes/seed)")
    print("=" * 78)
    for name, cfg in CONFIGS:
        rates = [run_one(seed=s, **cfg) for s in range(5)]
        key = name.split()[0]
        print(f"{name:42s} mean={statistics.mean(rates):5.0%}  "
              f"range=[{min(rates):.0%}..{max(rates):.0%}]  per-seed={[round(r*100) for r in rates]}")
        print(f"{'':42s} -> {TAKEAWAY[key]}")
    print("=" * 78)
    print("Moral: MARL failures are usually structural (reward / observation / action")
    print("space), not tuning failures. Later designs — CTDE critics, value")
    print("decomposition, communication — each attack one row of this table.")
