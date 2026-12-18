package com.agentcodebase.app;

import java.io.IOException;
import java.net.ConnectException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import javax.net.ssl.SSLHandshakeException;

public final class AgentPollFailurePolicyHarness {
    private static int checks;

    public static void main(String[] args) {
        check(AgentPollFailurePolicy.isTransientNetworkFailure(new SocketTimeoutException("timeout")),
                "socket timeout is retryable");
        check(AgentPollFailurePolicy.isTransientNetworkFailure(new ConnectException("refused")),
                "connection failure is retryable");
        check(AgentPollFailurePolicy.isTransientNetworkFailure(new UnknownHostException("offline")),
                "temporary DNS failure is retryable");
        check(!AgentPollFailurePolicy.isTransientNetworkFailure(new SSLHandshakeException("pin mismatch")),
                "TLS handshake and pin failures are not retried");
        check(!AgentPollFailurePolicy.isTransientNetworkFailure(new IOException("invalid JSON")),
                "non-network parse errors are not retried");
        check(!AgentPollFailurePolicy.isTransientHttpStatus(401), "unauthorized responses are not retried");
        check(!AgentPollFailurePolicy.isTransientHttpStatus(404), "missing jobs are not retried");
        check(AgentPollFailurePolicy.isTransientHttpStatus(408), "HTTP timeout is retryable");
        check(AgentPollFailurePolicy.isTransientHttpStatus(429), "rate limiting is retryable");
        check(AgentPollFailurePolicy.isTransientHttpStatus(503), "server errors are retryable");
        check(!AgentPollFailurePolicy.isTransientHttpStatus(400), "bad requests are not retried");
        System.out.println("AgentPollFailurePolicy: " + checks + " checks passed.");
    }

    private static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
        checks++;
    }
}
