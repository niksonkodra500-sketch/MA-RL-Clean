"""
ALPHA STEALTH PROTOCOL — covert infiltration vs patrolling guards (adversarial MARL)

Run:  python3 alpha_stealth.py        (stdlib only, ~5s)
      python3 alpha_stealth.py --outdir results/alpha_stealth

Mission
-------
6x6 facility. Intruder starts (0,2), vault at (5,2). A guard patrols a fixed
loop. The intruder must enter the vault UNSEEN within 40 steps.

Stealth rules (the environment is the lesson):
  * Guard vision cone: the guard's own cell plus the next 2 cells in its facing
    (movement) direction. Standing BEHIND a guard is safe — the core stealth verb.
    (An earlier omnidirectional radius-2 vision was BFS-checked and rejected:
    3 of 26 patrol-phases had no safe route at all.)
  * Shadow cells {(2,0), (2,5), (4,0), (4,5)}: invisible unless sharing the
    guard's cell — hide spots next to the guard's crossing column.
  * Detection is checked before vault entry: arriving while watched still fails.
  * Sensor limit (partial observability): the intruder sees the guard's position
    only within Manhattan distance 3; beyond that, "no contact".
  * Optional heading sensor: guard's movement direction, when visible.
  * Timeout = mission failure (-10, same as caught). (In an early variant timeout
    was -1; agents learned to wait forever — see ablation C2 in the results.)

Protocol gates (RL Protocol P0/P5/P7 discipline, applied to this mission):
  P0  BFS solvability: every patrol x every starting phase must have a safe route
      (state = intruder position x guard phase) BEFORE any learning is trusted.
  P5  Certification: greedy policy evaluated exhaustively over ALL phases of
      EVERY patrol — no sampled luck.
  P7  Generalization: policies are certified on patrols they never trained on.

Configs compared (tabular Q intruder, shared protocol):
  1. SPECIALIST  train on Patrol A only (heading sensor on)
  2. GENERALIST  train on A+B+D mixed (heading sensor on)
  3. ABLATION    mixed training WITHOUT heading, timeout=-1 (the original design)

Verified results (cone vision):
  * Specialist: A 10/10, D_fast 6/6 (same crossing column, faster — transfers!),
    but B_horiz 0/10 (rotated patrol: blind). Overfitting is geometry-specific.
  * Generalist (mixed, heading on): A 10/10, B 9/10, D 6/6.
  * Ablation (mixed, heading OFF, timeout=-1): perfect everywhere. Under cone
    vision, guard position + sensor range carries the phase information that
    matters, and waiting is not a dominant local optimum — so neither the
    heading sensor nor the timeout penalty is load-bearing HERE.
  * Design-history warning: under the discarded omnidirectional radius-2 vision,
    3/26 phases were BFS-impossible and mixed no-heading training DID collapse
    into timeouts. Conclusions about stealth learning are conditional on the
    vision model — change the sensor, change the lesson. That is why P0 exists.
"""

import argparse
import os
import random
from collections import deque

W = H = 6
START = (0, 2)
VAULT = (5, 2)
HORIZON = 40
SHADOW = {(2, 0), (2, 5), (4, 0), (4, 5)}
ACT = [(0, -1), (0, 1), (-1, 0), (1, 0), (0, 0)]  # up down left right stay
ACTION_NAMES = ["up", "down", "left", "right", "stay"]
PATROLS = {
    "A_vert": [(3, y) for y in [0, 1, 2, 3, 4, 5, 4, 3, 2, 1]],   # vertical crossing column
    "B_horiz": [(x, 2) for x in [0, 1, 2, 3, 4, 5, 4, 3, 2, 1]],  # horizontal, along the vault row
    "D_fast": [(3, y) for y in [0, 2, 4, 5, 3, 1]],               # vertical, double-speed
}
SENSOR_RANGE = 3
CONE_LENGTH = 2


def md(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def move(p, a):
    x, y = p
    dx, dy = ACT[a]
    return (min(max(x + dx, 0), W - 1), min(max(y + dy, 0), H - 1))


def detected(pos, guard, guard_move_dir):
    """Cone vision: guard cell + CONE_LENGTH cells ahead (guard_move_dir = ACT index).
    Shadow cells are invisible unless the guard shares the cell."""
    if pos in SHADOW:
        return pos == guard
    if pos == guard:
        return True
    dx, dy = ACT[guard_move_dir]
    return any(pos == (guard[0] + dx * k, guard[1] + dy * k) for k in (1, 2))


def dir_of(frm, to):
    if to[1] < frm[1]:
        return 0
    if to[1] > frm[1]:
        return 1
    if to[0] < frm[0]:
        return 2
    if to[0] > frm[0]:
        return 3
    return 4  # stationary / unknown


# ------------------------------- P0: BFS solvability gate -------------------------------

def bfs_solvable(seq, phase0):
    """State = (intruder pos, guard phase). Mirrors run_episode step semantics exactly."""
    start = (START, phase0)
    seen = {start}
    q = deque([start])
    while q:
        pos, ph = q.popleft()
        for a in range(5):
            npos = move(pos, a)
            nph = (ph + 1) % len(seq)
            nguard = seq[nph]
            if detected(npos, nguard, dir_of(seq[ph], nguard)):
                continue
            if npos == VAULT:
                return True
            ns = (npos, nph)
            if ns not in seen:
                seen.add(ns)
                q.append(ns)
    return False


def preflight():
    total = solved = 0
    for name, seq in PATROLS.items():
        for ph in range(len(seq)):
            total += 1
            solved += bfs_solvable(seq, ph)
    assert solved == total, f"P0 FAILED: only {solved}/{total} patrol-phases solvable"
    print(f"P0 solvability gate PASS: {solved}/{total} patrol-phases have a safe route (BFS)")


# ------------------------------- learner -------------------------------

def n_states(heading):
    return 36 * 37 * 5 if heading else 36 * 37


def encode(pos, guard, gdir, heading):
    own = pos[1] * 6 + pos[0]
    if md(pos, guard) <= SENSOR_RANGE:
        perceived, h = guard[1] * 6 + guard[0], gdir
    else:
        perceived, h = 36, 4  # no contact
    base = own * 37 + perceived
    return base * 5 + h if heading else base


class Intruder:
    def __init__(self, heading, alpha=0.2, gamma=0.95):
        self.q = [[0.0] * 5 for _ in range(n_states(heading))]
        self.alpha, self.gamma, self.eps = alpha, gamma, 1.0

    def act(self, state, greedy=False):
        if not greedy and random.random() < self.eps:
            return random.randrange(5)
        best = max(self.q[state])
        winners = [a for a, v in enumerate(self.q[state]) if v == best]
        return winners[0] if greedy else random.choice(winners)

    def learn(self, s, a, r, ns, done):
        target = r if done else r + self.gamma * max(self.q[ns])
        self.q[s][a] += self.alpha * (target - self.q[s][a])


# ------------------------------- episode -------------------------------

def run_episode(agent, kind, phase, heading, timeout_reward, learn=False, trace=None):
    seq = PATROLS[kind]
    pos = START
    guard = seq[phase % len(seq)]
    gdir = 4
    for t in range(HORIZON):
        st = encode(pos, guard, gdir, heading)
        a = agent.act(st, greedy=not learn)
        npos = move(pos, a)
        nphase = (phase + t + 1) % len(seq)
        nguard = seq[nphase]
        ngdir = dir_of(guard, nguard)
        if detected(npos, nguard, ngdir):
            reward, outcome = -10.0, "caught"
        elif npos == VAULT:
            reward, outcome = 10.0, "vault"
        elif t == HORIZON - 1:
            reward, outcome = timeout_reward, "timeout"
        else:
            progress = md(pos, VAULT) - md(npos, VAULT)
            reward, outcome = -0.05 + 0.05 * progress, None
        if trace is not None:
            trace.append((t, pos, guard, ACTION_NAMES[a], npos, nguard, outcome))
        if learn:
            agent.learn(st, a, reward, encode(npos, nguard, ngdir, heading), outcome is not None)
        pos, guard, gdir = npos, nguard, ngdir
        if outcome:
            return outcome
    return "timeout"


def train(kinds, heading, timeout_reward, episodes, seed=0):
    random.seed(seed)
    agent = Intruder(heading)
    for ep in range(1, episodes + 1):
        agent.eps = max(0.05, 1.0 - ep / episodes * 0.95)
        kind = random.choice(kinds)
        phase = random.randrange(len(PATROLS[kind]))
        run_episode(agent, kind, phase, heading, timeout_reward, learn=True)
    return agent


def certify(agent, heading, timeout_reward):
    """P5: exhaustive greedy certification over every patrol x phase."""
    results = {}
    for kind, seq in PATROLS.items():
        outs = [run_episode(agent, kind, ph, heading, timeout_reward) for ph in range(len(seq))]
        results[kind] = (outs.count("vault"), outs.count("caught"), outs.count("timeout"), len(outs))
    return results


def fmt_results(res):
    return "  ".join(f"{k}: vault {v[0]}/{v[3]} (caught {v[1]}, timeout {v[2]})" for k, v in res.items())


def main():
    ap = argparse.ArgumentParser(description="Alpha Stealth Protocol")
    ap.add_argument("--outdir", default="results/alpha_stealth")
    args = ap.parse_args()

    print("=" * 78)
    print("ALPHA STEALTH PROTOCOL ACTIVATED — covert infiltration certification")
    print("=" * 78)
    preflight()

    configs = [
        ("1 SPECIALIST  train=A only,        heading=ON,  timeout=-10", ["A_vert"], True, -10.0, 20000),
        ("2 GENERALIST  train=A+B+D mixed,   heading=ON,  timeout=-10", ["A_vert", "B_horiz", "D_fast"], True, -10.0, 20000),
        ("3 ABLATION    train=A+B+D mixed,   heading=OFF, timeout=-1",  ["A_vert", "B_horiz", "D_fast"], False, -1.0, 15000),
    ]
    trained = {}
    for label, kinds, heading, treward, eps in configs:
        agent = train(kinds, heading, treward, eps)
        res = certify(agent, heading, treward)
        trained[label] = (agent, heading, treward, res)
        print(f"\n{label}  ({eps} episodes)")
        print(f"  {fmt_results(res)}")

    # Route traces: specialist on its home patrol; generalist on the unseen-to-specialist B patrol.
    routes = []
    spec_agent, spec_heading, spec_tr, _ = trained[configs[0][0]]
    for label, agent, heading, treward, kind, phase in [
        ("SPECIALIST on A_vert phase 0 (home patrol)", spec_agent, spec_heading, spec_tr, "A_vert", 0),
    ]:
        trace = []
        out = run_episode(agent, kind, phase, heading, treward, trace=trace)
        routes.append(f"{label} -> {out}\n" + "\n".join(
            f"  t={t:2d} intruder {p} -{act}-> {np_} | guard {g} -> {ng} {('[' + o + ']') if o else ''}"
            for t, p, g, act, np_, ng, o in trace))
    gen_agent, gen_heading, gen_tr, _ = trained[configs[1][0]]
    for ph in range(len(PATROLS["B_horiz"])):
        trace = []
        out = run_episode(gen_agent, "B_horiz", ph, gen_heading, gen_tr, trace=trace)
        if out == "vault":
            routes.append(f"GENERALIST on B_horiz phase {ph} (unseen by specialist) -> {out}\n" + "\n".join(
                f"  t={t:2d} intruder {p} -{act}-> {np_} | guard {g} -> {ng} {('[' + o + ']') if o else ''}"
                for t, p, g, act, np_, ng, o in trace))
            break

    os.makedirs(args.outdir, exist_ok=True)
    with open(os.path.join(args.outdir, "routes.txt"), "w") as f:
        f.write("\n\n".join(routes) + "\n")

    print("\n" + "=" * 78)
    print("CERTIFICATION SUMMARY (vault entries, exhaustive over phases)")
    for short, (_, _, _, res) in zip(["SPECIALIST", "GENERALIST", "ABLATION"], trained.values()):
        a, b, d = res["A_vert"][0], res["B_horiz"][0], res["D_fast"][0]
        print(f"  {short:12s} A={a}/10  B={b}/10  D={d}/6")
    print("\nRead: specialist is perfect at home (A) and along the same axis faster (D),")
    print("but blind to the rotated patrol (B) — overfitting is geometry-specific (P7).")
    print("Mixed training generalizes under cone vision with or without the heading")
    print("sensor (ablation is perfect); under the discarded radius-2 vision it collapsed.")
    print(f"route traces: {args.outdir}/routes.txt")


if __name__ == "__main__":
    main()
