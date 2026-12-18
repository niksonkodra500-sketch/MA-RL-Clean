# MA-RL Readiness Gate Audit

**Overall status: NOT_READY.** All 14 audited gates remain open. The available evidence is source inspection, disclosure/provenance review, historical artifact observation, or mocked regression output; it does not establish the missing native Windows, live Linux cgroup, physical-device, current-candidate APK, or run-linked model/training evidence. No gate is closed by this audit.

## 1. Executive status

The project has useful source-level implementation and provenance evidence, but the release candidate cannot yet be declared ready. Several gates require evidence that cannot be produced in this Sandbox: a supported Windows host, a Linux host with a writable delegated cgroup-v2 subtree, a physical Android device, or original immutable training/conversion records. Other gates require a current Android build and APK inspection, which are expressly forbidden until readiness is complete. The historical v1.5.14 APK and mocked Windows regression are retained only as limited, clearly scoped evidence and must not be treated as proof for the current v1.5.15 source candidate or native Windows behavior.

## 2. Fourteen open gates

| Gate | Concrete proof needed | Current blocker | Closure category |
|---|---|---|---|
| **gate_01 — Native Windows Job Object validation** | Native supported-Windows run records showing suspended creation, Job Object assignment before resume, real parent/descendant membership, termination and kill-on-close cleanup, normal-exit cleanup, and assignment/resume failure cleanup. | Only a Sandbox/Linux mocked regression exists; no native Windows process tree, Job Object, handle, or cleanup record. | **External-host/evidence-dependent** |
| **gate_02 — Windows OS sandbox backend** | Implement and wire an AppContainer backend: per-run SID, empty-by-default capability list, read/execute DACLs only on projected source and staged runtime, and write ACLs confined to private per-run output/home/temp directories; `CreateProcessW` with `STARTUPINFOEXW` / `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES`, suspended setup, then Job Object assignment/limits before resume. Roll back all setup failures; run native adversarial tests for filesystem, secrets/environment, network, resources, descendants, cancellation, and cleanup. See [Windows AppContainer source contract](WINDOWS_APPCONTAINER_SOURCE_CONTRACT.md). | Backend is explicitly not implemented; current execution sandbox is Linux-only and Job Object cleanup is not an OS sandbox. No Windows host is available. | **Unimplemented** |
| **gate_03 — Live delegated cgroup enforcement** | On Linux cgroup v2, run the supplied live regression in a dedicated writable delegated subtree with memory, pids, and CPU controls; retain kernel counters, denial/OOM/throttling evidence, descendant cleanup, and cgroup removal records. | No writable delegated cgroup subtree is available. Source implementation and harness are present, but no live kernel run record exists. | **External-host/evidence-dependent** |
| **gate_04 — Physical Android device validation** | Test the exact current APK on a physical supported device: install/model load, offline chat, Bing disclosure, speech/microphone/TTS, secure Tailscale run, Bench behavior, upgrade compatibility, continuity/resume, and Executioner approval/cancellation behavior, with device identity, APK digest, logs, and screenshots/results. | No physical device and no current candidate APK; the no-build/package/install instruction prevents producing the artifact needed for a traceable run. Historical v1.5.14 observations are not current-device proof. | **Blocked by the no-APK instruction** |
| **gate_05 — Current-candidate native binary/SBOM** | Build arm64-v8a and x86_64 current native outputs; capture toolchain/link inputs, per-ABI hashes, packaged inventory, licenses/notices, and a complete APK SBOM bound to actual artifact hashes. | Candidate is unbuilt; complete binary SBOM, current ELF contents, dependencies, hashes, and package mapping are explicitly open. | **Blocked by the no-APK instruction** |
| **gate_06 — Exact parent and chat-checkpoint identity** | Immutable run-linked 3T parent and Chat-v1.0 revisions, input-file digests, and a conversion record binding those inputs to the bundled GGUF digest, command/options, environment, and converter revision. | Public candidate revisions and output hash exist, but no run/conversion record binds the actual parent, Chat checkpoint, or source weights. | **External-host/evidence-dependent** |
| **gate_07 — Exact SFT/DPO datasets and run configuration** | Immutable run-linked dataset/split/shard hashes, preprocessing and filtering logs, loader/configuration details, SFT/DPO settings, seeds, environment, checkpoint binding, and resolution of the OpenAssistant-versus-H4 discrepancy. | No authoritative training manifests, exact input hashes, preprocessing logs, configuration, or training run record; public cards are not proof of actual inputs. | **External-host/evidence-dependent** |
| **gate_08 — Run-linked dataset source/license evidence** | Authoritative pretraining/SFT/DPO run records tied to exact inputs, plus source-level license, attribution, provenance, and removal/opt-out context for those inputs. If independent legal clearance is required for release, retain that review or permission evidence separately. | Five-family publisher-source review is documented. Exact TinyLlama input linkage still needs run records; independent legal clearance has not been completed. | **External-evidence-dependent** |
| **gate_09 — GGUF conversion command and environment** | Immutable converter log naming the actual source-weight digest, exact command/options, quantization settings, converter/llama.cpp revision, environment, and output hash matching the bundled GGUF. | Output identity is pinned, but exact command/options, environment, and source-weight binding are absent. | **External-host/evidence-dependent** |
| **gate_10 — Current-candidate native contents and dependencies** | Authorized clean current build for both ABIs, exact JNI binaries and hashes, retained archive/object evidence, ELF/DT_NEEDED inspection, and later APK mapping if packaging is authorized. | Only source CMake/dependency declarations and historical v1.5.14 ELF observations exist; current candidate is unbuilt and uninspected. | **Blocked by the no-APK instruction** |
| **gate_11 — Actual Android toolchain and linker trace** | Per-ABI immutable CMake/cache/toolchain records, complete emitted compile/link commands and response files, artifact hashes, linker/object-retention evidence, and demonstrated effect of `GGML_STATIC=ON`. | Declared command templates and versions exist, but no captured configure/build/link run or current artifacts; building is forbidden. | **Blocked by the no-APK instruction** |
| **gate_12 — Combined Windows cleanup and OS-sandbox evidence** | Native Windows Job Object process-tree evidence plus an implemented Windows OS sandbox and adversarial native isolation/resource/cleanup tests with reproducible records. | Job Object evidence is mocked only and the OS-sandbox backend is missing; no Windows host exists. | **Unimplemented** |
| **gate_13 — Combined physical-device and live-cgroup evidence** | Both native Linux live cgroup-v2 enforcement through the actual launcher path and physical-device validation of the exact candidate APK, with host/device logs and artifact binding. | No writable delegated cgroup subtree, physical device, or current APK; source/mock evidence cannot substitute. | **Blocked by the no-APK instruction** |
| **gate_14 — Final candidate binary inventory and SBOM** | Authorized current build, final APK ZIP/hash and inventory, per-ABI native hashes/ELF/dependencies, complete SBOM, source-to-package mapping, and verifier output showing the candidate is built and inspected. | Current candidate is unbuilt and current binary/package SBOM mapping is open; historical v1.5.14 evidence is explicitly out of scope. | **Blocked by the no-APK instruction** |

## 3. Duplicate and overlapping entries

The entries intentionally cover different acceptance evidence even when their subject matter overlaps:

- **gate_01, gate_02, and gate_12** all touch Windows process containment. gate_01 accepts only native Job Object ownership and cleanup evidence. gate_02 requires the missing Windows OS-sandbox implementation and its isolation contract/tests. gate_12 is an aggregate gate requiring both domains; passing a mocked Job Object suite does not pass either native Windows requirement.
- **gate_03 and gate_13** both mention delegated cgroups. gate_03 is the standalone Linux kernel-enforcement gate, requiring pids, memory, CPU, counters, and cleanup. gate_13 combines that native host evidence with separate physical-device evidence and requires the actual AgentSandbox path, not only helper tests.
- **gate_04 and gate_13** both mention a physical Android device. gate_04 is the complete device validation checklist. gate_13 uses device evidence only as one half of a combined device-plus-cgroup acceptance record.
- **gate_05, gate_10, gate_11, and gate_14** are related current-artifact gates. gate_05 covers the complete native binary/SBOM chain; gate_10 covers current native contents and dependencies; gate_11 covers the actual toolchain/linker trace; gate_14 covers the final APK inventory and SBOM. Their evidence may be collected in one authorized build bundle, but each acceptance question remains distinct.
- **gate_06, gate_07, gate_08, and gate_09** overlap in model and conversion provenance. gate_06 proves exact parent/checkpoint identity; gate_07 proves exact SFT/DPO inputs and run configuration; gate_08 proves run-linked source/license evidence across training inputs; gate_09 proves the GGUF conversion command and environment. Public model cards, candidate hashes, or the bundled GGUF hash cannot substitute for the missing run-linked records.
- Related evidence mentioned in the findings without declared numeric IDs—exact dataset-license review, exact conversion provenance, current APK/native inventory, and other readiness items—must not be assigned invented gate numbers. The supplied 14 IDs remain the complete audited set.

### Work split: what can advance in this Sandbox vs what closes externally

**Can advance here without building an APK:**

- **Windows (gate_01, gate_02, gate_12):** develop and inspect the missing backend and run source-level or mocked tests. Gate_02 is still an unimplemented code gap; such work would not prove native Job Object behavior or adversarial Windows OS isolation.
- **Cgroups (gate_03, gate_13):** inspect launcher wiring and the live-test harness, and run source/mock checks. These cannot establish kernel-enforced pids, memory/OOM, CPU throttling, or cleanup.
- **Device (gate_04, gate_13):** refine the test matrix and review source-side behavior. No candidate-specific device result can be produced here.
- **Model provenance (gate_06–gate_09):** reconcile existing public-source research with project disclosures and check the wording for consistency. This cannot recreate the missing original training/conversion manifests, exact input digests, run configuration, or converter logs.
- **Current artifacts (gate_05, gate_10, gate_11, gate_14):** inspect source declarations and keep historical v1.5.14 observations correctly scoped. No current-candidate binary, emitted linker record, APK inventory, or candidate-bound SBOM can be produced under the active no-build instruction.

**Requires unavailable resources or later authorization for closure:**

- **Windows (gate_01, gate_02, gate_12):** a supported Windows host is required for native Job Object and adversarial OS-sandbox acceptance evidence; gate_02 also needs the backend implemented before that validation.
- **Cgroups (gate_03, gate_13):** a Linux host with a writable delegated cgroup-v2 subtree is required for live enforcement and kernel-counter evidence.
- **Device (gate_04, gate_13):** a physical supported Android device and the exact candidate APK are required. Producing that APK is separately blocked by the current no-build/package/install instruction.
- **Model provenance (gate_06–gate_09):** immutable run and conversion records must come from the original training/conversion sources; public model pages and output hashes are not substitutes.
- **Current artifacts (gate_05, gate_10, gate_11, gate_14):** actual ABI binaries, linker traces, package inventory, and SBOM require a current authorized build, only after the restriction is lifted and readiness permits it.

The aggregate entries (gate_12–gate_14) close only when their component evidence is complete; reusing a shared evidence bundle does not collapse distinct acceptance criteria.

## 4. Actionable proof plan, ordered by feasibility

1. **Source-only now:** Preserve the current source disclosures and run only permitted read-only checks. Keep mocked Windows output labeled `mocked_regression_only`, keep historical v1.5.14 observations labeled historical, and retain the explicit `NOT_READY`/open statuses. No source or build artifact changes are required for this audit.
2. **Records-first, external evidence:** Obtain immutable training and conversion records from the original owners/environments. Verify parent/checkpoint, dataset/file, preprocessing, configuration, source-weight, converter-command, environment, and output hashes. This can be reviewed without an APK build, but cannot be manufactured in the Sandbox.
3. **Implement the missing Windows backend:** Implement the Windows OS-sandbox contract and fail-closed path. Then, on a supported Windows host, run the native Job Object and adversarial OS-sandbox suites and retain host identity, commands, logs, process-tree, resource, and cleanup evidence.
4. **Native Linux host:** Obtain an operator-delegated writable cgroup-v2 subtree. Run the supplied pids, memory-OOM, CPU, and cleanup checks, then repeat through the actual launch/cleanup path and retain kernel counters and no-orphan evidence.
5. **Authorized current Android build later:** Only after the no-APK restriction is lifted and readiness permits packaging, build both ABIs, capture toolchain/linker records, inspect current ELF/dependencies, produce the APK/SBOM/inventory, and bind all hashes to the reviewed source candidate.
6. **Physical-device run last:** With the exact authorized candidate APK, run the documented device matrix and preserve device identity, APK digest, install/load/chat/provider/Tailscale/Bench/continuity/Executioner results, logs, and screenshots or recordings.

The first two steps are source/record review actions; the Windows, live-cgroup, build, and physical-device steps require later external host/device/run-record access. None should be represented as completed before its specified evidence exists.

## 5. Current constraints

- Only the Linux Sandbox is available; **no Windows host** is available.
- There is **no writable delegated cgroup subtree** for live cgroup-v2 enforcement.
- There is **no physical Android device** available for native validation.
- The user instruction forbids **APK build, packaging, or installation until readiness is complete**.
- The current v1.5.15 source candidate is therefore unbuilt and uninstalled; the retained v1.5.14 APK is historical and not a substitute.
- Source/mock regressions, historical APK observations, and public model cards must not be promoted to native, current-candidate, device, or run-linked training proof.

## 6. Item-agent failures

The supplied findings report **no item-agent failures** (`failures: []`). The open status is due to the evidence and environment constraints above, not a reported agent failure.
