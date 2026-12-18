"""
Lesson 3 — Adversarial Learning: zero-sum games, self-play, exploitability

Run:  python3 lesson03_adversarial.py

"Adversarial learning" is an umbrella. Its branches share one structure —
two players with opposing objectives, i.e. a saddle-point / minimax problem:

  1. Zero-sum games & self-play (THIS lesson; AlphaZero, AlphaStar, OpenAI Five)
  2. GANs: Generator vs Discriminator, min-max over two networks.
     (GAN training instability is the same last-iterate cycling you will see in Part A.)
  3. Adversarial robustness (e.g. RARL): a learned adversary perturbs the
     protagonist's state/actions to break it. (Part B's cross-play evaluation.)

PART A — Rock-Paper-Scissors (repeated zero-sum matrix game)
  * Fixed opponent: Independent Q quickly learns the counter. Easy.
  * Both players Independent Q, adapting simultaneously: each greedy policy is a
    PURE strategy chasing the other's last habit. Its exploitability is ~1.0 —
    a pure RPS strategy loses every round to its known counter.
  * Fictitious Play (best-respond to the opponent's empirical frequency):
    the empirical mixture converges to the Nash mixture (uniform), and the
    exploitability of that mixture -> ~0.
  * Precision matters: FP converges in the AVERAGE strategy, not the last play.
    Deployed strategy = the mixture you commit to. Averaging is a feature
    (cf. policy averaging / snapshot ensembles in self-play leagues).

PART B — Pursuit-evasion gridworld (sequential zero-sum game)
  Catcher (king moves, 9 actions) vs Runner (cardinal moves, 5 actions), 5x5,
  random starts, survive 30 steps. Zero-sum: catch = +1/-1, survival = -1/+1.
  * Self-play pair evaluated against EACH OTHER looks invincible.
  * Cross-play vs unseen opponents exposes both self-play policies: they
    overfit to each other's habits.
  * Best-response training against a RANDOM opponent covers the state space
    broadly and transfers far better to unseen opponents.
  Moral: in adversarial settings, "performance vs my training partner" is
  marketing. Exploitability / cross-play vs a diverse opponent pool is evidence.
  This is why serious self-play systems (PSRO, AlphaStar leagues) maintain
  a population of past snapshots and evaluate against all of them.
"""

import random

# ============================ Part A: RPS ============================

NAMES = ["Rock", "Paper", "Scissors"]
# PAYOFF[a][b]: payoff to the row player choosing a against b. Zero-sum, antisymmetric.
PAYOFF = [[0, -1, 1], [1, 0, -1], [-1, 1, 0]]


def exploitability(mix):
    """How much an optimal opponent gains per round against `mix`.
    0 iff mix is a Nash (minimax) strategy. Game value of RPS is 0."""
    return -min(sum(mix[a] * PAYOFF[a][b] for a in range(3)) for b in range(3))


def greedy_mix(q_row):
    best = max(q_row)
    winners = [a for a, v in enumerate(q_row) if v == best]
    return [1.0 / len(winners) if a in winners else 0.0 for a in range(3)]


def indq_vs_fixed_rock(rounds=2000, seed=0):
    """Sanity check: adaptive learner vs a STATIONARY opponent (still Lesson 1's world)."""
    random.seed(seed)
    q = [0.0] * 3
    actions = []
    for t in range(1, rounds + 1):
        eps = max(0.05, 1.0 - t / rounds * 0.95)
        if random.random() < eps:
            a = random.randrange(3)
        else:
            a = random.choice([x for x in range(3) if q[x] == max(q)])
        r = PAYOFF[a][0]  # opponent always Rock
        q[a] += 0.1 * (r - q[a])
        actions.append(a)
    last = actions[-500:]
    return last.count(1) / len(last)  # fraction Paper (the counter) in last 500


def indq_vs_indq(rounds=20000, alpha=0.1, seed=0):
    random.seed(seed)
    q = [[0.0] * 3, [0.0] * 3]
    counts = [[0] * 3, [0] * 3]
    snapshots = {}
    for t in range(1, rounds + 1):
        eps = max(0.05, 1.0 - t / rounds * 0.9)
        acts = []
        for i in range(2):
            if random.random() < eps:
                a = random.randrange(3)
            else:
                a = random.choice([x for x in range(3) if q[i][x] == max(q[i])])
            acts.append(a)
            counts[i][a] += 1
        r0 = PAYOFF[acts[0]][acts[1]]
        q[0][acts[0]] += alpha * (r0 - q[0][acts[0]])
        q[1][acts[1]] += alpha * (-r0 - q[1][acts[1]])  # zero-sum: player 1's payoff is -r0
        if t in (1000, 5000, 20000):
            snapshots[t] = (
                [[c / t for c in counts[i]] for i in range(2)],          # empirical mixtures
                [greedy_mix(q[i]) for i in range(2)],                    # deployed greedy policies
            )
    return snapshots


def fictitious_play(rounds=20000, seed=0):
    random.seed(seed)
    counts = [[0] * 3, [0] * 3]  # plays BY each player
    snapshots = {}
    for t in range(1, rounds + 1):
        acts = []
        for i in range(2):
            if t == 1:
                a = random.randrange(3)
            else:
                # Best response to the opponent's empirical frequency.
                vals = []
                for a in range(3):
                    if i == 0:
                        vals.append(sum(counts[1][b] * PAYOFF[a][b] for b in range(3)))
                    else:
                        vals.append(sum(counts[0][b] * (-PAYOFF[b][a]) for b in range(3)))
                best = max(vals)
                a = random.choice([x for x in range(3) if vals[x] == best])
            acts.append(a)
        for i in range(2):
            counts[i][acts[i]] += 1
        if t in (1000, 5000, 20000):
            snapshots[t] = [[c / t for c in counts[i]] for i in range(2)]
    return snapshots


def part_a():
    print("PART A — Rock-Paper-Scissors (zero-sum; Nash = uniform mixture, value = 0)")
    print("-" * 78)
    paper_freq = indq_vs_fixed_rock()
    print(f"Ind-Q vs FIXED Rock opponent: plays Paper in {paper_freq:.0%} of last 500 rounds")
    print("  -> stationary opponent: best-response learning works (Lesson 1 assumption)")

    indq = indq_vs_indq()
    fp = fictitious_play()
    print(f"\n{'rounds':>7} | {'Ind-Q empirical expl.':>22} | {'Ind-Q greedy expl.':>19} | {'FP empirical expl.':>18}")
    for t in (1000, 5000, 20000):
        emp_mixes, greedy_mixes = indq[t]
        emp_e = max(exploitability(m) for m in emp_mixes)
        greedy_e = max(exploitability(m) for m in greedy_mixes)
        fp_e = max(exploitability(m) for m in fp[t])
        print(f"{t:>7} | {emp_e:>22.3f} | {greedy_e:>19.3f} | {fp_e:>18.3f}")
    print("\n  Ind-Q greedy = a pure strategy -> opponent counters it every round (expl. ~1).")
    print("  FP's committed mixture (empirical frequencies) -> Nash (uniform), expl. -> ~0.")
    print("  Ind-Q's empirical average also drifts near uniform here, but nothing in the")
    print("  algorithm guarantees it — and the average is not what greedy deployment plays.")


# ============================ Part B: pursuit-evasion ============================

W = H = 5
HORIZON = 30
CARD = [(0, -1), (0, 1), (-1, 0), (1, 0), (0, 0)]                       # runner: 5 actions
KING = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]             # catcher: 9 actions
N_STATES = (W * W) * (W * W)                                            # (own pos, other pos)


def _idx(p):
    return p[1] * W + p[0]


def _md(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _move(p, d):
    x, y = p
    dx, dy = d
    return (min(max(x + dx, 0), W - 1), min(max(y + dy, 0), H - 1))


class QAgent:
    def __init__(self, n_actions, alpha=0.2, gamma=0.95):
        self.q = [[0.0] * n_actions for _ in range(N_STATES)]
        self.n = n_actions
        self.alpha, self.gamma, self.eps = alpha, gamma, 1.0

    def act(self, state, greedy=False):
        if not greedy and random.random() < self.eps:
            return random.randrange(self.n)
        best = max(self.q[state])
        return random.choice([a for a, v in enumerate(self.q[state]) if v == best])

    def learn(self, s, a, r, ns, done):
        target = r if done else r + self.gamma * max(self.q[ns])
        self.q[s][a] += self.alpha * (target - self.q[s][a])


def _rand_start():
    cells = [(x, y) for x in range(W) for y in range(H)]
    while True:
        c, r = random.sample(cells, 2)
        if _md(c, r) >= 3:
            return c, r


def play_episode(c_fn, r_fn, learn_c=None, learn_r=None, start=None):
    """c_fn/r_fn(me_pos, other_pos, state) -> action. Returns True if caught."""
    c, r = start
    for t in range(HORIZON):
        sc = _idx(c) * 25 + _idx(r)
        sr = _idx(r) * 25 + _idx(c)
        ac, ar = c_fn(c, r, sc), r_fn(r, c, sr)
        nc, nr = _move(c, KING[ac]), _move(r, CARD[ar])
        caught = (nc == nr) or (nc == r and nr == c)  # same cell, or crossed through each other
        if caught:
            rc = 1.0
        elif t == HORIZON - 1:
            rc = -1.0
        else:
            rc = 0.1 * (_md(c, r) - _md(nc, nr))      # distance shaping (catcher-positive)
        done = caught or t == HORIZON - 1
        if learn_c:
            learn_c.learn(sc, ac, rc, _idx(nc) * 25 + _idx(nr), done)
        if learn_r:
            learn_r.learn(sr, ar, -rc, _idx(nr) * 25 + _idx(nc), done)
        c, r = nc, nr
        if done:
            return caught
    return False


# --- fixed policies (opponents / attackers for cross-play) ---
def q_fn(agent):
    return lambda me, other, st: agent.act(st, greedy=True)


def rand_catcher(me, other, st):
    return random.randrange(len(KING))


def rand_runner(me, other, st):
    return random.randrange(len(CARD))


def chase(me, other, st):
    vals = [-_md(_move(me, d), other) for d in KING]
    return random.choice([a for a, v in enumerate(vals) if v == max(vals)])


def flee(me, other, st):
    vals = [_md(_move(me, d), other) for d in CARD]
    return random.choice([a for a, v in enumerate(vals) if v == max(vals)])


def evaluate(c_fn, r_fn, n=500, seed=7):
    """Same seed per matchup => every matchup faces the same starts/RNG stream (paired)."""
    random.seed(seed)
    caught = sum(play_episode(c_fn, r_fn, start=_rand_start()) for _ in range(n))
    return caught / n


def train_selfplay(episodes=15000, seed=0):
    random.seed(seed)
    catcher, runner = QAgent(len(KING)), QAgent(len(CARD))
    for ep in range(1, episodes + 1):
        eps = max(0.05, 1 - ep / episodes * 0.95)
        catcher.eps = runner.eps = eps
        play_episode(lambda me, o, st: catcher.act(st), lambda me, o, st: runner.act(st),
                     learn_c=catcher, learn_r=runner, start=_rand_start())
    return catcher, runner


def train_best_response(role, opp_fn, episodes=15000, seed=0):
    random.seed(seed)
    agent = QAgent(len(KING) if role == "catcher" else len(CARD))
    for ep in range(1, episodes + 1):
        agent.eps = max(0.05, 1 - ep / episodes * 0.95)
        if role == "catcher":
            play_episode(lambda me, o, st: agent.act(st), opp_fn, learn_c=agent, start=_rand_start())
        else:
            play_episode(opp_fn, lambda me, o, st: agent.act(st), learn_r=agent, start=_rand_start())
    return agent


def part_b():
    print("\nPART B — Pursuit-evasion (king catcher vs cardinal runner, 5x5, zero-sum)")
    print("-" * 78)
    print("Training: self-play pair, and best-responses vs a RANDOM opponent (15k episodes each)...")
    sp_c, sp_r = train_selfplay()
    br_c = train_best_response("catcher", rand_runner)   # trained vs seen opponent: random
    br_r = train_best_response("runner", rand_catcher)

    matchups = [
        ("SP catcher vs SP runner      [training partners]", q_fn(sp_c), q_fn(sp_r)),
        ("SP catcher vs random runner",                      q_fn(sp_c), rand_runner),
        ("SP catcher vs scripted flee  [UNSEEN]",            q_fn(sp_c), flee),
        ("scripted chase vs SP runner  [UNSEEN attacker]",   chase,     q_fn(sp_r)),
        ("BR-rand catcher vs random    [seen opponent]",     q_fn(br_c), rand_runner),
        ("BR-rand catcher vs flee      [UNSEEN]",            q_fn(br_c), flee),
        ("BR-rand catcher vs SP runner [UNSEEN]",            q_fn(br_c), q_fn(sp_r)),
        ("SP catcher vs BR-rand runner [UNSEEN]",            q_fn(sp_c), q_fn(br_r)),
    ]
    print(f"\n{'matchup':52s} catch rate")
    for name, cf, rf in matchups:
        rate = evaluate(cf, rf)
        print(f"{name:52s} {rate:5.0%}  {'#' * int(rate * 40)}")
    print("\nRead: SP-vs-SP catch rate flatters both agents. Against unseen opponents the")
    print("self-play pair collapses (SP catcher vs flee; chase vs SP runner), while the")
    print("random-opponent best response — broad state coverage — transfers. Hence")
    print("opponent pools / leagues (PSRO, AlphaStar) instead of a single self-play partner.")


if __name__ == "__main__":
    part_a()
    part_b()
