package com.agentcodebase.app;

/** Pure guards for safely reconnecting to a previously accepted Agent job. */
final class AgentPendingRunPolicy {
    private AgentPendingRunPolicy() { }

    static boolean isValidJobId(String jobId) {
        if (jobId == null || jobId.length() != 12) return false;
        for (int i = 0; i < jobId.length(); i++) {
            char value = jobId.charAt(i);
            if (!((value >= '0' && value <= '9') || (value >= 'a' && value <= 'f'))) return false;
        }
        return true;
    }

    static boolean belongsToSameServer(String savedServerUrl, String connectedServerUrl) {
        return savedServerUrl != null && !savedServerUrl.isEmpty()
                && connectedServerUrl != null && savedServerUrl.equals(connectedServerUrl);
    }

    static boolean confirmsJobMissing(int httpStatus) {
        return httpStatus == 404 || httpStatus == 410;
    }
}
