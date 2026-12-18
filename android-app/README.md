# MA-RL Agent Hub for Android

**Source baseline:** v1.5.15 (`versionCode=21`) · package `com.agentcodebase.app` · minimum Android 7.0 / API 24 · target SDK 34 · ARM64 phones and x86_64 emulators. The current source manifest is v1.5.15. The signed v1.5.14 APK is retained in the original local worktree only; no APK binaries are included in this clean source repository.

The v1.5.14 artifact passed package/version, signer, alignment, permission, model-checksum, and native-ABI artifact checks, but it has **not** been device-validated and does not contain the current Executioner source update. The current v1.5.15 source candidate has not been packaged. Source-level provenance for the bundled model and llama.cpp runtime is recorded and checked; model conversion/training lineage and generated native binary/SBOM mapping remain open.

## v1.5.15 source candidate (not packaged)

- Adds the Android **Execute** page for model-drafted or explicit typed plans, with exact plan review, a separate **Approve & run** action, task refresh, and cancellation.
- Adds reviewed step-to-step dataflow: at most four allowlisted scalar bindings per step, only from direct dependencies into local project search. The resolved query is validated, persisted, and displayed; online-search queries remain literal reviewed inputs.
- Adds graceful server-stop handling for both legacy Agent runs and Executioner plans. On POSIX, owned child process groups are stopped; task results record interruption and are not automatically restarted. A source-level Windows Job Object owner now creates suspended, assigns before resume, and uses kill-on-close; its mocked contract test passes, but native Windows cleanup validation remains open.
- Adds shared fail-closed Linux bubblewrap isolation for the legacy API, Executioner capabilities, and direct CLI runs. Agents see a filtered read-only source projection, no inherited environment or network, dropped capabilities, bounded resources, and a unique writable per-run results area; unsupported platforms do not fall back to unsandboxed execution.
- Planner and online research remain disabled by default. Python, API, deterministic harness, Android static QA, and source compilation checks pass; the source candidate is not packaged or device-tested.

## What’s new in v1.5.14

- **Continue an owner-started run:** after the server accepts a run, the phone synchronously saves its job ID, agent ID, and exact HTTPS server URL in app-private preferences. If monitoring is interrupted by leaving or reopening MA-RL, connect securely to that same server and tap **Resume previous run**. Resume polls the existing job with GET; it never submits a second run. No job starts automatically.
- **Honest background behavior:** the remote job may keep running on the server while MA-RL is backgrounded, but app status polling still pauses in the background. Reopening or reconnecting does not cancel the server job; Resume explicitly reattaches monitoring. The pending handle remains after transient errors or a monitoring-window end, and is cleared only after a terminal result or a confirmed missing-job response.
- **Recent run journal:** up to 10 local run records are retained, with output tails capped at 5,000 characters per run. Run history is separate from the pending resume handle; clearing the result journal does not cancel a server job.
- **Validation status:** deterministic Java, server-resource, API, certificate/TLS, static QA, and Android Java compilation checks passed. The signed candidate passed artifact checks but has **not** been tested on a physical Android device or emulator.

## What’s new in v1.5.13

- **Chat continuity:** a bounded recent transcript is stored on this phone; the latest complete user/assistant exchanges restore after reopening the app. The transcript is limited to 12 messages and 64,000 characters. When there is no saved chat, three editable starter prompts offer an easy first step. Clearing saved history asks for confirmation.
- **More resilient Agent monitoring:** temporary network and retryable HTTP failures back off and retry up to three times. Polling pauses when the app is backgrounded and resumes with the foreground lifecycle. Failed reconnects keep the saved server token available for another attempt.
- **Server resource bounds:** only local runnable entries can execute; concurrent HTTP handlers are capped at 32, job history at 100 records (terminal jobs are evicted first), and stored job output at a 20,000-byte tail. Timed-out or detached agent process groups are terminated.
- **Validation status at that release:** Android Java compilation and the signed APK build passed. Deterministic Java, Python server-resource, API characterization, certificate/TLS, and static QA regressions passed. Physical-device checks remained pending.

## What’s new in v1.5.12

- **Experiment Bench:** adds a dedicated tab with curated questions for the existing local MA-RL simulations. The Bench uses the live connected catalog and enables only entries marked `local` and `runnable`.
- **Bounded execution:** each button reuses the existing authenticated, certificate-pinned Agent Hub quick-run flow. It adds no endpoint, custom code input, or full-budget execution; status and output remain under Agents.
- **Scope clarity:** these runs are simulations, not real-world performance tests. External install/study entries stay reference-only, and the resumable-transfer prototype remains disconnected from production downloads.

The v1.5.12 APK also contains the features documented for v1.5.11 below. The current source candidate now has a checked model/runtime provenance manifest and packaged third-party notice; the remaining provenance gaps are described below.

## What’s new in v1.5.11

- **Offline-first startup:** Chat is the first page. The app does not connect to the agent server at launch; connection is initiated from Agents → Server settings when requested.
- **Clear model state:** the Chat screen distinguishes the bundled model, a model installed in private phone storage, and a model loaded for the current app session. The local model and chat generation do not need network access.
- **Privacy defaults:** Bing web search is off unless enabled in Chat privacy & profile. When enabled, up to 250 characters of each non-casual question may be sent to Bing; the response is still generated on the phone.
- **Speech disclosure:** before first microphone use, the app explains that the installed Android speech-recognition provider may send audio off-device. The transcript remains editable before sending. Read aloud uses the installed Android text-to-speech engine.
- **Internet Enhancer:** the app reports the actual number and duration of secure job-status checks for its own agent runs and compares them with a modeled fixed one-second cadence for the same window. The 15-minute schedule model is 92 checks versus 900 (808 fewer, 89.8% modeled); this is not an A/B measurement. Wi-Fi checks remain optional diagnostics and do not change system-wide Wi-Fi speed.
- **Explicit prototype scope:** resumable byte-range transfer code is test-only and not connected to a production app download or live endpoint. The UI labels it as a prototype rather than implying it changes user traffic.
- **Existing security kept:** LAN actions still use the configured authenticated HTTPS server, normal hostname verification, and the pinned certificate fingerprint. Cleartext traffic and Android backup remain disabled; no location, nearby-device, background, or shared-storage permissions are requested.

## Install and use

- This clean source repository does not contain an installable APK. The v1.5.15 source candidate is unbuilt; the v1.5.14 signed artifact remains local-only and is not the current source candidate. Complete the remaining readiness checks and obtain the required authorization before any APK build.
- The APK is over 500 MB because it contains the actual model. Tap **Install model** once to copy about 638 MiB into private app storage; allow about 1.3 GB or more of free storage and ideally 4 GB RAM or better. On later launches, the screen says **Installed on this phone · not loaded for this session** until you load it into memory.
- Ask a question and tap **Send** once the model is ready. Chat runs locally. No server is contacted on app launch.
- In **Chat privacy & profile**, choose the local LUX-style tone or explicitly enable Bing. Bing receives up to 250 characters of non-casual questions while enabled. Greetings and simple acknowledgements remain on-device.
- **Voice** uses the installed Android speech-recognition service; provider behavior and network use depend on the service selected in Android settings. Microphone permission is requested only when you choose Voice. Review and edit the transcript before sending. **Read aloud** uses the installed text-to-speech engine.
- The app stores a bounded recent chat transcript on this phone; clear it from the Chat screen when you want to remove it. The offline model has a static MA-RL project summary, not source-code access or live agent status.

## Agents and secure LAN connection

Open **Agents → Server settings** and connect manually to the existing private/Tailscale HTTPS server. Start the matching server from the workspace root:

```bash
python3 agent_codebase.py serve
```

The server adds its selected private IPv4 address to the certificate SANs. To use a DNS name or a Tailscale address, include the exact identity the phone will enter, for example `python3 agent_codebase.py serve --host 0.0.0.0 --cert-hostname your-device.tailnet.example --cert-ip 100.64.1.2`. Existing certificates missing a requested identity are rejected; `--rotate-certificate` replaces them and changes the fingerprint, which must then be updated in the app. Enter the HTTPS address, access token, and SHA-256 certificate fingerprint. The Android client checks exact platform hostname identity, certificate dates, and the pinned fingerprint, sends the bearer token only over HTTPS, and refuses cleartext connections. The phone does not run LAN discovery. Android backups remain off.

Only local runnable agents can execute. External install/study entries are reference-only. Agent status polling uses an adaptive 2–10 second cadence over the same pinned HTTPS connection. Internet Enhancer stores aggregate status-check counts, elapsed time, and a short status label; separately, the continuity feature stores only an accepted job ID, agent ID, and exact server URL for reattachment. The run journal stores up to ten status/output-tail records locally; neither feature stores the server token, certificate fingerprint, or run prompt. Stopping monitoring or reconnecting does not cancel a job already running on the server.

## Executioner: current source versus APK

The signed v1.5.14 APK remains the earlier single-agent client; it does not contain the new Executioner screen. The current source candidate is v1.5.15 and includes a server-side Executioner API plus the Android **Execute** page. The page can request a model-drafted plan, display the exact registered steps and inputs, and requires a separate **Approve & run** confirmation. It also supports cancellation and refreshes the latest persisted task when reopened. This source candidate has not been packaged into an APK or device-tested.

The server supports only typed capabilities: local project search, fixed quick-agent presets, and optional public-web search. Model proposals are checked against registered capability schemas and invalid/unregistered capabilities are rejected. Plans are limited to eight steps and two concurrent steps; retries use persistent idempotency records. A restricted `input_bindings` form can pass an allowlisted scalar output from a direct dependency into the local `project.search.query` field. Sources are limited to structured search outputs (`query`, `top_result_path`, `answer`, or `first_citation_title`); quick-agent stdout is not referenceable. The resolved query is revalidated and persisted before dispatch, and missing or oversized values fail without starting the dependent search. Web-search inputs must remain literal reviewed text and can never receive bound data. There is no arbitrary shell/code/path capability or external-agent execution. Graceful server shutdown cancels active work, records Executioner tasks as interrupted, and does not automatically resume them; POSIX process-group termination is tested. Windows execution remains fail-closed; the Job Object process-owner primitive is mock-tested, but native Windows cleanup validation and the Windows OS-sandbox backend remain open.

The planner and online search are **disabled by default**. To enable model planning, configure `MA_RL_EXECUTIONER_PLANNER=1`, `MA_RL_OPENROUTER_API_KEY`, and an owner-selected `MA_RL_OPENROUTER_PLANNER_MODEL` in the server environment. The planner sends the goal and public capability IDs, titles, descriptions, input/output schemas, and supported binding fields to OpenRouter; it does not send project source snippets. The app shows this disclosure and possible model charges before sending a goal.

To expose web search as an approved capability, also set `MA_RL_EXECUTIONER_ONLINE_SEARCH=1`, `MA_RL_OPENROUTER_MODEL`, and `MA_RL_OPENROUTER_SEARCH_ENGINE=exa`. Each search is bounded to one tool use and at most three results, returns citations, and sends only the reviewed query to the provider. Search and model usage may incur separate provider charges. See [OpenRouter's server web-search parameters](https://openrouter.ai/docs/guides/features/server-tools/web-search) and [Responses API](https://openrouter.ai/docs/api_reference/responses/overview); the legacy `:online` variant is not used.

The planner call itself only drafts; no step runs until the owner separately approves the exact plan in the app. The Linux server's legacy API, Executioner, and direct CLI entry points now share `execution_sandbox.py`; private server-control data and the host home are not mounted into the agent view. Bubblewrap namespaces and a synthetic security regression verify read-only project files, network denial, cleared environment, isolated outputs, and fail-closed behavior. Optional cgroup v2 aggregate limits are integrated, but live enforcement is unverified on this host because it has no writable delegated subtree; without a configured subtree, only per-process limits apply. Windows remains unsupported/unvalidated, and no phone/device validation has been done for this source candidate. This is a foundation for the owner's long-term goal of a highly autonomous system, not a present claim of superintelligence.

An opt-in live cgroup test is available as `python3 tools/cgroup_live_enforcement_regression.py --pids --memory-oom --cpu`, with `MA_RL_CGROUP_ROOT` set to a dedicated delegated subtree and `MA_RL_REQUIRE_CGROUP_LIMITS=1`. It checks the pids cap and `cgroup.kill`; the memory test lowers only its disposable cgroup to 128 MiB before triggering a contained OOM; the CPU test verifies the one-core setting, then applies a temporary 20% quota to its disposable cgroup for at most 2.5 seconds and checks kernel throttling counters. This host lacks a writable delegated subtree, so live memory, pids, and CPU enforcement remain unverified; native Windows Job Object validation, the Windows OS-sandbox backend, and physical-device validation also remain open.

### Primary objective: build toward superintelligence

The owner's primary objective is to build MA-RL toward a highly autonomous, broadly capable Agent Hub—described aspirationally as a “superintelligent system.” This is the project's direction, not a claim about today's model or software. Near-term progress should be measured through reliable planning, useful project knowledge, validated tool choice, bounded parallel execution, clear approvals, and evidence-backed results. Unrelated feature work should not displace this foundation.

## Android model and native-runtime provenance

`PROVENANCE.json` records the source identities, declared licenses, model digest, native build configuration, and evidence still needed. The bundled `TinyLlama-1.1B-Chat-v1.0` Q4_K_M GGUF is 668,788,096 bytes with SHA-256 `9fecc3b3cd76bba89d504f29b616eedf7da85b96540e490ca5824d3f7d2776a0`; this matches [TheBloke's exact file record](https://huggingface.co/TheBloke/TinyLlama-1.1B-Chat-v1.0-GGUF/blob/c1d7cb837a660d93ba28f936efb148591bfba3e9/tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf). The [TinyLlama base card](https://huggingface.co/TinyLlama/TinyLlama-1.1B-Chat-v1.0) and [TheBloke repository metadata](https://huggingface.co/api/models/TheBloke/TinyLlama-1.1B-Chat-v1.0-GGUF) declare Apache-2.0. The file page says it was made with llama.cpp commit `e39106c` and credits Massed Compute for quantization hardware.

Source history identifies public input candidates, but no run or conversion record binds them as actual inputs: the named 3T parent has `pytorch_model.bin` SHA-256 `2f71ffc2…` at revision `4b8dd7e…`, and Chat-v1.0's “End of training” revision `f14d07e…` has `model.safetensors` SHA-256 `6e6001da…`. The exact conversion command/options and the GGUF source-weight revision remain unknown.

Training metadata is inconsistent across card revisions. The 2023-12-31 Chat-v1.0 card tags OpenAssistant while its prose describes UltraChat and UltraFeedback; a later card tags H4 UltraChat 200k and UltraFeedback Binarized. SlimPajama's card points to subset-specific terms, StarCoderData refers to The Stack source-license/attribution/removal terms, and UltraChat/UltraFeedback MIT declarations do not resolve all nested-source provenance. H4 UltraFeedback history records upstream fixes and TruthfulQA filtering on 2024-01-08, after the release-period model card; the actual training snapshot is unknown. See [`MODEL_DATA_PROVENANCE_RESEARCH.md`](MODEL_DATA_PROVENANCE_RESEARCH.md) for immutable URLs, revisions, and detail.

The native source is [llama.cpp tag b4000](https://github.com/ggml-org/llama.cpp/tree/b4000), commit `c02e5ab2a675c8bc1abc8b1e4cb6a93b26bdcce7`. Its MIT license asset matches the vendored `LICENSE` byte-for-byte. The Android CMake graph is `llama_jni → llama → ggml`; the CPU backend implementation is in ggml's core `ggml-backend.cpp`, not a separate CPU library. The trace lists its compiled core sources and the declared platform inputs (`android`, `log`, `Threads::Threads`, `m`, and Android `dl`). Optional backends and architecture-specific tuning options are explicitly disabled. Kompute is pinned as a submodule but disabled. `GGML_OPENCL` was removed because b4000 neither declares nor consumes that setting. Both manual APK scripts package the Apache-2.0 text, llama.cpp MIT text, and `THIRD_PARTY_NOTICES.txt`, then compare the notice embedded in the archive with its reviewed source.

The source-only dependency trace is [`NATIVE_DEPENDENCY_TRACE.json`](NATIVE_DEPENDENCY_TRACE.json); it is not a binary SBOM. The retained signed v1.5.14 APK was separately inspected read-only: it contains `libllama_jni.so` for arm64-v8a and x86_64, each with `DT_NEEDED` entries for `libandroid.so`, `liblog.so`, `libm.so`, `libdl.so`, and `libc.so`. The trace records the per-ABI ELF SHA-256 values. This is historical evidence for v1.5.14 only; it does not verify the newer v1.5.15 source candidate.

Run `python3 tools/verify_android_provenance.py` to check the model size/hash, llama.cpp origin/commit/tag/clean state, license-copy integrity, source target graph, declared option states, Kompute pin, and notice inclusion in both scripts. No CMake configure, native build, APK packaging, or installation is part of this check. Still open for the current source candidate: binding public checkpoint candidates to the actual fine-tuning and GGUF conversion inputs; exact SFT/DPO dataset revisions and training configuration; independent source-level dataset license/provenance review; the original conversion command/options; actual NDK/compiler/linker versions; generated `.so` contents and final dynamic dependencies; and per-ABI hashes/APK mapping. The source evidence and dataset-card conflict are in [`MODEL_DATA_PROVENANCE_RESEARCH.md`](MODEL_DATA_PROVENANCE_RESEARCH.md). In particular, pinned b4000's `GGML_STATIC=ON` branch adds `-static` within ggml's CMake directory scope; the emitted link command and candidate artifact effect remain unverified. These are separate from live-cgroup enforcement, Windows process cleanup, and physical-device readiness gates.

## Internet Enhancer scope

The request optimization currently applies to MA-RL’s own agent-job status GETs. It reports observed counts and elapsed time per latest run, then compares those observed counts with a same-duration one-second cadence model; the model is a counterfactual, not a parallel baseline run. The page also shows current Android network state and, only when you tap the button, sends three small HTTPS GETs to Google’s connectivity-check endpoint. Google can see the connection’s public IP address. MA-RL does not send the Wi-Fi name or router address.

The byte-range resume helper is a separate test prototype and is not connected to production downloads. It accepts a caller-supplied connection factory; any future production integration must preserve the same HTTPS hostname and certificate-pin checks as the current server connection. The app does not scan nearby networks, request location, toggle Wi-Fi, or claim system-wide speed gains.

## Clean source checkout

This private repository stores the TinyLlama model in Git LFS and pins llama.cpp as a submodule. Install Git LFS, clone recursively, and fetch the model before running source checks:

```bash
git lfs install
git clone --recurse-submodules https://github.com/niksonkodra500-sketch/MA-RL-Clean.git
cd MA-RL-Clean
git lfs pull
```

The local release APKs, generated Android build directory, and signing keys are intentionally not part of this repository.

## Build, tests, and verification

Requirements: JDK 17+, `zip`, Android SDK platform 34/build-tools 34.0.0, NDK 27.2.12479018, CMake 3.22.1, and the bundled model. Pinned llama.cpp source is under `third_party/llama.cpp`; source-level provenance is recorded in `PROVENANCE.json`, and the packaged third-party notice is `app/src/main/assets/licenses/THIRD_PARTY_NOTICES.txt`.

Build the update-compatible signed release with the existing private release keystore and the saved MA-RL signing passphrase supplied through `RELEASE_KEYSTORE_PASSWORD`:

```bash
export ANDROID_SDK_ROOT=/path/to/android-sdk
bash ./build_release_apk.sh --user-authorized-build
```

Both APK build entrypoints refuse to run without `--user-authorized-build`. Use that switch only after readiness is confirmed or the no-build restriction is explicitly lifted; the switch itself is not a readiness attestation. The release builder refuses to create or substitute a signing key. Before publishing, it verifies the release certificate digest, model checksum, package/version, required and disallowed permissions, cleartext policy, native ABIs, alignment, APK signature, and minimum package size. A separate debug/test build uses a different signing identity and cannot update the release install: `bash ./build_apk.sh --user-authorized-build`.

Run the deterministic network-policy, transfer, agent-poll, Executioner and mock-provider harnesses, certificate/SAN regressions, loopback API characterization, and static QA checks with:

```bash
bash tools/run_owned_transfer_tests.sh
python3 tools/certificate_pin_regression.py
python3 tools/tls_san_regression.py
python3 tools/agent_hub_api_characterization.py
python3 tools/executioner_regression.py
python3 tools/executioner_online_regression.py
python3 tools/sandbox_regression.py
python3 tools/windows_job_process_regression.py
python3 tools/verify_android_provenance.py
python3 tools/readiness_attestation.py
python3 tools/readiness_attestation_regression.py
python3 tools/server_resource_regression.py
python3 android-app/tools/verify_android_qa_patch.py
```

The attestation runs isolated Android Java policy/loopback harnesses, static QA checks, and source-provenance verification/regression, then reports source consistency separately from release readiness. It should report `NOT_READY` while any provenance, native Windows, live cgroup, current-candidate binary/SBOM, or device gate remains open; it does not run those live checks or build/package an APK.

A physical Redmi-device check is still needed for first model install/load, offline chat, opt-in Bing, the speech-provider warning and microphone/TTS, secure manual Tailscale connect/run, Experiment Bench catalog/launch/output behavior, and update-install compatibility from a previously installed release. For continuity, start a Bench run, background or close MA-RL, reconnect to the same server, tap **Resume previous run**, confirm the existing result appears without a second POST/run, and verify terminal/missing-job cleanup. For Executioner, verify planner disclosure, exact binding review, resolved-input display, separate approval, cancellation, and that opening Execute never starts a task. The sandbox has been tested in this Linux environment only; Windows behavior, live cgroup enforcement, and device validation remain blockers. No APK was built or packaged for this work.
