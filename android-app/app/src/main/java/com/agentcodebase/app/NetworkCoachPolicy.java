package com.agentcodebase.app;

/**
 * Deterministic, explainable policy for this app's own transfers only.
 *
 * This class does not inspect Android state, scan Wi-Fi, start probes, switch
 * networks, toggle radios, or perform transfers. The caller supplies a
 * snapshot from approved Android APIs and applies the returned plan.
 */
public final class NetworkCoachPolicy {
    public static final int MAX_CONCURRENT_TRANSFERS = 3;
    public static final long MIN_CHUNK_BYTES = 64L * 1024L;
    public static final long MAX_CHUNK_BYTES = 1024L * 1024L;
    public static final long MAX_RETRY_BACKOFF_SECONDS = 300L;

    private NetworkCoachPolicy() { }

    public enum Transport {
        NONE,
        WIFI,
        CELLULAR,
        ETHERNET,
        VPN,
        OTHER
    }

    public enum Action {
        DEFER,
        RESUME
    }

    /** Immutable app-supplied snapshot; bandwidth is an OS estimate, not a test. */
    public static final class NetworkState {
        public final Transport transport;
        public final boolean connected;
        public final boolean validated;
        public final boolean metered;
        public final int estimatedDownstreamKbps;

        public NetworkState(Transport transport, boolean connected, boolean validated,
                            boolean metered, int estimatedDownstreamKbps) {
            if (estimatedDownstreamKbps < 0) {
                throw new IllegalArgumentException("estimatedDownstreamKbps must be >= 0");
            }
            this.transport = transport == null ? Transport.OTHER : transport;
            this.connected = connected;
            this.validated = validated;
            this.metered = metered;
            this.estimatedDownstreamKbps = estimatedDownstreamKbps;
        }
    }

    /** User-approved transfer preferences and retry history. */
    public static final class TransferRequest {
        public final long totalBytes;
        public final boolean wifiOnly;
        public final boolean allowMetered;
        public final int retryCount;
        public final long secondsSinceLastFailure;

        public TransferRequest(long totalBytes, boolean wifiOnly, boolean allowMetered,
                               int retryCount, long secondsSinceLastFailure) {
            if (totalBytes <= 0) throw new IllegalArgumentException("totalBytes must be > 0");
            if (retryCount < 0) throw new IllegalArgumentException("retryCount must be >= 0");
            if (secondsSinceLastFailure < 0) {
                throw new IllegalArgumentException("secondsSinceLastFailure must be >= 0");
            }
            this.totalBytes = totalBytes;
            this.wifiOnly = wifiOnly;
            this.allowMetered = allowMetered;
            this.retryCount = retryCount;
            this.secondsSinceLastFailure = secondsSinceLastFailure;
        }
    }

    /** A recommendation only; the caller owns scheduling and user messaging. */
    public static final class Decision {
        public final Action action;
        public final boolean wifiOnly;
        public final long retryWaitSeconds;
        public final int maxConcurrentTransfers;
        public final long chunkSizeBytes;
        public final String reason;

        private Decision(Action action, boolean wifiOnly, long retryWaitSeconds,
                         int maxConcurrentTransfers, long chunkSizeBytes, String reason) {
            this.action = action;
            this.wifiOnly = wifiOnly;
            this.retryWaitSeconds = retryWaitSeconds;
            this.maxConcurrentTransfers = maxConcurrentTransfers;
            this.chunkSizeBytes = chunkSizeBytes;
            this.reason = reason;
        }

        public boolean shouldResume() {
            return action == Action.RESUME;
        }
    }

    /**
     * Returns a safe deterministic baseline plan. wifiOnly is honored only when
     * the user explicitly set it in TransferRequest. A VPN transport does not
     * prove that the underlying network is Wi-Fi, so Wi-Fi-only requests defer.
     */
    public static Decision decide(NetworkState network, TransferRequest request) {
        if (network == null) throw new IllegalArgumentException("network must not be null");
        if (request == null) throw new IllegalArgumentException("request must not be null");

        long requiredBackoff = retryDelaySeconds(request.retryCount);
        long remainingBackoff = Math.max(0L, requiredBackoff - request.secondsSinceLastFailure);

        if (!network.connected || network.transport == Transport.NONE) {
            return defer(request, remainingBackoff, "No active network; wait for connectivity.");
        }
        if (!network.validated) {
            return defer(request, remainingBackoff,
                    "The network is not validated for internet access yet.");
        }
        if (network.transport == Transport.OTHER) {
            return defer(request, remainingBackoff,
                    "The active network type is unknown; defer this transfer until it can be classified.");
        }
        if (request.wifiOnly && network.transport != Transport.WIFI) {
            return defer(request, remainingBackoff,
                    "This transfer is Wi-Fi-only, but Wi-Fi is not confirmed as the active transport.");
        }
        if (network.metered && !request.allowMetered) {
            return defer(request, remainingBackoff,
                    "The active network is metered and this transfer does not allow metered data.");
        }
        if (remainingBackoff > 0L) {
            return defer(request, remainingBackoff,
                    "Retry backoff is active after the previous failure.");
        }

        int concurrency;
        long chunkBytes;
        if (network.metered) {
            // Keep bursts small whenever the OS marks the network as metered.
            concurrency = 1;
            chunkBytes = MIN_CHUNK_BYTES;
        } else if (network.transport == Transport.VPN || network.estimatedDownstreamKbps <= 0) {
            // Be conservative when a VPN masks the underlying link or the
            // platform bandwidth estimate is unavailable.
            concurrency = 1;
            chunkBytes = MIN_CHUNK_BYTES * 2L;
        } else if (network.estimatedDownstreamKbps <= 2000) {
            concurrency = 1;
            chunkBytes = MIN_CHUNK_BYTES;
        } else if (network.estimatedDownstreamKbps <= 10000) {
            concurrency = 2;
            chunkBytes = 256L * 1024L;
        } else {
            concurrency = MAX_CONCURRENT_TRANSFERS;
            chunkBytes = MAX_CHUNK_BYTES;
        }

        chunkBytes = Math.min(chunkBytes, Math.max(MIN_CHUNK_BYTES, request.totalBytes));
        return new Decision(Action.RESUME, request.wifiOnly, 0L, concurrency, chunkBytes,
                "Transfer may resume using the app's bounded network settings.");
    }

    /** Exponential backoff: 1, 2, 4… seconds, capped at five minutes. */
    public static long retryDelaySeconds(int retryCount) {
        if (retryCount < 0) throw new IllegalArgumentException("retryCount must be >= 0");
        if (retryCount == 0) return 0L;
        int exponent = Math.min(retryCount - 1, 30);
        long delay = 1L << exponent;
        return Math.min(delay, MAX_RETRY_BACKOFF_SECONDS);
    }

    /**
     * Simple offline evaluator score, not an online learner. Units are deliberately
     * coarse: +100 for completion, -1 per 50 seconds, -5 per MiB of metered data,
     * -2 per retry, and -1 per caller-defined wake-cost unit.
     */
    public static double scoreOutcome(boolean completed, long elapsedSeconds,
                                      long meteredBytes, int retries, int wakeCostUnits) {
        if (elapsedSeconds < 0 || meteredBytes < 0 || retries < 0 || wakeCostUnits < 0) {
            throw new IllegalArgumentException("outcome values must be non-negative");
        }
        double score = completed ? 100.0 : 0.0;
        score -= elapsedSeconds / 50.0;
        score -= (meteredBytes / (1024.0 * 1024.0)) * 5.0;
        score -= retries * 2.0;
        score -= wakeCostUnits;
        return score;
    }

    private static Decision defer(TransferRequest request, long waitSeconds, String reason) {
        return new Decision(Action.DEFER, request.wifiOnly, waitSeconds, 0, 0L, reason);
    }
}
