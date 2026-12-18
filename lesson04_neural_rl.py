"""
Lesson 4 — ACTIVATED: neural Reinforcement Learning (DQN), single -> multi-agent

Run:  python3 lesson04_neural_rl.py            # full training (a few minutes)
      python3 lesson04_neural_rl.py --quick    # smoke test (seconds)
Requires: numpy  (apt install python3-numpy  |  pip install numpy)

What "activation" adds over the tabular lessons — the full deep-RL stack, from scratch:
  [x] Neural Q-function        MLP: obs(20) -> 64 -> 64 -> Q(5 actions), manual backprop
  [x] Experience replay        circular buffer, uniform minibatch sampling (breaks correlation)
  [x] Target network           soft-updated copy (tau=0.005) for stable bootstrap targets
  [x] Double DQN               online net picks next action, target net prices it (less overestimation)
  [x] Adam optimizer           hand-rolled, on the MSE TD loss
  [x] eps-greedy -> greedy     epsilon decays 1.0 -> 0.05 over training; periodic greedy evaluation

Stage 1: single agent learns to reach a random corner goal (observation = own pos + goal).
Stage 2: TWO independent DQN agents, shared team reward (both must co-occupy the goal),
         each seeing only its own position + goal. Independent DQN = Lesson 1's algorithm
         with neural Q-tables — same credit-assignment/non-stationarity caveats apply.

Outputs (into ./results/ by default):
  training_log.csv        per-evaluation metrics (success, reward, TD loss, epsilon)
  training_curve.svg      greedy team-success curve over training
  policy_weights.npz      trained network weights (reloadable with numpy)

State encoding (dim 20): one-hot own position (16 cells of 4x4) + one-hot goal corner (4).
Actions: 0=up 1=down 2=left 3=right 4=stay.  Corner goals per episode, observed.
"""

import argparse
import csv
import os
import time

import numpy as np

W = H = 4
CORNERS = [(0, 0), (3, 0), (0, 3), (3, 3)]
DELTAS = [(0, -1), (0, 1), (-1, 0), (1, 0), (0, 0)]
ACTION_LETTERS = ["U", "D", "L", "R", "S"]
OBS_DIM = 16 + 4
N_ACTIONS = 5
MAX_STEPS = 20


# ------------------------------- neural net -------------------------------

class MLP:
    def __init__(self, sizes, rng):
        self.params = []  # list of [W, b]
        for fan_in, fan_out in zip(sizes[:-1], sizes[1:]):
            Wm = rng.normal(0, np.sqrt(2.0 / fan_in), size=(fan_in, fan_out)).astype(np.float64)
            self.params.append([Wm, np.zeros(fan_out)])

    def forward(self, x, cache=False):
        acts, pres = [x], []
        a = x
        for i, (Wm, b) in enumerate(self.params):
            z = a @ Wm + b
            pres.append(z)
            a = z if i == len(self.params) - 1 else np.maximum(z, 0)  # ReLU hidden, linear out
            acts.append(a)
        return (a, acts, pres) if cache else a

    def backward(self, acts, pres, d_out):
        grads = [None] * len(self.params)
        dz = d_out
        for i in reversed(range(len(self.params))):
            Wm, _ = self.params[i]
            grads[i] = [acts[i].T @ dz, dz.sum(axis=0)]
            if i > 0:
                dz = (dz @ Wm.T) * (pres[i - 1] > 0)
        return grads

    def copy_from(self, other):
        self.params = [[Wm.copy(), b.copy()] for Wm, b in other.params]


class Adam:
    def __init__(self, params, lr=1e-3, b1=0.9, b2=0.999, eps=1e-8):
        self.m = [[np.zeros_like(p) for p in layer] for layer in params]
        self.v = [[np.zeros_like(p) for p in layer] for layer in params]
        self.lr, self.b1, self.b2, self.eps, self.t = lr, b1, b2, eps, 0

    def step(self, params, grads):
        self.t += 1
        for li, layer in enumerate(params):
            for j, p in enumerate(layer):
                g = grads[li][j]
                self.m[li][j] = self.b1 * self.m[li][j] + (1 - self.b1) * g
                self.v[li][j] = self.b2 * self.v[li][j] + (1 - self.b2) * g * g
                mhat = self.m[li][j] / (1 - self.b1 ** self.t)
                vhat = self.v[li][j] / (1 - self.b2 ** self.t)
                p -= self.lr * mhat / (np.sqrt(vhat) + self.eps)  # in-place: target copy unaffected


# ------------------------------- DQN agent -------------------------------

class Replay:
    def __init__(self, capacity, obs_dim, rng):
        self.s = np.zeros((capacity, obs_dim), dtype=np.float32)
        self.ns = np.zeros((capacity, obs_dim), dtype=np.float32)
        self.a = np.zeros(capacity, dtype=np.int64)
        self.r = np.zeros(capacity, dtype=np.float32)
        self.d = np.zeros(capacity, dtype=np.float32)  # 1.0 if truly terminal (success)
        self.cap, self.ptr, self.size, self.rng = capacity, 0, 0, rng

    def add(self, s, a, r, ns, done):
        self.s[self.ptr], self.ns[self.ptr] = s, ns
        self.a[self.ptr], self.r[self.ptr], self.d[self.ptr] = a, r, float(done)
        self.ptr = (self.ptr + 1) % self.cap
        self.size = min(self.size + 1, self.cap)

    def sample(self, batch):
        idx = self.rng.integers(0, self.size, batch)
        return self.s[idx], self.a[idx], self.r[idx], self.ns[idx], self.d[idx]


class DQNAgent:
    def __init__(self, seed, hidden=64, batch=32, lr=1e-3, gamma=0.95, warmup=500, tau=0.005):
        self.rng = np.random.default_rng(seed)
        self.online = MLP([OBS_DIM, hidden, hidden, N_ACTIONS], self.rng)
        self.target = MLP([OBS_DIM, hidden, hidden, N_ACTIONS], self.rng)
        self.target.copy_from(self.online)
        self.adam = Adam(self.online.params, lr=lr)
        self.replay = Replay(20000, OBS_DIM, self.rng)
        self.batch, self.gamma, self.warmup, self.tau = batch, gamma, warmup, tau
        self.eps = 1.0

    def act(self, obs, greedy=False):
        if not greedy and self.rng.random() < self.eps:
            return int(self.rng.integers(N_ACTIONS))
        q = self.online.forward(obs.reshape(1, -1))[0]
        return int(np.argmax(q))  # deterministic greedy (ties -> first action; fine post-training)

    def train_step(self):
        if self.replay.size < self.warmup:
            return None
        s, a, r, ns, d = self.replay.sample(self.batch)
        q_pred, acts, pres = self.online.forward(s.astype(np.float64), cache=True)
        # Double DQN: online net chooses a' = argmax Q(s'), target net evaluates it.
        next_a = np.argmax(self.online.forward(ns.astype(np.float64)), axis=1)
        next_q = self.target.forward(ns.astype(np.float64))[np.arange(len(a)), next_a]
        y = r + self.gamma * (1.0 - d) * next_q

        dq = np.zeros_like(q_pred)
        td = q_pred[np.arange(len(a)), a] - y
        dq[np.arange(len(a)), a] = 2.0 * td / len(a)
        self.adam.step(self.online.params, self.online.backward(acts, pres, dq))

        for (tw, tb), (ow, ob) in zip(self.target.params, self.online.params):  # soft update
            tw *= (1 - self.tau); tw += self.tau * ow
            tb *= (1 - self.tau); tb += self.tau * ob
        return float(np.mean(td ** 2))


# ------------------------------- environment -------------------------------

def make_obs(pos_idx, goal_idx):
    o = np.zeros(OBS_DIM, dtype=np.float32)
    o[pos_idx] = 1.0
    o[16 + goal_idx] = 1.0
    return o


class GridEnv:
    """n_agents=1: reach goal. n_agents=2: shared reward, BOTH must co-occupy goal."""

    def __init__(self, n_agents, seed):
        self.n = n_agents
        self.rng = np.random.default_rng(seed)

    def _sample(self):
        gi = int(self.rng.integers(4))
        goal = CORNERS[gi]
        cells = [i for i in range(16) if (i % 4, i // 4) != goal]
        starts = self.rng.choice(cells, size=self.n, replace=False)
        positions = [(int(i % 4), int(i // 4)) for i in starts]
        return positions, goal, gi

    def reset(self):
        self.positions, self.goal, self.gi = self._sample()
        return [make_obs(p[1] * 4 + p[0], self.gi) for p in self.positions]

    def step(self, actions):
        new_pos = []
        for (x, y), a in zip(self.positions, actions):
            dx, dy = DELTAS[a]
            new_pos.append((min(max(x + dx, 0), 3), min(max(y + dy, 0), 3)))
        self.positions = new_pos
        on_goal = [p == self.goal for p in new_pos]
        if self.n == 1:
            if on_goal[0]:
                return self._obs(), [10.0], True, True
            rewards = [-0.05]
        else:
            if all(on_goal):
                return self._obs(), [10.0, 10.0], True, True
            rewards = [-1.0, -1.0] if new_pos[0] == new_pos[1] else [-0.05, -0.05]
        return self._obs(), rewards, False, False

    def _obs(self):
        return [make_obs(p[1] * 4 + p[0], self.gi) for p in self.positions]


# ------------------------------- training -------------------------------

def evaluate(env, agents, episodes, seed=12345):
    env.rng = np.random.default_rng(seed)  # paired starts for every evaluation point
    successes = 0
    for _ in range(episodes):
        obs = env.reset()
        for _ in range(MAX_STEPS):
            obs, _, done, success = env.step([agents[i].act(obs[i], greedy=True) for i in range(env.n)])
            if success:
                successes += 1
                break
            if done:
                break
    return successes / episodes


def train_stage(label, n_agents, episodes, seed, log_every, eval_eps):
    print(f"\n{'=' * 72}\n{label}  ({episodes} episodes, {n_agents} independent DQN agent(s))")
    print("components active: replay buffer | Double-DQN target net | Adam | eps decay 1.0 -> 0.05")
    env = GridEnv(n_agents, seed)
    agents = [DQNAgent(seed=seed + 100 * i) for i in range(n_agents)]
    history = []
    win_success, win_reward, win_loss, win_loss_n = [], [], 0.0, 0

    for ep in range(1, episodes + 1):
        for ag in agents:
            ag.eps = max(0.05, 1.0 - ep / (0.7 * episodes))
        obs = env.reset()
        ep_reward, success = 0.0, False
        for _ in range(MAX_STEPS):
            actions = [agents[i].act(obs[i]) for i in range(n_agents)]
            nobs, rewards, _, success = env.step(actions)
            for i, ag in enumerate(agents):
                ag.replay.add(obs[i], actions[i], rewards[i], nobs[i], success)  # terminal = success only
                loss = ag.train_step()
                if loss is not None:
                    win_loss += loss; win_loss_n += 1
            ep_reward += rewards[0]
            obs = nobs
            if success:
                break
        win_success.append(1.0 if success else 0.0)
        win_reward.append(ep_reward)

        if ep % log_every == 0 or ep == episodes:
            rate = evaluate(env, agents, eval_eps)
            row = dict(episode=ep, epsilon=agents[0].eps,
                       train_success=float(np.mean(win_success)),
                       avg_reward=float(np.mean(win_reward)),
                       eval_success=rate,
                       td_loss=win_loss / max(win_loss_n, 1))
            history.append(row)
            print(f"ep {ep:5d}/{episodes}  eps={row['epsilon']:.2f}  "
                  f"train_success={row['train_success']:5.0%}  eval_success={rate:5.0%}  "
                  f"avg_reward={row['avg_reward']:+.2f}  td_loss={row['td_loss']:.4f}", flush=True)
            win_success, win_reward, win_loss, win_loss_n = [], [], 0.0, 0

    final = evaluate(env, agents, 200, seed=777)
    print(f"{label} FINAL greedy success (200 fresh episodes): {final:.0%}")
    return agents, history, final


def print_policy(agent, label):
    print(f"\n{label} greedy policy per goal corner (U/D/L/R/S, G=goal):")
    for gi, goal in enumerate(CORNERS):
        print(f"  goal {goal}:")
        for y in range(4):
            row = []
            for x in range(4):
                if (x, y) == goal:
                    row.append("G")
                else:
                    row.append(ACTION_LETTERS[agent.act(make_obs(y * 4 + x, gi), greedy=True)])
            print("    " + " ".join(row))


# ------------------------------- outputs -------------------------------

def write_chart(history, path, title):
    w, h, ml, mr, mt, mb = 920, 430, 70, 30, 46, 54
    pw, ph = w - ml - mr, h - mt - mb
    xmax = max(r["episode"] for r in history)
    grid = "".join(
        f'<line x1="{ml}" y1="{mt + ph - ph * v / 100:.0f}" x2="{ml + pw}" y2="{mt + ph - ph * v / 100:.0f}" stroke="#ddd"/>'
        f'<text x="{ml - 8}" y="{mt + ph - ph * v / 100 + 4:.0f}" text-anchor="end" font-size="12">{v}%</text>'
        for v in (0, 25, 50, 75, 100))
    pts = " ".join(f"{ml + pw * r['episode'] / xmax:.1f},{mt + ph - ph * r['eval_success'] * 100:.1f}"
                   for r in history)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" font-family="monospace">'
           f'<rect width="100%" height="100%" fill="white"/>'
           f'<text x="{w / 2}" y="26" text-anchor="middle" font-size="17" font-weight="bold">{title}</text>'
           f'{grid}<polyline fill="none" stroke="#2563eb" stroke-width="2.5" points="{pts}"/>'
           f'<text x="{ml}" y="{h - 18}" font-size="12">episode 0</text>'
           f'<text x="{ml + pw}" y="{h - 18}" text-anchor="end" font-size="12">episode {xmax}</text>'
           f'<text x="{ml + pw}" y="{mt - 10}" text-anchor="end" font-size="12" fill="#2563eb">greedy eval success</text></svg>')
    with open(path, "w") as f:
        f.write(svg)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="smoke-test sizes")
    ap.add_argument("--episodes-single", type=int, default=800)
    ap.add_argument("--episodes-multi", type=int, default=3000)
    ap.add_argument("--outdir", default="results")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    if args.quick:
        args.episodes_single, args.episodes_multi = 120, 200

    t0 = time.time()
    print("REINFORCEMENT LEARNING ACTIVATED — neural DQN (from scratch, numpy)")
    s_agents, s_hist, s_final = train_stage(
        "STAGE 1 — single-agent DQN", 1, args.episodes_single, args.seed,
        log_every=max(1, args.episodes_single // 8), eval_eps=50)
    m_agents, m_hist, m_final = train_stage(
        "STAGE 2 — MULTI-agent Independent DQN (shared reward)", 2, args.episodes_multi, args.seed + 1,
        log_every=max(1, args.episodes_multi // 12), eval_eps=50)

    os.makedirs(args.outdir, exist_ok=True)
    with open(os.path.join(args.outdir, "training_log.csv"), "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["stage", "episode", "epsilon", "train_success", "avg_reward", "eval_success", "td_loss"])
        for stage, hist in (("single", s_hist), ("multi", m_hist)):
            for r in hist:
                wr.writerow([stage, r["episode"], f"{r['epsilon']:.3f}", f"{r['train_success']:.3f}",
                             f"{r['avg_reward']:.3f}", f"{r['eval_success']:.3f}", f"{r['td_loss']:.5f}"])
    write_chart(m_hist, os.path.join(args.outdir, "training_curve.svg"),
                "Multi-agent Independent DQN — greedy team success")
    weights = {}
    for i, ag in enumerate(m_agents):
        for li, (Wm, b) in enumerate(ag.online.params):
            weights[f"agent{i}_layer{li}_W"] = Wm
            weights[f"agent{i}_layer{li}_b"] = b
    np.savez(os.path.join(args.outdir, "policy_weights.npz"), **weights)

    print_policy(m_agents[0], "Agent 0")
    print_policy(m_agents[1], "Agent 1")
    print(f"\n{'=' * 72}")
    print(f"RESULT  single-agent greedy: {s_final:.0%}   |   multi-agent team greedy: {m_final:.0%}")
    print(f"artifacts: {args.outdir}/training_log.csv, training_curve.svg, policy_weights.npz")
    print(f"elapsed: {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
