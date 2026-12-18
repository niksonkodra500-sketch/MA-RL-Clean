package com.agentcodebase.app;

public final class AgentPendingRunPolicyHarness {
    private static int checks;

    public static void main(String[] args) {
        check(AgentPendingRunPolicy.isValidJobId("a1b2c3d4e5f6"), "12-char lowercase hex job id accepted");
        check(AgentPendingRunPolicy.isValidJobId("000000000000"), "zero job id accepted by syntax guard");
        check(!AgentPendingRunPolicy.isValidJobId(null), "missing job id rejected");
        check(!AgentPendingRunPolicy.isValidJobId("a1b2c3d4e5f"), "short job id rejected");
        check(!AgentPendingRunPolicy.isValidJobId("a1b2c3d4e5f67"), "long job id rejected");
        check(!AgentPendingRunPolicy.isValidJobId("A1B2C3D4E5F6"), "uppercase job id rejected");
        check(!AgentPendingRunPolicy.isValidJobId("a1b2c3d4e5g6"), "non-hex job id rejected");

        check(AgentPendingRunPolicy.belongsToSameServer("https://100.64.1.2:8443", "https://100.64.1.2:8443"),
                "resume is allowed for the exact saved server URL");
        check(!AgentPendingRunPolicy.belongsToSameServer("https://100.64.1.2:8443", "https://100.64.1.3:8443"),
                "resume is blocked for a different server URL");
        check(!AgentPendingRunPolicy.belongsToSameServer("https://example.test", "https://example.test/"),
                "resume binding does not normalize a changed URL");
        check(!AgentPendingRunPolicy.belongsToSameServer("", "https://example.test"),
                "empty saved server URL rejected");

        check(AgentPendingRunPolicy.confirmsJobMissing(404), "HTTP 404 confirms a job is missing");
        check(AgentPendingRunPolicy.confirmsJobMissing(410), "HTTP 410 confirms a job is gone");
        check(!AgentPendingRunPolicy.confirmsJobMissing(401), "authentication failure retains pending job");
        check(!AgentPendingRunPolicy.confirmsJobMissing(500), "server failure retains pending job");

        System.out.println("AgentPendingRunPolicy: " + checks + " checks passed.");
    }

    private static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
        checks++;
    }
}
