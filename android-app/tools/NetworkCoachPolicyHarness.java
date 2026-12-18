package com.agentcodebase.app;

/**
 * Dependency-free smoke/regression harness for NetworkCoachPolicy.
 * Run with javac + java; no Android SDK, JUnit, or Android device required.
 */
public final class NetworkCoachPolicyHarness {
    private static int checks;

    private NetworkCoachPolicyHarness() { }

    public static void main(String[] args) {
        testOfflineAndUnvalidatedNetworksDefer();
        testExplicitWifiOnlyPreference();
        testMeteredPolicy();
        testRetryBackoff();
        testBoundedTransferTuning();
        testOutcomeScorePenalties();
        runSyntheticTraceSet();
        System.out.println("NetworkCoachPolicy: " + checks + " checks passed (synthetic traces only).");
    }

    private static void testOfflineAndUnvalidatedNetworksDefer() {
        NetworkCoachPolicy.TransferRequest normal = request(false, true, 0, 0);
        NetworkCoachPolicy.Decision offline = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.NONE, false, false, false, 0), normal);
        equal(NetworkCoachPolicy.Action.DEFER, offline.action, "offline defers");

        NetworkCoachPolicy.Decision captive = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.WIFI, true, false, false, 50000), normal);
        equal(NetworkCoachPolicy.Action.DEFER, captive.action, "unvalidated network defers");

        NetworkCoachPolicy.Decision unknown = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.OTHER, true, true, false, 50000), normal);
        equal(NetworkCoachPolicy.Action.DEFER, unknown.action, "unclassified active transport defers");
    }

    private static void testExplicitWifiOnlyPreference() {
        NetworkCoachPolicy.TransferRequest wifiOnly = request(true, true, 0, 0);
        NetworkCoachPolicy.Decision cellular = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.CELLULAR, true, true, false, 20000), wifiOnly);
        equal(NetworkCoachPolicy.Action.DEFER, cellular.action, "Wi-Fi-only request defers on cellular");
        check(cellular.wifiOnly, "decision preserves explicit Wi-Fi-only setting");

        NetworkCoachPolicy.Decision vpn = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.VPN, true, true, false, 20000), wifiOnly);
        equal(NetworkCoachPolicy.Action.DEFER, vpn.action, "Wi-Fi-only request defers when VPN hides underlying Wi-Fi");

        NetworkCoachPolicy.Decision wifi = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.WIFI, true, true, false, 5000), wifiOnly);
        equal(NetworkCoachPolicy.Action.RESUME, wifi.action, "explicit Wi-Fi-only request resumes on confirmed Wi-Fi");
    }

    private static void testMeteredPolicy() {
        NetworkCoachPolicy.Decision blocked = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.WIFI, true, true, true, 50000),
                request(false, false, 0, 0));
        equal(NetworkCoachPolicy.Action.DEFER, blocked.action, "metered network defers unless allowed");

        NetworkCoachPolicy.Decision allowed = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.CELLULAR, true, true, true, 50000),
                request(false, true, 0, 0));
        equal(NetworkCoachPolicy.Action.RESUME, allowed.action, "metered transfer resumes only when explicitly allowed");
        equal(1, allowed.maxConcurrentTransfers, "metered transfer uses one concurrent request");
        equal(64L * 1024L, allowed.chunkSizeBytes, "metered transfer uses small bounded chunks");
    }

    private static void testRetryBackoff() {
        equal(0L, NetworkCoachPolicy.retryDelaySeconds(0), "no retry has no backoff");
        equal(1L, NetworkCoachPolicy.retryDelaySeconds(1), "first retry backs off one second");
        equal(16L, NetworkCoachPolicy.retryDelaySeconds(5), "fifth retry backs off sixteen seconds");
        equal(300L, NetworkCoachPolicy.retryDelaySeconds(100), "backoff caps at five minutes");

        NetworkCoachPolicy.Decision waiting = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.WIFI, true, true, false, 5000),
                request(false, true, 5, 10));
        equal(NetworkCoachPolicy.Action.DEFER, waiting.action, "active backoff defers");
        equal(6L, waiting.retryWaitSeconds, "remaining backoff is reported");

        NetworkCoachPolicy.Decision ready = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.WIFI, true, true, false, 5000),
                request(false, true, 5, 16));
        equal(NetworkCoachPolicy.Action.RESUME, ready.action, "transfer resumes after backoff expires");
    }

    private static void testBoundedTransferTuning() {
        NetworkCoachPolicy.Decision slow = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.WIFI, true, true, false, 1000),
                request(false, true, 0, 0));
        equal(1, slow.maxConcurrentTransfers, "slow link uses one transfer");
        equal(64L * 1024L, slow.chunkSizeBytes, "slow link uses minimum chunk");

        NetworkCoachPolicy.Decision medium = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.WIFI, true, true, false, 5000),
                request(false, true, 0, 0));
        equal(2, medium.maxConcurrentTransfers, "medium estimate uses two transfers");
        equal(256L * 1024L, medium.chunkSizeBytes, "medium estimate uses 256 KiB chunks");

        NetworkCoachPolicy.Decision fast = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.ETHERNET, true, true, false, 50000),
                request(false, true, 0, 0));
        equal(NetworkCoachPolicy.MAX_CONCURRENT_TRANSFERS, fast.maxConcurrentTransfers,
                "fast estimate remains concurrency-capped");
        equal(NetworkCoachPolicy.MAX_CHUNK_BYTES, fast.chunkSizeBytes, "fast estimate remains chunk-capped");

        NetworkCoachPolicy.Decision unknown = NetworkCoachPolicy.decide(
                state(NetworkCoachPolicy.Transport.WIFI, true, true, false, 0),
                request(false, true, 0, 0));
        equal(1, unknown.maxConcurrentTransfers, "unknown estimate uses conservative concurrency");
    }

    private static void testOutcomeScorePenalties() {
        double completed = NetworkCoachPolicy.scoreOutcome(true, 50, 0, 0, 0);
        double incomplete = NetworkCoachPolicy.scoreOutcome(false, 50, 0, 0, 0);
        check(completed > incomplete, "completion is rewarded");

        double lowCost = NetworkCoachPolicy.scoreOutcome(true, 50, 0, 0, 0);
        double highMetered = NetworkCoachPolicy.scoreOutcome(true, 50, 2L * 1024L * 1024L, 0, 0);
        check(lowCost > highMetered, "metered bytes are penalized");

        double noRetry = NetworkCoachPolicy.scoreOutcome(true, 50, 0, 0, 0);
        double retry = NetworkCoachPolicy.scoreOutcome(true, 50, 0, 2, 0);
        check(noRetry > retry, "retries are penalized");

        double noWake = NetworkCoachPolicy.scoreOutcome(true, 50, 0, 0, 0);
        double wake = NetworkCoachPolicy.scoreOutcome(true, 50, 0, 0, 2);
        check(noWake > wake, "wake cost is penalized");

        double faster = NetworkCoachPolicy.scoreOutcome(true, 50, 0, 0, 0);
        double slower = NetworkCoachPolicy.scoreOutcome(true, 100, 0, 0, 0);
        check(faster > slower, "delay is penalized");
    }

    /** A fixed synthetic trace set; it does not issue network requests or train online. */
    private static void runSyntheticTraceSet() {
        int resumed = 0;
        int deferred = 0;
        NetworkCoachPolicy.NetworkState[] trace = new NetworkCoachPolicy.NetworkState[] {
                state(NetworkCoachPolicy.Transport.NONE, false, false, false, 0),
                state(NetworkCoachPolicy.Transport.WIFI, true, false, false, 12000),
                state(NetworkCoachPolicy.Transport.CELLULAR, true, true, true, 8000),
                state(NetworkCoachPolicy.Transport.WIFI, true, true, false, 1500),
                state(NetworkCoachPolicy.Transport.WIFI, true, true, false, 8000),
                state(NetworkCoachPolicy.Transport.ETHERNET, true, true, false, 30000),
                state(NetworkCoachPolicy.Transport.VPN, true, true, false, 0)
        };
        for (int i = 0; i < trace.length; i++) {
            NetworkCoachPolicy.TransferRequest transfer = request(false, i != 2, 0, 0);
            NetworkCoachPolicy.Decision decision = NetworkCoachPolicy.decide(trace[i], transfer);
            if (decision.shouldResume()) {
                resumed++;
                check(decision.maxConcurrentTransfers >= 1
                                && decision.maxConcurrentTransfers <= NetworkCoachPolicy.MAX_CONCURRENT_TRANSFERS,
                        "synthetic trace concurrency stays within cap");
                check(decision.chunkSizeBytes >= NetworkCoachPolicy.MIN_CHUNK_BYTES
                                && decision.chunkSizeBytes <= NetworkCoachPolicy.MAX_CHUNK_BYTES,
                        "synthetic trace chunk size stays within cap");
            } else {
                deferred++;
            }
        }
        equal(4, resumed, "synthetic trace resume count");
        equal(3, deferred, "synthetic trace defer count");
    }

    private static NetworkCoachPolicy.NetworkState state(NetworkCoachPolicy.Transport transport,
                                                          boolean connected, boolean validated,
                                                          boolean metered, int downstreamKbps) {
        return new NetworkCoachPolicy.NetworkState(transport, connected, validated, metered, downstreamKbps);
    }

    private static NetworkCoachPolicy.TransferRequest request(boolean wifiOnly, boolean allowMetered,
                                                               int retries, long secondsSinceFailure) {
        return new NetworkCoachPolicy.TransferRequest(64L * 1024L * 1024L, wifiOnly, allowMetered,
                retries, secondsSinceFailure);
    }

    private static void check(boolean condition, String message) {
        checks++;
        if (!condition) throw new AssertionError(message);
    }

    private static void equal(long expected, long actual, String message) {
        checks++;
        if (expected != actual) throw new AssertionError(message + ": expected " + expected + ", got " + actual);
    }

    private static void equal(int expected, int actual, String message) {
        equal((long) expected, (long) actual, message);
    }

    private static void equal(Object expected, Object actual, String message) {
        checks++;
        if (expected == null ? actual != null : !expected.equals(actual)) {
            throw new AssertionError(message + ": expected " + expected + ", got " + actual);
        }
    }
}
