package com.agentcodebase.app;

/** Dependency-free regression checks for agent-job polling cadence and state. */
public final class AgentJobPollScheduleHarness {
    private static int checks;

    private AgentJobPollScheduleHarness() { }

    public static void main(String[] args) {
        equal(2_000L, AgentJobPollSchedule.delayAfterPollMillis(-1), "negative index starts at 2 seconds");
        equal(2_000L, AgentJobPollSchedule.delayAfterPollMillis(0), "first poll waits 2 seconds");
        equal(4_000L, AgentJobPollSchedule.delayAfterPollMillis(1), "second poll waits 4 seconds");
        equal(6_000L, AgentJobPollSchedule.delayAfterPollMillis(2), "third poll waits 6 seconds");
        equal(8_000L, AgentJobPollSchedule.delayAfterPollMillis(3), "fourth poll waits 8 seconds");
        equal(10_000L, AgentJobPollSchedule.delayAfterPollMillis(4), "fifth poll reaches 10-second cap");
        equal(10_000L, AgentJobPollSchedule.delayAfterPollMillis(Integer.MAX_VALUE), "large index stays capped");
        testFifteenMinuteRequestCount();
        testQueuedRunningDone();
        testTerminalFailures();
        testUnknownStatusAndInterruptedPolling();
        testReconnectGuards();
        System.out.println("AgentJobPollSchedule: " + checks + " checks passed.");
    }

    private static void testFifteenMinuteRequestCount() {
        equal(900, AgentJobPollSchedule.oneSecondReferenceCount(
                AgentJobPollSchedule.MAX_WINDOW_MS), "one-second reference makes 900 checks in fifteen minutes");
        equal(92, AgentJobPollSchedule.scheduledRequestCount(
                AgentJobPollSchedule.MAX_WINDOW_MS), "adaptive schedule models 92 checks in fifteen minutes");
        equal(808, AgentJobPollSchedule.oneSecondReferenceCount(
                AgentJobPollSchedule.MAX_WINDOW_MS) - AgentJobPollSchedule.scheduledRequestCount(
                AgentJobPollSchedule.MAX_WINDOW_MS), "adaptive schedule models 808 fewer checks");
        equal(0, AgentJobPollSchedule.oneSecondReferenceCount(0L), "empty reference window has no checks");
        equal(0, AgentJobPollSchedule.scheduledRequestCount(0L), "empty adaptive window has no checks");
        long waitedMs = 0;
        int requestCount = 1; // Initial status request happens before the first delay.
        for (int pollIndex = 0; pollIndex < 450; pollIndex++) {
            long nextDelayMs = AgentJobPollSchedule.delayAfterPollMillis(pollIndex);
            if (waitedMs + nextDelayMs >= AgentJobPollSchedule.MAX_WINDOW_MS) {
                waitedMs = AgentJobPollSchedule.MAX_WINDOW_MS;
                break; // The loop checks its deadline before issuing a GET at the boundary.
            }
            waitedMs += nextDelayMs;
            requestCount++;
        }
        equal(AgentJobPollSchedule.MAX_WINDOW_MS, waitedMs, "schedule spans the existing 15-minute wait window");
        equal(92, requestCount, "zero-overhead 15-minute run makes no GET at the deadline");
    }

    private static void testQueuedRunningDone() {
        AgentJobPollState.Outcome[] outcomes = {
                AgentJobPollState.outcome("queued", false, -999),
                AgentJobPollState.outcome("running", false, -999),
                AgentJobPollState.outcome("done", true, 0)
        };
        equal(AgentJobPollState.Outcome.MONITORING, outcomes[0], "queued remains under monitoring");
        equal(AgentJobPollState.Outcome.MONITORING, outcomes[1], "running remains under monitoring");
        equal(AgentJobPollState.Outcome.SUCCEEDED, outcomes[2], "done with exit 0 is success");
        String earlierProgress = AgentJobPollState.monitoringMessage("running", 4, 10_000L);
        String laterProgress = AgentJobPollState.monitoringMessage("running", 5, 10_000L);
        contains(laterProgress,
                "5 checks complete", "unchanged running status shows monitoring progress");
        equal(false, earlierProgress.equals(laterProgress),
                "repeated running status refreshes the visible check count");
    }

    private static void testTerminalFailures() {
        equal(AgentJobPollState.Outcome.FAILED, AgentJobPollState.outcome("done", true, 7),
                "done with nonzero exit is a confirmed failure");
        contains(AgentJobPollState.terminalMessage("done", true, 7), "exit code 7",
                "nonzero exit failure reports the server code");
        equal(AgentJobPollState.Outcome.FAILED, AgentJobPollState.outcome("failed", false, -999),
                "explicit failed status is terminal failure");
        equal(AgentJobPollState.Outcome.FAILED, AgentJobPollState.outcome("error", false, -999),
                "explicit error status is terminal failure");
        equal(AgentJobPollState.Outcome.FINISHED_WITHOUT_EXIT_CODE,
                AgentJobPollState.outcome("done", false, -999),
                "done without an exit code is terminal but not labeled failure");
    }

    private static void testUnknownStatusAndInterruptedPolling() {
        equal(AgentJobPollState.Outcome.MONITORING,
                AgentJobPollState.outcome("unknown", false, -999),
                "unknown status stays non-terminal");
        String unknownMessage = AgentJobPollState.monitoringMessage("unknown", 3, 6_000L);
        contains(unknownMessage, "status 'unknown'", "unknown status remains visible");
        notContains(unknownMessage, "failed", "unknown status is not reported as failure");
        String interruptedMessage = AgentJobPollState.interruptedMessage(true);
        contains(interruptedMessage, "Status check interrupted", "poll exception is a status-check interruption");
        contains(interruptedMessage, "may still be running", "poll exception preserves remote-job uncertainty");
        notContains(interruptedMessage, "failed", "poll exception is not reported as run failure");
    }

    private static void testReconnectGuards() {
        equal(true, AgentJobPollState.shouldContinue(false, false, true, 4L, 4L),
                "current run remains valid before sleep/request");
        equal(false, AgentJobPollState.shouldContinue(true, false, false, 4L, 5L),
                "reconnect cancellation invalidates a run interrupted during sleep");
        equal(false, AgentJobPollState.shouldContinue(false, false, false, 4L, 5L),
                "session change rejects an in-flight response from the old connection");
        equal(false, AgentJobPollState.shouldContinue(false, false, false, 4L, 4L),
                "replacement run identity rejects stale polling work");
    }

    private static void equal(long expected, long actual, String message) {
        checks++;
        if (expected != actual) throw new AssertionError(message + ": expected " + expected + ", got " + actual);
    }

    private static void equal(Object expected, Object actual, String message) {
        checks++;
        if (!expected.equals(actual)) throw new AssertionError(message + ": expected " + expected + ", got " + actual);
    }

    private static void contains(String actual, String expectedPart, String message) {
        checks++;
        if (!actual.contains(expectedPart))
            throw new AssertionError(message + ": expected '" + actual + "' to contain '" + expectedPart + "'");
    }

    private static void notContains(String actual, String unexpectedPart, String message) {
        checks++;
        if (actual.contains(unexpectedPart))
            throw new AssertionError(message + ": did not expect '" + actual + "' to contain '" + unexpectedPart + "'");
    }
}
