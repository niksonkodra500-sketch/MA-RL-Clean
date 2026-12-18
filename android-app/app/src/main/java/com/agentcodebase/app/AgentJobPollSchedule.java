package com.agentcodebase.app;

/** Polling cadence for the buffered agent-job status endpoint. */
final class AgentJobPollSchedule {
    static final long MAX_WINDOW_MS = 15L * 60L * 1000L;
    private static final long INITIAL_DELAY_MS = 2_000L;
    private static final long DELAY_STEP_MS = 2_000L;
    private static final long MAX_DELAY_MS = 10_000L;

    private AgentJobPollSchedule() { }

    /** Returns the delay after poll index 0, 1, ...; later polls stay at the cap. */
    static long delayAfterPollMillis(int pollIndex) {
        long nonNegativeIndex = Math.max(0L, (long) pollIndex);
        return Math.min(MAX_DELAY_MS, INITIAL_DELAY_MS + DELAY_STEP_MS * nonNegativeIndex);
    }

    /** Number of status checks from t=0 at a fixed one-second cadence in a window. */
    static int oneSecondReferenceCount(long windowMs) {
        if (windowMs <= 0L) return 0;
        return (int) Math.min(Integer.MAX_VALUE, 1L + (windowMs - 1L) / 1_000L);
    }

    /** Number of adaptive status checks before the same exclusive time-window boundary. */
    static int scheduledRequestCount(long windowMs) {
        if (windowMs <= 0L) return 0;
        int count = 1; // The first status request is issued immediately.
        long elapsedMs = 0L;
        for (int pollIndex = 0; pollIndex < 450; pollIndex++) {
            long nextDelayMs = delayAfterPollMillis(pollIndex);
            if (elapsedMs + nextDelayMs >= windowMs) break;
            elapsedMs += nextDelayMs;
            count++;
        }
        return count;
    }
}
