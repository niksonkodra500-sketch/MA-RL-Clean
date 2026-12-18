package com.agentcodebase.app;

/** Pure polling-state decisions shared by the Android client and its regression harness. */
final class AgentJobPollState {
    enum Outcome {
        MONITORING,
        SUCCEEDED,
        FAILED,
        FINISHED_WITHOUT_EXIT_CODE
    }

    private AgentJobPollState() { }

    static Outcome outcome(String status, boolean hasExitCode, int exitCode) {
        if ("failed".equalsIgnoreCase(status) || "error".equalsIgnoreCase(status)) {
            return Outcome.FAILED;
        }
        if (!"done".equalsIgnoreCase(status)) return Outcome.MONITORING;
        if (!hasExitCode) return Outcome.FINISHED_WITHOUT_EXIT_CODE;
        return exitCode == 0 ? Outcome.SUCCEEDED : Outcome.FAILED;
    }

    static String terminalMessage(String status, boolean hasExitCode, int exitCode) {
        switch (outcome(status, hasExitCode, exitCode)) {
            case SUCCEEDED:
                return "Agent run completed successfully (exit code 0).";
            case FAILED:
                if ("done".equalsIgnoreCase(status) && hasExitCode) {
                    return "Agent run failed. The server reports exit code " + exitCode + ".";
                }
                return hasExitCode
                        ? "Agent run failed. The server reports terminal status '" + status
                                + "' with exit code " + exitCode + "."
                        : "Agent run failed. The server reports terminal status '" + status + "'.";
            case FINISHED_WITHOUT_EXIT_CODE:
                return "Agent job finished, but the server did not provide an exit code.";
            default:
                throw new IllegalArgumentException("Job status is not terminal: " + status);
        }
    }

    static String monitoringMessage(String status, int checksCompleted, long nextDelayMillis) {
        String label;
        if ("queued".equalsIgnoreCase(status)) label = "queued";
        else if ("running".equalsIgnoreCase(status)) label = "active";
        else label = "status '" + status + "'";
        long nextCheckSeconds = Math.max(1L, (nextDelayMillis + 999L) / 1_000L);
        String checkWord = checksCompleted == 1 ? "check" : "checks";
        return "Monitoring " + label + " job; " + checksCompleted + " " + checkWord
                + " complete. Next status check in " + nextCheckSeconds + " seconds.";
    }

    static String interruptedMessage(boolean jobAccepted) {
        return jobAccepted
                ? "Status check interrupted. The server job may still be running."
                : "Run start could not be confirmed. Check the server before retrying.";
    }

    static String windowEndedMessage(String latestStatus) {
        return "Monitoring window ended. Latest server status: " + latestStatus
                + "; the job may still be active.";
    }

    /** Retains the client's cancellation, Activity, run-identity, and connection-session guards. */
    static boolean shouldContinue(boolean cancelled, boolean activityDestroyed,
                                  boolean activeRunMatches, long runSessionId,
                                  long currentSessionId) {
        return !cancelled && !activityDestroyed && activeRunMatches
                && runSessionId == currentSessionId;
    }
}
