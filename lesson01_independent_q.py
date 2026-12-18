"""
Lesson 1 — Independent Q-Learning (the simplest Multi-Agent RL)

Run:  python3 lesson01_independent_q.py

Setup
-----
- 2 agents on a 4x4 grid. Each agent sees ONLY its own position (partial observability).
- Actions: 0=up, 1=down, 2=left, 3=right, 4=stay
- Shared (team) reward:
    +10  when BOTH agents are on the goal cell at the same time  -> episode ends
    -0.05 per step                                                -> encourages speed
    -1   if both agents land on the same non-goal cell           -> collision penalty
- No communication, no shared brain. Each agent keeps its own Q-table and learns alone,
  but both receive the *same* reward. This is Independent Q-Learning.

The core MARL problem you'll feel here:
  From Agent A's perspective, the environment includes Agent B — whose policy is
  changing while A learns. So A's world is NON-STATIONARY (unlike single-agent RL,
  where the MDP is fixed). It still works in this tiny, fully-cooperative task.
  Later lessons (centralized critic: MAPPO/MADDPG) exist largely to fix this.
"""

import random

# ----------------------------- Environment -----------------------------

W = H = 4
GOAL = (3, 3)                      # (x, y)
ACTIONS = ["up", "down", "left", "right", "stay"]
DELTAS = [(0, -1), (0, 1), (-1, 0), (1, 0), (0, 0)]
MAX_STEPS = 50


def encode(pos):
    x, y = pos
    return y * W + x


class CoopGridworld:
    def __init__(self):
        self.positions = [(0, 0), (0, 3)]

    def reset(self):
        # Random distinct starts, never on the goal.
        cells = [(x, y) for x in range(W) for y in range(H) if (x, y) != GOAL]
        self.positions = random.sample(cells, 2)
        return list(self.positions)  # each agent observes only its own entry

    def step(self, joint_action):
        """joint_action = (action_agent0, action_agent1) — taken simultaneously."""
        new_positions = []
        for (x, y), a in zip(self.positions, joint_action):
            dx, dy = DELTAS[a]
            nx = min(max(x + dx, 0), W - 1)   # walls: stay in place
            ny = min(max(y + dy, 0), H - 1)
            new_positions.append((nx, ny))
        self.positions = new_positions

        reward = -0.05
        done = False
        if all(p == GOAL for p in self.positions):
            reward, done = 10.0, True        # BOTH arrived -> team succeeds
        elif self.positions[0] == self.positions[1]:
            reward = -1.0                    # collision
        return list(self.positions), reward, done


# ----------------------------- Agent -----------------------------

class IndependentQAgent:
    """One tabular Q-learner. Knows nothing about the other agent."""

    def __init__(self, n_states=W * H, n_actions=len(ACTIONS),
                 alpha=0.2, gamma=0.95, epsilon=1.0):
        self.q = [[0.0] * n_actions for _ in range(n_states)]
        self.n_actions = n_actions
        self.alpha = alpha        # learning rate
        self.gamma = gamma        # discount factor
        self.epsilon = epsilon    # exploration rate (eps-greedy)

    def act(self, state, greedy=False):
        if not greedy and random.random() < self.epsilon:
            return random.randrange(self.n_actions)
        # argmax with random tie-breaking (important early on, when all Q = 0)
        best = max(self.q[state])
        return random.choice([a for a, v in enumerate(self.q[state]) if v == best])

    def learn(self, state, action, reward, next_state, done):
        target = reward if done else reward + self.gamma * max(self.q[next_state])
        self.q[state][action] += self.alpha * (target - self.q[state][action])


# ----------------------------- Training -----------------------------

def train(episodes=6000, seed=0):
    random.seed(seed)
    env = CoopGridworld()
    agents = [IndependentQAgent(), IndependentQAgent()]

    recent = []
    for ep in range(1, episodes + 1):
        # Decay exploration for BOTH agents together, linearly 1.0 -> 0.05
        eps = max(0.05, 1.0 - ep / episodes * 0.95)
        for a in agents:
            a.epsilon = eps

        obs = env.reset()
        total, done = 0.0, False
        for _ in range(MAX_STEPS):
            states = [encode(p) for p in obs]
            actions = [agents[i].act(states[i]) for i in range(2)]
            next_obs, reward, done = env.step(actions)

            # Both agents learn from the SAME shared reward (credit assignment problem:
            # who actually caused the +10? Neither knows. Try it — it works here anyway.)
            for i in range(2):
                agents[i].learn(states[i], actions[i], reward,
                                encode(next_obs[i]), done)
            obs, total = next_obs, total + reward
            if done:
                break

        recent.append((total, done))
        if ep % 1000 == 0:
            window = recent[-1000:]
            succ = sum(d for _, d in window) / len(window)
            avg_r = sum(r for r, _ in window) / len(window)
            print(f"ep {ep:5d}  eps={eps:.2f}  success(last 1000)={succ:5.0%}  avg_reward={avg_r:+.2f}")

    return env, agents


def evaluate(env, agents, episodes=200, seed=123):
    """Greedy (epsilon=0) evaluation — this measures what was actually learned."""
    random.seed(seed)
    successes = 0
    example_trace = None

    for ep in range(episodes):
        obs = env.reset()
        trace = [tuple(obs)]
        done = False
        for _ in range(MAX_STEPS):
            actions = [agents[i].act(encode(obs[i]), greedy=True) for i in range(2)]
            obs, _, done = env.step(actions)
            trace.append(tuple(obs))
            if done:
                break
        successes += done
        if ep == 0:
            example_trace = trace

    print(f"\nGreedy evaluation: {successes}/{episodes} episodes succeeded "
          f"({successes / episodes:.0%})")
    print("\nOne greedy episode  (Agent0 , Agent1)   goal = (3,3):")
    for t, positions in enumerate(example_trace):
        print(f"  step {t:2d}: {positions}")
    return successes / episodes


if __name__ == "__main__":
    print("Lesson 1 — Independent Q-Learning, cooperative gridworld")
    print("=" * 60)
    env, agents = train()
    rate = evaluate(env, agents)

    # Learned greedy policy: action per cell, per agent (should point at the goal)
    for i, agent in enumerate(agents):
        print(f"\nAgent {i} greedy policy (rows y=0..3):")
        for y in range(H):
            row = []
            for x in range(W):
                a = agent.act(encode((x, y)), greedy=True)
                row.append("GOAL" if (x, y) == GOAL else ACTIONS[a][:4].ljust(4))
            print("  " + " | ".join(row))

    print("\n" + "=" * 60)
    if rate > 0.8:
        print("RESULT: coordination learned — both agents independently learned")
        print("'go to the goal and stay there'. Next: MAPPO (centralized critic).")
    else:
        print("RESULT: not converged yet — try more episodes / tweak alpha, epsilon decay.")
