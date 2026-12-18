package com.agentcodebase.app;

import java.net.ConnectException;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import javax.net.ssl.SSLException;

/** Narrow retry classification for status polling; security and authorization failures are terminal. */
final class AgentPollFailurePolicy {
    private AgentPollFailurePolicy() { }

    static boolean isTransientNetworkFailure(Throwable error) {
        for (Throwable current = error; current != null; current = current.getCause()) {
            if (current instanceof SSLException) return false;
            if (current instanceof SocketTimeoutException || current instanceof ConnectException
                    || current instanceof UnknownHostException || current instanceof SocketException) return true;
            if (current.getCause() == current) break;
        }
        return false;
    }

    static boolean isTransientHttpStatus(int statusCode) {
        return statusCode == 408 || statusCode == 429 || statusCode >= 500;
    }
}
