# Windows AppContainer Source Contract

**Status: design contract only.** The Windows backend is not implemented, and shared agent execution remains fail-closed on Windows. This document defines the implementation boundary and evidence required before any Windows execution path can be enabled. A source-level contract or mocked regression is not native isolation proof.

## Isolation boundary

AppContainer isolation and Job Object process-tree ownership are separate controls. The AppContainer token and explicit ACLs must restrict filesystem, registry, device, and network access. A Job Object may own descendants, terminate the tree, and apply resource limits; it is not an OS sandbox and cannot substitute for AppContainer.

## Required setup before user code can run

Create a bounded per-run workspace from the existing filtered-source policy. Keep the source/runtime view immutable and provide distinct private output, home, and temp directories. Do not grant access to the original project tree, user profile, credentials, arbitrary temporary directories, host control files, or unrelated IPC. Reject reparse-point escapes and canonicalize every path before applying permissions.

Create or resolve a per-run AppContainer SID and begin with an empty capability list. Apply and verify explicit DACLs before launch: read/list/execute only for the projected source and required runtime files; write access only for that run's output plus private per-run home and temp directories. Those directories must not expose host profile or system temp areas. Preserve only the minimum owner/system recovery permissions; do not broaden access to `Everyone` or the interactive user.

Create the agent with `CreateProcessW` and `STARTUPINFOEXW`. Set `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` with the selected AppContainer SID and capability allowlist, and use `EXTENDED_STARTUPINFO_PRESENT` plus `CREATE_SUSPENDED`. Supply an explicit sanitized environment and avoid unintended inherited handles. Do not use ordinary `subprocess.Popen` as a fallback: it does not establish an AppContainer token.

Before resuming the primary thread, configure and assign the process to its Job Object, with kill-on-close and reviewed resource limits. If profile/SID setup, ACL application or verification, process-attribute setup, process creation, Job Object configuration/assignment, or resume fails, terminate and reap any suspended process, close every handle, remove per-run ACL/profile state, and report a sandbox-unavailable error. No agent code may execute before all isolation setup succeeds.

## Source-only coordinator requirements

The unintegrated `windows_appcontainer.py` prototype rebuilds and compares the full least-privilege plan at `start()`, then requires evidence for the profile SID and empty capabilities, exact effective ACL grants, Job Object kill-on-close/limits/breakaway policy, suspended process state and inherited standard handles, job assignment, and resume count. Cleanup must retain process/job/profile state until termination and reaping are confirmed; partial cleanup remains retryable. These are mockable interface requirements, not proof that Windows enforced the reported state.

Plan preflight resolves existing paths and performs filesystem reads. It is not a pure/no-I/O operation, is not reparse-safe on Windows, and cannot close path TOCTOU races. A native adapter must use stable handles and reject reparse points throughout the complete path walk while verifying effective ACLs and native process/job state.

Any native creation operation that cannot return verified evidence must unwind its partial state before raising. Cleanup calls must confirm successful transitions, preserve handles or an adapter-owned recovery record on errors, and normalize already-completed cleanup on retry rather than exposing unsafe double-close behavior.

## Fail-closed integration rule

The shared `AgentSandbox` dispatcher must continue to reject Windows until the integrated backend has passed native validation and the readiness state is explicitly updated from its current `not_implemented` status. There must be no Job-Object-only route and no automatic fallback to an unsandboxed child process. The Linux backend and its tests remain independent.

The provenance manifest tracks `windows_os_sandbox_source` separately from readiness. Any future `implemented_unverified` or `verified` claim must be paired with `integrated`, a `windows_appcontainer.py` module defining `WindowsAppContainerBackend`, and a dispatcher reference in `execution_sandbox.py`. Native verification remains a separate evidence requirement.

## Evidence required to close the gate

A supported Windows host must demonstrate, with reproducible commands and retained logs, that the actual shared execution path enforces: outside-workspace file and secret denial; source/runtime read-only and writes confined to that run's output, home, and temp directories; no inherited secrets or unintended handles; denied network access with no capabilities; resource limits; descendant containment; cancellation and cleanup; and safe rollback for each setup failure. Include host/OS identity, process and AppContainer SID evidence, effective ACL checks, Job Object membership/limits, and proof that no process runs before the suspended setup barrier. Mock tests on Linux can verify call ordering and rollback contracts only; they cannot verify SID/token behavior, effective DACL enforcement, network isolation, Job Object kernel behavior, or native cleanup.

## Microsoft references

- [Implementing an AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer)
- [UpdateProcThreadAttribute](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute)
- [Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)
