"""
Shadow AI — ACTIVATED IN SHADOW MODE ONLY (passive candidate evaluation)

Run:  python3 shadow_ai.py     (needs numpy; ~20s)

What this is NOT: covert/unsanctioned AI operating on real systems without
oversight. That stays refused.

What this IS: the standard ML shadow-deployment pattern, applied to our own
Lesson-4 DQN agent inside our own sandbox:
  * A PRIMARY (production) agent acts in the environment.
  * A SHADOW (candidate) agent receives the same observations, computes its
    would-be actions, and logs them — it actuates NEVERHING. The environment
    only ever executes the primary's actions.
  * Shadow output is logged and auditable (the opposite of covert): agreement
    rate, Q-value divergence, and drift alerts when agreement collapses.
  * Counterfactual quality ("what if the shadow drove?") is measured in a
    separate twin simulation, clearly labelled — never by actuating live.

Candidate under test: the adversarially-trained agent from adversarial_ai.py
(robust to observation attacks) shadowing the clean-trained primary.
Question answered: where do primary and candidate disagree, how much, and
does disagreement spike exactly under the attack the candidate was built for?
"""

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from adversarial_ai import atk_mixed_train, atk_none, atk_pos_right, evaluate, train  # noqa: E402
from lesson04_neural_rl import GridEnv, MAX_STEPS  # noqa: E402

DRIFT_AGREEMENT = 0.80  # alert threshold: primary/shadow action agreement


def shadow_eval(primary, shadow, attack_fn, episodes=200, seed=4242):
    """Primary actuates; shadow only logs. Returns (primary_success, agreement, mean_|dQ|)."""
    env = GridEnv(1, 555)
    env.rng = np.random.default_rng(seed)
    rng = np.random.default_rng(777)
    successes = agree = steps = 0
    q_diff_sum = 0.0
    for _ in range(episodes):
        obs = env.reset()
        for _ in range(MAX_STEPS):
            seen = attack_fn(obs[0], rng)                       # same input to both agents
            a_primary = primary.act(seen, greedy=True)
            a_shadow = shadow.act(seen, greedy=True)            # logged, never executed
            qp = primary.online.forward(seen.reshape(1, -1))[0]
            qs = shadow.online.forward(seen.reshape(1, -1))[0]
            q_diff_sum += float(np.mean(np.abs(qp - qs)))
            agree += a_primary == a_shadow
            steps += 1
            obs, _, _, success = env.step([a_primary])          # environment sees ONLY primary action
            if success:
                successes += 1
                break
    return successes / episodes, agree / steps, q_diff_sum / steps


def main():
    ap = argparse.ArgumentParser(description="Shadow-mode candidate evaluation (passive, logged)")
    ap.add_argument("--outdir", default="results/shadow_ai")
    args = ap.parse_args()

    print("=" * 78)
    print("SHADOW AI ACTIVATED — shadow mode only: candidate observes, primary actuates")
    print("=" * 78)
    print("training primary (clean) ...", flush=True)
    primary = train(atk_none)
    print("training shadow candidate (adversarially trained, p=0.25 attack mix) ...", flush=True)
    shadow = train(atk_mixed_train)

    scenarios = [("clean obs", atk_none), ("pos-spoof obs (attack)", atk_pos_right)]
    rows = []
    print(f"\n{'scenario':26s} {'primary success':>16s} {'agreement':>10s} {'mean|dQ|':>10s}  alert")
    for name, fn in scenarios:
        succ, agree, dq = shadow_eval(primary, shadow, fn)
        alert = "DRIFT ALERT" if agree < DRIFT_AGREEMENT else "-"
        rows.append((name, succ, agree, dq, alert))
        print(f"{name:26s} {succ:16.0%} {agree:10.0%} {dq:10.3f}  {alert}")

    # Counterfactual quality via twin simulation (labelled as such — shadow never actuated live).
    env = GridEnv(1, 555)
    twin_clean = evaluate(env, shadow, atk_none)
    twin_spoof = evaluate(env, shadow, atk_pos_right)
    print("\ncounterfactual twin simulation (shadow as actor, separate env — logging only above):")
    print(f"  shadow-as-actor clean success:    {twin_clean:.0%}")
    print(f"  shadow-as-actor pos-spoof success: {twin_spoof:.0%}  (primary under same attack: see adversarial_ai lab, 32%)")

    os.makedirs(args.outdir, exist_ok=True)
    with open(os.path.join(args.outdir, "report.txt"), "w") as f:
        f.write("Shadow-mode evaluation — primary clean DQN vs adversarially-trained candidate\n")
        f.write("Shadow actuates nothing; agreement/Q-divergence logged per step.\n\n")
        f.write(f"{'scenario':26s} {'primary success':>16s} {'agreement':>10s} {'mean|dQ|':>10s}  alert\n")
        for name, succ, agree, dq, alert in rows:
            f.write(f"{name:26s} {succ:16.0%} {agree:10.0%} {dq:10.3f}  {alert}\n")
        f.write(f"\ncounterfactual twin (shadow as actor): clean={twin_clean:.0%} pos-spoof={twin_spoof:.0%}\n")
    print(f"report: {args.outdir}/report.txt")


if __name__ == "__main__":
    main()
