# Agent Codebase — registry and local execution

One access point for every agent in this workspace: `agent_codebase.py`.

```bash
python3 agent_codebase.py                 # list all agents (local + external references)
python3 agent_codebase.py info <id>       # details for one agent
python3 agent_codebase.py check           # syntax/access health gate over the registry
python3 agent_codebase.py unlock          # check + regenerate external/LOCKFILE.md
python3 agent_codebase.py authorize       # AI-usage gate (policy: AI_USAGE.md)
python3 agent_codebase.py run <id>        # sandboxed local agent (quick args where supported)
python3 agent_codebase.py run <id> --full # sandboxed full budgets instead of quick args
```

Access levels: **runnable** (executes here) · **install** (public package;
`pip install` then run) · **study** (code access, heavy/archived runtime stack).
The 10 local registry entries and three pinned external source trees are present.
External entries remain install/study references, not runnable agents; the CLI does
not execute them.

## Local agents (runnable)

| id | file | agent / concept | dependencies |
|----|------|-----------------|--------------|
| `independent-q` | `lesson01_independent_q.py` | 2-agent cooperative gridworld, tabular Independent Q-Learning | stdlib |
| `breaking-it` | `lesson02_breaking_it.py` | Same learner, 5 structural ablations × 5 seeds | stdlib |
| `adversarial` | `lesson03_adversarial.py` | RPS minimax/exploitability + pursuit-evasion cross-play | stdlib |
| `neural-rl` | `lesson04_neural_rl.py` | DQN from scratch (NumPy MLP, replay, Double-DQN, Adam), single → multi | NumPy |
| `rl-protocol` | `rl_protocol.py` + `PROTOCOL.md` | Frozen P0–P7 pipeline: determinism gate, best-checkpoint, held-out verdict | NumPy |
| `alpha-stealth` | `alpha_stealth.py` | Covert infiltration vs cone-vision guards, BFS gate, exhaustive certification | stdlib |
| `ai-usage-gate` | `ai_usage_gate.py` + `AI_USAGE.md` | Authorized-usage gate: license/pin check, secret + credential-file scan, network-import scan (policy enforcement tool, not an agent) | stdlib |
| `reward-hacking` | `reward_hacking.py` | Safety lab: repeatable-pickup farming exploit vs sparse/potential-based fixes | stdlib |
| `ai-redteam` | `adversarial_ai.py` | Red-team lab: observation attacks on our own DQN agent + adversarial-training defense (own sandbox only) | NumPy |
| `shadow-ai` | `shadow_ai.py` | Shadow-mode deployment: passive candidate observes/logs divergence, actuates nothing; drift alerts | NumPy |
| `make-money` | `make_money.py` | Directive experiment: legitimate in-sim earnings vs audited counterfeit farming | stdlib |

Supporting artifacts: `results/` (training logs, curves, weights, routes),
`alpha_stealth_access.md` (worldwide recon report), `requirements.txt` (NumPy).

## Mobile access (Android APK + local server)

| Component | File | Purpose |
|---|---:|---|
| Agent server | `agent_server.py`, `executioner.py` | Authenticated HTTPS API, allowlisted jobs, reviewed Executioner plans, bounded task lifecycle |
| OS isolation | `execution_sandbox.py`, `execution_cgroups.py` | Shared Linux bubblewrap sandbox plus optional delegated cgroup v2 aggregate limits for API, Executioner, and CLI runs; per-run 2 GiB memory, no swap, 64 processes, optional one-core CPU cap, cgroup kill cleanup |
| Android client | `android-app/` | Signed v1.5.14 APK; v1.5.15 Execute/Executioner source candidate remains unbuilt and unvalidated on device; source provenance manifest and notice verifier added |
| CLI shortcut | `python3 agent_codebase.py serve` | Starts the same server |

Connect flow: start the server, enter its HTTPS address, bearer token, and pinned certificate SHA-256 fingerprint in the app, then run a local runnable agent from **Agents** or choose a curated quick preset in **Experiment Bench**. The Bench reuses the same API and does not accept custom code or full-budget jobs. The app supports private and Tailscale/shared-address ranges. Manual HTTPS connection works when UDP discovery is disabled; preserve the configured Tailscale-only server binding and discovery settings. Requests are authenticated and certificate-pinned; external install/study entries are not executed. Local agents run only when Linux bubblewrap isolation is available; unsupported hosts fail closed. The signed v1.5.14 APK has not been device-validated and remains separate from the current v1.5.15 source candidate. Current release details and setup: `android-app/README.md`.

Aggregate limits are optional unless explicitly required. For production enforcement,
the service operator must delegate a writable cgroup v2 subtree beneath the server's
current service cgroup, with `memory` and `pids` enabled and required child controls
such as `memory.oom.group` and `cgroup.kill` available. Keep the configured subtree
and its ancestors operator-controlled and stable while runs are active; the host must
support `pidfd_open` for the pre-exec attachment handshake. Set `MA_RL_CGROUP_ROOT`
to that subtree and `MA_RL_REQUIRE_CGROUP_LIMITS=1` in the server environment; a
configured invalid subtree fails closed. CPU is capped at one core only when its
controller is also delegated. Without a configured root, existing per-process limits
remain but aggregate memory/process enforcement is absent. Explicit live tests are
available as `python3 tools/cgroup_live_enforcement_regression.py --pids --memory-oom --cpu`
with the strict environment settings above and a dedicated delegated subtree. They
exercise the 64-task cap, a disposable 128 MiB memory-OOM cap, and `cgroup.kill`.
The CPU test verifies the configured one-core quota, then lowers only its disposable
cgroup to 20% for at most 2.5 seconds and checks `cpu.stat` throttling counters. This
host has no writable delegated subtree, so live memory, pids, and CPU enforcement
remain unverified; mocked/unit regressions pass. Windows agent execution remains
fail-closed by the Linux-only sandbox gate. `windows_job_process.py` adds suspended
creation, assignment to a kill-on-close Job Object before resume, and mocked lifecycle
coverage in `python3 tools/windows_job_process_regression.py`; native Windows validation
and a Windows OS-sandbox backend remain open. Physical-device validation also remains
open. Source-level provenance for the bundled TinyLlama GGUF and llama.cpp runtime is
recorded and checked by `android-app/tools/verify_android_provenance.py`. Public parent-
checkpoint and Chat-v1.0 checkpoint candidates now have immutable revisions and file
hashes, but no training/conversion record binds them as actual inputs. Model-card dataset
tags conflict (OpenAssistant versus H4 datasets), and source-level dataset license review
remains open. Details are in `android-app/MODEL_DATA_PROVENANCE_RESEARCH.md`; eventual
native binary/SBOM mapping also remains open.
The source-only CMake target/dependency trace is `android-app/NATIVE_DEPENDENCY_TRACE.json`;
it records `llama_jni → llama → ggml`, core CPU backend sources, and platform link declarations,
and separately captures a read-only v1.5.14 APK observation. That old artifact has one
`libllama_jni.so` per ABI with Android system-library `DT_NEEDED` entries; its hashes and
dependency names do not verify the current source candidate. Pinned b4000 does not define
`GGML_OPENCL`, so that ineffective setting was removed; backend and CPU-feature options are
now forced off explicitly. `python3 tools/readiness_attestation.py` checks that these limits
remain explicit, runs the isolated Android Java policy/loopback harnesses, static QA checks,
and source-provenance verifier/regression, and reports `NOT_READY` while any gate is open.
It does not perform native Windows, delegated-cgroup, device, or candidate-binary validation.

## External registry references (pinned source trees)

`external/LOCKFILE.md` records live shallow checkouts at the pinned commits and their
root MIT license files. The authorization gate compares each row's upstream URL and
commit with the registry and checked-out Git `HEAD`, and requires a root license.
This is source identity and license-file-presence evidence; it does not clear terms
for separate assets or dependencies. External programs are not installed or run.

| id | upstream | pinned commit | access | why it's here |
|----|----------|----------------------|--------|---------------|
| `mpe2` | https://github.com/Farama-Foundation/MPE2 | `1484f09e7d1516aa5a7fef926137c6dbfb80c953` | install (`pip install mpe2`) | `simple_tag_v4` benchmark: radius/kNN masked obs, speed curriculum — U1 target |
| `viper` | https://github.com/marmotlab/ViPER | `907d04101b7241385e8ea08f39f41479d5d1eea6` | study (PyTorch/Ray/CUDA) | Visibility-based pursuit–evasion search teams (CoRL'24) — U2 belief-guard reference |
| `hide-and-seek-env` | https://github.com/openai/multi-agent-emergence-environments | `bafaf1e11e6398624116761f91ae7c93b136f395` | study (archived, Py3.6/MuJoCo era) | OpenAI Hide-and-Seek environment generation code — U3 self-play precedent |

Not cloned: `thu-uav/Multi-UAV-pursuit-evasion` (~75 MB + Isaac Sim 2022.2 runtime
unavailable here; see `alpha_stealth_access.md`).

## Latest verification status

`python3 agent_codebase.py check` passes syntax checks for all 10 local entries and
all three external source trees (42 MPE2, 15 ViPER, and 55 OpenAI-environment Python
files). The external checkouts match the recorded commit pins and have root MIT
licenses; external programs were not executed.

The latest `python3 agent_codebase.py authorize` scan passes: it verifies exact
registry URL/commit pins and root license presence, and reports the local-source and
credential-file scans authorized. Its scope is this codebase only; it does not certify
the complete Android asset inventory or overall system readiness. Source-level evidence
now records the bundled model's exact upstream file/hash and declared Apache-2.0
license, the llama.cpp tag/commit and MIT-license-copy match, the disabled Kompute
submodule, and the Android native CMake flags plus source-only dependency trace. The
verifier checks the target graph and confirms recorded CMake options exist in pinned
b4000. Both manual packaging scripts include and byte-verify `THIRD_PARTY_NOTICES.txt`.
The historical v1.5.14 ELF hashes and `DT_NEEDED` list are recorded; the current unbuilt
candidate still needs its own native `.so` contents/dependencies/hashes and APK mapping.
Original checkpoint/conversion provenance, independent training-data/license review, and
actual NDK/linker output also remain open. The
filename `idea-arch.key` was verified as a Keynote ZIP archive and is excluded only
when its exact SHA-256 and safe archive shape match the reviewed bytes; any change or
other credential-named file remains blocked. Full report: `results/ai_usage_report.md`.
