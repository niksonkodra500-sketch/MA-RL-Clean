#!/usr/bin/env python3
"""Static regression checks for the MA-RL Android release candidate."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = (ROOT / "app/src/main/AndroidManifest.xml").read_text()
ACTIVITY = (ROOT / "app/src/main/java/com/agentcodebase/app/MainActivity.java").read_text()
PIN_HELPER = (ROOT / "app/src/main/java/com/agentcodebase/app/CertificatePinVerifier.java").read_text()
SERVER = (ROOT.parent / "agent_server.py").read_text()
EXECUTIONER = (ROOT.parent / "executioner.py").read_text()
CODEBASE = (ROOT.parent / "agent_codebase.py").read_text()
SANDBOX = (ROOT.parent / "execution_sandbox.py").read_text()
NETWORK = (ROOT / "app/src/main/java/com/agentcodebase/app/WifiOptimizerView.java").read_text()
POLL = (ROOT / "app/src/main/java/com/agentcodebase/app/AgentJobPollSchedule.java").read_text()
CHAT_CODEC = (ROOT / "app/src/main/java/com/agentcodebase/app/ChatHistoryCodec.java").read_text()
POLL_FAILURE = (ROOT / "app/src/main/java/com/agentcodebase/app/AgentPollFailurePolicy.java").read_text()
PENDING_POLICY = (ROOT / "app/src/main/java/com/agentcodebase/app/AgentPendingRunPolicy.java").read_text()
RUN_HISTORY_CODEC = (ROOT / "app/src/main/java/com/agentcodebase/app/AgentRunHistoryCodec.java").read_text()
BENCH = (ROOT / "app/src/main/java/com/agentcodebase/app/ExperimentBenchView.java").read_text()
EXECUTIONER_VIEW = (ROOT / "app/src/main/java/com/agentcodebase/app/ExecutionerView.java").read_text()
TEST_BUILDER = (ROOT / "build_apk.sh").read_text()
RELEASE_BUILDER = (ROOT / "build_release_apk.sh").read_text()
APK_SERVER = (ROOT / "serve_release_apk.py").read_text()
RESOURCE_TEST = (ROOT.parent / "tools/server_resource_regression.py").read_text()
README = (ROOT / "README.md").read_text()

checks = []


def require(condition, message):
    if not condition:
        raise AssertionError(message)
    checks.append(message)


require('package="com.agentcodebase.app"' in MANIFEST, "package identity preserved")
require('android:versionCode="21"' in MANIFEST and 'android:versionName="1.5.15"' in MANIFEST,
        "source candidate manifest version is 1.5.15 / code 21")
require("SOURCE_VERSION_CODE" in TEST_BUILDER and "SOURCE_VERSION_NAME" in TEST_BUILDER
        and 'TEST_VERSION_CODE=$((SOURCE_VERSION_CODE + 1))' in TEST_BUILDER,
        "test APK metadata derives from the current manifest")
require("MAX_MESSAGES = 12" in CHAT_CODEC and "MAX_CHARACTERS = 64000" in CHAT_CODEC
        and 'ChatHistoryCodec.decode(history.getString(CHAT_HISTORY_KEY' in ACTIVITY
        and 'ChatHistoryCodec.encode(snapshot)' in ACTIVITY,
        "recent chat persistence is versioned and bounded on-device")
require('"Explain MA-RL"' in ACTIVITY and '"Suggest an experiment"' in ACTIVITY
        and '"Compare Q-learning and DQN"' in ACTIVITY
        and '"Clear this chat?"' in ACTIVITY and '.setPositiveButton("Clear chat"' in ACTIVITY,
        "empty chat offers editable starter prompts and history clearing requires confirmation")
require('android:usesCleartextTraffic="false"' in MANIFEST and 'android:allowBackup="false"' in MANIFEST,
        "cleartext traffic and Android backup remain disabled")
permissions = re.findall(r'<uses-permission android:name="([^"]+)"', MANIFEST)
require(set(permissions) == {
    "android.permission.INTERNET",
    "android.permission.ACCESS_NETWORK_STATE",
    "android.permission.ACCESS_WIFI_STATE",
    "android.permission.RECORD_AUDIO",
}, "manifest retains only internet, network state, Wi-Fi state and on-demand audio permissions")
require(not any("LOCATION" in permission or "NEARBY" in permission or "STORAGE" in permission
                for permission in permissions), "no location, nearby-device, or shared-storage permission")
require('"https://connectivitycheck.gstatic.com/generate_204"' in NETWORK,
        "connectivity test uses the stable Google endpoint")
require("marlnet=" not in NETWORK and "generate_204?" not in NETWORK,
        "connectivity URL contains no hidden timestamp parameter")
require("connectivitycheck.gstatic.com" in NETWORK and "public IP address" in NETWORK,
        "Google endpoint and public-IP disclosure remain visible")
require("Improve MA-RL requests" in NETWORK and "system-wide Wi-Fi speed" in NETWORK,
        "Internet Enhancer focuses on app-owned requests and avoids system-wide speed claims")
require("recordAgentStatusMetrics" in ACTIVITY and "agent_status_checks" in NETWORK
        and "agent_status_elapsed_ms" in NETWORK,
        "actual MA-RL agent status request count and elapsed time are stored and rendered")
require("scheduledRequestCount" in POLL and "oneSecondReferenceCount" in POLL
        and "not a live A/B test" in NETWORK,
        "request comparison is modeled and disclosed rather than presented as an A/B result")
require("RESUMABLE TRANSFER · TEST PROTOTYPE" in NETWORK
        and "not wired to production app downloads" in NETWORK,
        "resumable transfer prototype remains clearly outside production paths")
require("initialModelStatus()" in ACTIVITY and "Installed on this phone" in ACTIVITY
        and "loaded for this session" in ACTIVITY,
        "model installed-on-device and loaded-this-session states are distinct")
require('serverSummaryView = text("Offline-first: no server is contacted at launch.' in ACTIVITY
        and "setStatus(\"Offline-first · no server connection is made at launch." in ACTIVITY,
        "offline-first startup is explained")
on_create = re.search(r"protected void onCreate\(Bundle savedInstanceState\) \{(.*?)\n    \}", ACTIVITY, re.S)
require(on_create is not None and "connectThisAgent()" not in on_create.group(1),
        "launch does not automatically contact the agent server")
require("appInForeground = false;" in ACTIVITY and "appInForeground = true;" in ACTIVITY
        and "Status checks pause in the background." in ACTIVITY
        and "MAX_TRANSIENT_POLL_RETRIES = 3" in ACTIVITY
        and "AgentPollFailurePolicy.isTransientNetworkFailure(error)" in ACTIVITY
        and "statusCode == 408 || statusCode == 429 || statusCode >= 500" in POLL_FAILURE,
        "agent polling pauses in background and retries only classified transient failures")
require("savePendingAgentRun(jobId, agentId, base)" in ACTIVITY
        and "PENDING_RUN_JOB_KEY" in ACTIVITY and "PENDING_RUN_SERVER_KEY" in ACTIVITY
        and ".commit()" in ACTIVITY and "AgentPendingRunPolicy.isValidJobId(jobId)" in ACTIVITY,
        "accepted Agent job ID, agent ID and exact server URL are synchronously persisted with validation")
require("startAgentRun(pending.agentId, pending.jobId)" in ACTIVITY
        and "AgentPendingRunPolicy.belongsToSameServer(pending.serverUrl, connectedServerUrl)" in ACTIVITY
        and "no new run was started" in ACTIVITY
        and "AgentPendingRunPolicy.confirmsJobMissing" in ACTIVITY,
        "resume requires the same server, reuses the saved job, and clears only confirmed missing/terminal work")
require("if (!isRunnableAgent(selectedAgent) && resumedJobId == null)" in ACTIVITY
        and "runHttpGet(run, base + \"/api/jobs/\" + jobId" in ACTIVITY,
        "only new runs require a currently runnable catalog entry; resumed jobs use status GETs")
require("isConfirmedMissingJob(pollError)" in ACTIVITY
        and ACTIVITY.index("isConfirmedMissingJob(pollError)") < ACTIVITY.index("isTransientPollFailure(pollError)"),
        "transient and uncertain polling failures retain the pending job handle")
require("MAX_RUNS = 10" in RUN_HISTORY_CODEC and "MAX_OUTPUT_CHARACTERS = 5000" in RUN_HISTORY_CODEC,
        "local run journal is capped at ten records with bounded output tails")
require('chatPrefs.getBoolean("web_search_enabled", false)' in ACTIVITY
        and "Off by default." in ACTIVITY,
        "Bing web search is opt-in on fresh installs with an adjacent data disclosure")
require("About Android speech recognition" in ACTIVITY
        and "audio may be sent off-device" in ACTIVITY
        and "speech_provider_disclosure_seen" in ACTIVITY,
        "first-use speech-provider disclosure precedes microphone recognition")
require('" tab" + (selected ? ", selected" : "")' in ACTIVITY
        and 'tab == networkTabButton ? "Internet Enhancer"' in ACTIVITY,
        "navigation exposes selected state and names the Enhancer for accessibility")
require('benchTabButton = button("Bench", false)' in ACTIVITY
        and 'benchTabButton.setOnClickListener(v -> showAppPage(3))' in ACTIVITY
        and 'new ExperimentBenchView(this, this::runExperimentFromBench)' in ACTIVITY,
        "Experiment Bench has its own restorable top-level page")
require("Only entries marked local and runnable" in BENCH
        and "fixed quick arguments" in BENCH and "onRunExperiment(experiment.id)" in BENCH
        and "runSelected();" in ACTIVITY,
        "Bench launches only live-catalog runnable presets through the existing Agent Hub run flow")
require("/api/" not in BENCH and "HttpURLConnection" not in BENCH
        and "full-budget jobs" in BENCH,
        "Bench adds no network route and clearly excludes custom/full-budget execution")
require("STATE_SELECTED_APP_PAGE" in ACTIVITY
        and "savedInstanceState.getInt(STATE_SELECTED_APP_PAGE, 0)" in ACTIVITY
        and "outState.putInt(STATE_SELECTED_APP_PAGE, activeAppPage)" in ACTIVITY,
        "selected top-level tab survives Activity recreation")
show_page = re.search(r"private void showAppPage\(int page\) \{(.*?)\n    \}", ACTIVITY, re.S)
require(show_page is not None and "showServerSettings(false);" in show_page.group(1),
        "leaving/reopening top-level pages clears nested Server Settings state")
connect_to = re.search(r"private void connectTo\(String base, String token, String fingerprint, long attemptId\) throws Exception \{(.*?)\n    \}", ACTIVITY, re.S)
require(connect_to is not None and 'String resolvedBase = "https://" + parsed.getAuthority();' in connect_to.group(1)
        and "selectedAddress.getHostAddress()" not in connect_to.group(1),
        "configured hostname is retained in URLs used for TLS identity")
require("connection.setHostnameVerifier(HttpsURLConnection.getDefaultHostnameVerifier());" in ACTIVITY
        and "connection.setHostnameVerifier((hostname, session) -> true)" not in ACTIVITY,
        "normal platform hostname verification is enabled")
require("CertificatePinVerifier.verify(chain, expected);" in ACTIVITY
        and "leaf.checkValidity();" in PIN_HELPER
        and "MessageDigest.isEqual(expectedPin, actualPin)" in PIN_HELPER,
        "pinned HTTPS checks certificate validity dates and exact SHA-256 identity")
require('"DNS:" + name not in existing_dns' in SERVER or 'name not in existing_dns' in SERVER
        and "name not in existing_dns" in SERVER and "--cert-hostname" in SERVER
        and "--cert-ip" in SERVER and "--rotate-certificate" in SERVER,
        "server provisions and verifies exact requested DNS/IP SANs")
require('if req.get("full") is True:' in SERVER
        and "full runs are disabled in this pilot" in SERVER
        and "args=(job_id, entry, False, cancel_event)" in SERVER,
        "server rejects full-budget requests before queueing and always uses quick args")
require("MAX_HTTP_WORKERS = 32" in SERVER and "MAX_RETAINED_JOBS = 100" in SERVER
        and "MAX_JOB_OUTPUT_BYTES = 20_000" in SERVER
        and "_terminate_job_process(proc)" in SERVER
        and "descendant processes that retain stdout" in RESOURCE_TEST,
        "server bounds request workers, job history and output, and tests descendant cleanup")
require("shutdown_active_work(EXECUTIONER)" in SERVER
        and "server is shutting down; no new run was started" in SERVER
        and "signal.signal(signal.SIGTERM, _graceful_stop_signal)" in SERVER
        and "server_shutdown_requested" in (ROOT.parent / "executioner.py").read_text()
        and "graceful shutdown" in RESOURCE_TEST
        and "SIGTERM enters the same graceful cleanup path" in RESOURCE_TEST,
        "graceful service shutdown handles SIGTERM, stops owned runs, records interrupted tasks, and blocks new admission")
require("sandbox = AgentSandbox(ROOT" in SERVER
        and "sandbox = AgentSandbox(self.root" in EXECUTIONER
        and "sandbox = AgentSandbox(ROOT" in CODEBASE,
        "legacy API, Executioner, and direct CLI local-agent entry points share the sandbox wrapper")
require('"--unshare-all"' in SANDBOX and '"--cap-drop"' in SANDBOX
        and '"--ro-bind"' in SANDBOX and '"--bind"' in SANDBOX
        and '"--clearenv"' in SANDBOX and '"--as-pid-1"' in SANDBOX
        and "SandboxUnavailable" in SANDBOX,
        "sandbox uses isolated namespaces, read-only source, bounded writable output, cleared environment, and fails closed")
require("Linux bubblewrap isolation" in README and "Windows behavior" in README
        and "No APK was built or packaged for this work" in README,
        "release notes state the Linux-only boundary, remaining platform validation, and unchanged APK gate")
require('RELEASE_VERSION="1.5.15"' in RELEASE_BUILDER and 'RELEASE_CODE="21"' in RELEASE_BUILDER,
        "signed release builder targets the v1.5.15 source candidate / code 21")
require('releases/v1.5.14/MA-RL-Agent-Hub-v1.5.14.apk' in APK_SERVER
        and 'FILENAME = "MA-RL-Agent-Hub-v1.5.14.apk"' in APK_SERVER,
        "local APK helper serves the latest actually signed v1.5.14 artifact")
require("v1.5.14" in README
        and "no APK binaries are included in this clean source repository" in README
        and "current source manifest is v1.5.15" in README
        and "not been packaged" in README
        and "releases/v1.5.13/MA-RL-Agent-Hub-v1.5.13.apk" not in README,
        "release notes distinguish the local-only v1.5.14 artifact from the un-packaged v1.5.15 source candidate")
require("server-side Executioner API" in README and "only typed capabilities" in README
        and "restricted `input_bindings` form" in README
        and "Web-search inputs must remain literal reviewed text" in README
        and "resolved query is revalidated and persisted before dispatch" in README
        and "no arbitrary shell/code/path capability" in README,
        "documentation identifies the bounded dataflow contract and external-query privacy boundary")
require('optJSONArray("input_bindings")' in EXECUTIONER_VIEW
        and 'optJSONObject("resolved_input")' in EXECUTIONER_VIEW
        and "online search inputs remain literal reviewed text" in EXECUTIONER_VIEW,
        "Execute page shows reviewed bindings, exact resolved inputs, and the external-query boundary")
require('"$BT/zipalign" -c -v 4 "$APK"' in RELEASE_BUILDER,
        "release builder checks alignment after signing")
require("ACCESS_WIFI_STATE" in RELEASE_BUILDER and "RECORD_AUDIO" in RELEASE_BUILDER
        and "Unexpected location, nearby-device, or shared-storage permission" in RELEASE_BUILDER,
        "release builder checks expected permission surface and rejects sensitive additions")
require("actual counts and elapsed time" in README or "actual number and duration" in README,
        "release documentation distinguishes observed measurements from schedule modeling")

print(f"Android QA patch: {len(checks)} static regression checks passed.")
for check in checks:
    print(f"PASS: {check}")
