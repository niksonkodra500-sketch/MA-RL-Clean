"""
RL Protocol v1 — ACTIVATED harness (see PROTOCOL.md for the spec)

  python3 rl_protocol.py --activate            full run: single-agent + multi-agent stages
  python3 rl_protocol.py --activate --quick    smoke test with reduced budgets
  python3 rl_protocol.py                       print protocol summary, run nothing

Phases: P0 preflight (determinism gate) -> P1 config freeze -> P2 collect ->
P3 store -> P4 update -> P5 evaluate (paired selection seed) -> P6 checkpoint
(best-on-selection + convergence early-stop) -> P7 report (held-out verdict).

Reuses the Lesson-4 neural components (DQNAgent, GridEnv, evaluate, write_chart)
so the algorithm is identical across lessons; only the protocol around it is new.
"""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lesson04_neural_rl import DQNAgent, GridEnv, evaluate, write_chart

PROTOCOL = "rl-protocol-v1"
PASS_THRESHOLD = 0.95
CONVERGE_THRESHOLD = 0.98
CONVERGE_STREAK = 3


def snapshot(agents):
    return [[[W.copy(), b.copy()] for W, b in ag.online.params] for ag in agents]


def restore(agents, snap):
    for ag, layers in zip(agents, snap):
        ag.online.params = [[W.copy(), b.copy()] for W, b in layers]


def sha256_of(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]


def git_head():
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or "uncommitted"
    except Exception:
        return "unavailable"


def preflight(master_seed, eval_seed):
    """P0: determinism gate — the same greedy eval must reproduce exactly."""
    env = GridEnv(1, master_seed + 9999)
    agent = DQNAgent(seed=master_seed + 8888)
    first = evaluate(env, [agent], 20, seed=eval_seed)
    second = evaluate(env, [agent], 20, seed=eval_seed)
    assert first == second, f"P0 FAILED: eval not deterministic ({first} vs {second})"
    print(f"P0 preflight PASS  (eval determinism: {first:.0%} == {first:.0%} on rerun; "
          f"python {platform.python_version()}, numpy {np.__version__})")


def build_config(args):
    """P1: freeze everything before training. DQNAgent defaults must match hyperparams below."""
    here = os.path.dirname(os.path.abspath(__file__))
    return {
        "protocol": PROTOCOL,
        "master_seed": args.seed,
        "stages": {
            "single": {"n_agents": 1, "max_episodes": args.episodes_single, "eval_every": 100, "eval_episodes": 50},
            "multi": {"n_agents": 2, "max_episodes": args.episodes_multi, "eval_every": 250, "eval_episodes": 50},
        },
        "hyperparams": {"hidden": 64, "batch": 32, "lr": 1e-3, "gamma": 0.95, "warmup_steps": 500,
                        "tau_soft_target": 0.005, "replay_capacity": 20000,
                        "epsilon": "1.0 -> 0.05 over first 70% of budget", "max_steps_per_episode": 20},
        "seeds": {"env": args.seed, "agents": [args.seed, args.seed + 100],
                  "eval_selection": 12345, "eval_heldout": 777777},
        "stopping": {"converge_at_eval_success": CONVERGE_THRESHOLD, "consecutive_evals": CONVERGE_STREAK,
                     "pass_threshold_heldout": PASS_THRESHOLD, "heldout_episodes": 100 if args.quick else 500},
        "env": {"grid": "4x4", "goals": "random corner per episode, observed",
                "obs": "one-hot own pos (16) + one-hot goal (4)", "shared_team_reward": True},
        "runtime": {"python": platform.python_version(), "numpy": np.__version__,
                    "platform": platform.platform(), "git_head": git_head(),
                    "code_sha256_16": {"rl_protocol.py": sha256_of(__file__),
                                       "lesson04_neural_rl.py": sha256_of(os.path.join(here, "lesson04_neural_rl.py"))}},
    }


def run_stage(name, stage_cfg, master_seed, seeds, heldout_episodes, metrics_fh):
    """P2-P7 for one stage. Returns (summary_dict, best_snapshot, history)."""
    n = stage_cfg["n_agents"]
    max_ep = stage_cfg["max_episodes"]
    env = GridEnv(n, seeds["env"] + (0 if name == "single" else 1))
    agents = [DQNAgent(seed=seeds["agents"][i]) for i in range(n)]
    print(f"\n--- stage '{name}': {n} agent(s), budget {max_ep} episodes, "
          f"selection eval every {stage_cfg['eval_every']} eps ---")

    best_rate, best_snap, streak = -1.0, None, 0
    stop_reason = f"budget exhausted ({max_ep} episodes)"
    win_success, win_loss, win_loss_n = [], 0.0, 0
    history = []
    t0 = time.time()

    for ep in range(1, max_ep + 1):
        for ag in agents:  # P2 epsilon schedule
            ag.eps = max(0.05, 1.0 - ep / (0.7 * max_ep))
        obs = env.reset()
        success = False
        for _ in range(20):  # P2 collect / P3 store / P4 update
            actions = [agents[i].act(obs[i]) for i in range(n)]
            nobs, rewards, _, success = env.step(actions)
            for i, ag in enumerate(agents):
                ag.replay.add(obs[i], actions[i], rewards[i], nobs[i], success)
                loss = ag.train_step()
                if loss is not None:
                    win_loss += loss; win_loss_n += 1
            obs = nobs
            if success:
                break
        win_success.append(1.0 if success else 0.0)

        if ep % stage_cfg["eval_every"] == 0 or ep == max_ep:  # P5/P6
            rate = evaluate(env, agents, stage_cfg["eval_episodes"], seed=seeds["eval_selection"])
            row = {"stage": name, "episode": ep, "epsilon": round(agents[0].eps, 3),
                   "train_success": round(float(np.mean(win_success)), 4),
                   "eval_success": round(rate, 4),
                   "td_loss": round(win_loss / max(win_loss_n, 1), 5),
                   "elapsed_s": round(time.time() - t0, 1)}
            history.append(row)
            metrics_fh.write(json.dumps(row) + "\n"); metrics_fh.flush()
            print(f"  ep {ep:5d}  train={row['train_success']:5.0%}  eval={rate:5.0%}  "
                  f"td_loss={row['td_loss']:.4f}", flush=True)
            if rate > best_rate:  # P6 checkpoint on improvement (ties keep earliest)
                best_rate, best_snap = rate, snapshot(agents)
            streak = streak + 1 if rate >= CONVERGE_THRESHOLD else 0
            win_success, win_loss, win_loss_n = [], 0.0, 0
            if streak >= CONVERGE_STREAK:
                stop_reason = f"converged: {CONVERGE_THRESHOLD:.0%} x{CONVERGE_STREAK} at ep {ep}"
                break

    if best_snap is not None:
        restore(agents, best_snap)  # P6: deploy best-on-selection, not whatever the last update produced
    heldout = evaluate(env, agents, heldout_episodes, seed=seeds["eval_heldout"])  # P7
    verdict = "PASS" if heldout >= PASS_THRESHOLD else "FAIL"
    print(f"  P7 held-out ({heldout_episodes} eps, seed {seeds['eval_heldout']}): "
          f"{heldout:.0%} -> {verdict}   | stop: {stop_reason}")
    summary = {"stage": name, "verdict": verdict, "heldout_success": round(heldout, 4),
               "best_selection_success": round(best_rate, 4), "stop_reason": stop_reason,
               "episodes_run": history[-1]["episode"] if history else 0,
               "elapsed_s": round(time.time() - t0, 1)}
    return summary, best_snap, history


def main():
    ap = argparse.ArgumentParser(description="RL Protocol v1 harness")
    ap.add_argument("--activate", action="store_true", help="run the protocol")
    ap.add_argument("--quick", action="store_true", help="smoke-test budgets")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--episodes-single", type=int, default=800)
    ap.add_argument("--episodes-multi", type=int, default=3000)
    ap.add_argument("--outdir", default="results/protocol_run")
    args = ap.parse_args()

    if not args.activate:
        print(f"{PROTOCOL} — frozen RL train/evaluate/report pipeline")
        print("P0 preflight gate | P1 config freeze | P2 collect (eps-greedy) | P3 store (replay)")
        print("P4 update (Double-DQN) | P5 evaluate (paired selection seed) | P6 checkpoint (best + early-stop)")
        print("P7 report (held-out verdict >= 0.95)")
        print("\nActivate with:  python3 rl_protocol.py --activate [--quick] [--seed N]")
        print("Full spec: PROTOCOL.md")
        return

    if args.quick:
        args.episodes_single, args.episodes_multi = 200, 300
    print(f"{'=' * 72}\nRL PROTOCOL ACTIVATED ({PROTOCOL})  master_seed={args.seed}\n{'=' * 72}")
    config = build_config(args)
    os.makedirs(args.outdir, exist_ok=True)
    with open(os.path.join(args.outdir, "config.json"), "w") as f:
        json.dump(config, f, indent=2, sort_keys=True)
    print("P1 config frozen -> config.json (hyperparams, seed streams, code hashes)")

    preflight(args.seed, config["seeds"]["eval_selection"])

    snapshots, summaries, histories = {}, [], {}
    with open(os.path.join(args.outdir, "metrics.jsonl"), "w") as metrics_fh:
        for name in ("single", "multi"):
            summary, snap, hist = run_stage(name, config["stages"][name], args.seed,
                                            config["seeds"], config["stopping"]["heldout_episodes"], metrics_fh)
            summaries.append(summary); snapshots[name] = snap; histories[name] = hist

    weights = {}
    for stage, snap in snapshots.items():
        if snap is None:
            continue
        for i, layers in enumerate(snap):
            for li, (Wm, b) in enumerate(layers):
                weights[f"{stage}_agent{i}_layer{li}_W"] = Wm
                weights[f"{stage}_agent{i}_layer{li}_b"] = b
    np.savez(os.path.join(args.outdir, "best_policy.npz"), **weights)
    write_chart(histories["multi"], os.path.join(args.outdir, "training_curve.svg"),
                "RL Protocol — multi-agent selection-eval success")

    lines = [f"# {PROTOCOL} run summary", "", f"- master_seed: `{args.seed}`  |  git: `{config['runtime']['git_head']}`",
             f"- config: `config.json` (frozen at P1)  |  metrics: `metrics.jsonl`", "",
             "| stage | verdict | held-out success | best selection | stopped | episodes |",
             "|-------|---------|------------------|----------------|---------|----------|"]
    for s in summaries:
        lines.append(f"| {s['stage']} | **{s['verdict']}** | {s['heldout_success']:.0%} | "
                     f"{s['best_selection_success']:.0%} | {s['stop_reason']} | {s['episodes_run']} |")
    lines += ["", "Headline numbers are held-out (P7, seed never used for selection/stopping).",
              "Selection-eval curve and best-checkpoint weights are in this directory."]
    with open(os.path.join(args.outdir, "summary.md"), "w") as f:
        f.write("\n".join(lines) + "\n")

    print(f"\n{'=' * 72}")
    for s in summaries:
        print(f"{s['stage']:7s} verdict={s['verdict']:4s} heldout={s['heldout_success']:.0%} "
              f"best_selection={s['best_selection_success']:.0%} stop='{s['stop_reason']}'")
    print(f"artifacts: {args.outdir}/config.json, metrics.jsonl, best_policy.npz, training_curve.svg, summary.md")


if __name__ == "__main__":
    main()
