package com.agentcodebase.app;

import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.net.InetSocketAddress;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.LongAdder;

/** Deterministic loopback HTTP regression/performance harness; it contacts no external host. */
public final class OwnedTransferCoordinatorHarness {
    private static final int MIB = 1024 * 1024;
    private static int checks;

    private OwnedTransferCoordinatorHarness() { }

    public static void main(String[] args) throws Exception {
        if (args.length == 4 && "--child-download".equals(args[0])) {
            URL url = new URL(args[1]);
            File destination = new File(args[2]);
            long bytes = Long.parseLong(args[3]);
            try {
                coordinator(null).download(url, destination, fastWifi(), request(bytes, false, true), 0);
                return;
            } catch (IOException expected) {
                if ("Destination already exists; refusing to overwrite it.".equals(expected.getMessage())) {
                    System.exit(2);
                    return;
                }
                throw expected;
            }
        }
        testBaselineVersusPolicyBytesAndRequests();
        testCrossInvocationResumeAfterChunkFailure();
        testBoundedRetryAndExponentialBackoff();
        testNetworkAndMeteredDeferrals();
        testSizeBoundAndDestinationSerialization();
        testCrossProcessDestinationSerialization();
        testStaleEtagAndUnsafeResponseRejection();
        System.out.println("OwnedTransferCoordinator: " + checks
                + " checks passed using deterministic loopback HTTP fixtures only.");
    }

    private static void testBaselineVersusPolicyBytesAndRequests() throws Exception {
        byte[] payload = payload(3 * MIB);
        File baselineDir = Files.createTempDirectory("ma-rl-baseline-").toFile();
        File policyDir = Files.createTempDirectory("ma-rl-policy-").toFile();
        try (Fixture baseline = new Fixture(payload).failFirstResponse(null, 0).start();
             Fixture policy = new Fixture(payload).failFirstResponse(null, 0).start()) {
            File baselineOutput = new File(baselineDir, "baseline.bin");
            BaselineResult baselineResult = baselineRetryFromZero(baseline.url(), baselineOutput, payload.length);
            File policyOutput = new File(policyDir, "policy.bin");
            OwnedTransferCoordinator.TransferResult policyResult = coordinator(null).download(
                    policy.url(), policyOutput, fastWifi(), request(payload.length, false, true), 1);

            check(Arrays.equals(payload, Files.readAllBytes(baselineOutput.toPath())),
                    "baseline retry produces the expected complete payload");
            check(Arrays.equals(payload, Files.readAllBytes(policyOutput.toPath())),
                    "range coordinator produces the expected complete payload");
            check(baseline.bytesServed() == baselineResult.bytesRead,
                    "baseline fixture accounts for every response byte");
            check(policy.bytesServed() == policyResult.bytesReadThisRun,
                    "coordinator accounts for every response byte, including a failed partial range");
            check(policy.bytesServed() < baseline.bytesServed(),
                    "resuming the failed range transfers fewer bytes than restarting the full baseline");
            check(baseline.requests() == 2, "baseline makes one failed full request plus one full retry");
            check(policy.requests() == policyResult.requests && policy.requests() > baseline.requests(),
                    "policy request count includes explicit ranges and retries");
            check(policyResult.peakConcurrentRequests <= policyResult.maxConcurrentTransfers,
                    "measured concurrency remains within the deterministic policy cap");
            check(policy.peakActive() <= policyResult.maxConcurrentTransfers,
                    "fixture-observed concurrency remains within the deterministic policy cap");
            long saved = baseline.bytesServed() - policy.bytesServed();
            System.out.println("Fixture comparison (3 MiB, first response truncated): baseline="
                    + baseline.requests() + " requests / " + baseline.bytesServed()
                    + " bytes; policy=" + policy.requests() + " requests / "
                    + policy.bytesServed() + " bytes; saved=" + saved + " bytes.");
        } finally {
            deleteTree(baselineDir);
            deleteTree(policyDir);
        }
    }

    private static void testCrossInvocationResumeAfterChunkFailure() throws Exception {
        byte[] payload = payload(3 * MIB);
        File dir = Files.createTempDirectory("ma-rl-resume-").toFile();
        File destination = new File(dir, "resumed.bin");
        try (Fixture fixture = new Fixture(payload).failFirstResponse(1L * MIB, 0).start()) {
            expectIOException(() -> coordinator(null).download(fixture.url(), destination,
                    fastWifi(), request(payload.length, false, true), 0),
                    "failed chunk leaves a resumable partial transfer");
            check(!destination.exists(), "incomplete transfer is not exposed as a completed destination");
            File partial = new File(dir, destination.getName() + ".ma-rl.part");
            File metadata = new File(dir, destination.getName() + ".ma-rl.meta");
            check(partial.isFile() && metadata.isFile(), "partial bytes and resume metadata are retained locally");
            try (java.io.RandomAccessFile corrupt = new java.io.RandomAccessFile(partial, "rw")) {
                corrupt.seek(0);
                int first = corrupt.read();
                corrupt.seek(0);
                corrupt.write(first ^ 0xff);
            }

            OwnedTransferCoordinator.TransferResult resumed = coordinator(null).download(
                    fixture.url(), destination, fastWifi(), request(payload.length, false, true), 1);
            check(resumed.chunksReused == 1,
                    "later invocation reuses the intact chunk and rejects the corrupted saved chunk");
            check(Arrays.equals(payload, Files.readAllBytes(destination.toPath())),
                    "resume re-fetches corrupted bytes and produces the exact expected payload");
            check(!partial.exists() && !metadata.exists(), "successful completion removes temporary transfer state");
            check(fixture.requests() == 5,
                    "resume fixture saw initial, failed, peer-success, then the missing and corrupted chunks");
        } finally {
            deleteTree(dir);
        }
    }

    private static void testBoundedRetryAndExponentialBackoff() throws Exception {
        byte[] payload = payload(2 * MIB);
        File dir = Files.createTempDirectory("ma-rl-retry-").toFile();
        AtomicInteger waits = new AtomicInteger();
        AtomicLong waitedSeconds = new AtomicLong();
        OwnedTransferCoordinator.Backoff backoff = seconds -> {
            waits.incrementAndGet();
            waitedSeconds.addAndGet(seconds);
        };
        try (Fixture fixture = new Fixture(payload).failFirstResponse(0L, 0).start()) {
            OwnedTransferCoordinator.TransferResult result = coordinator(backoff).download(
                    fixture.url(), new File(dir, "retried.bin"), fastWifi(),
                    request(payload.length, false, true), 1);
            check(Arrays.equals(payload, Files.readAllBytes(new File(dir, "retried.bin").toPath())),
                    "retry after a truncated first chunk completes correctly");
            check(waits.get() == 1 && waitedSeconds.get() == 1,
                    "first retry uses the policy's one-second exponential backoff");
            check(result.requests == fixture.requests(), "retry request accounting matches fixture");
            check(fixture.requests() == result.totalChunks + 1,
                    "one bounded retry is used for the injected first-chunk failure");
        } finally {
            deleteTree(dir);
        }

        File failedDir = Files.createTempDirectory("ma-rl-retry-cap-").toFile();
        try (Fixture fixture = new Fixture(payload).alwaysRespond(503).start()) {
            AtomicInteger cappedWaits = new AtomicInteger();
            expectIOException(() -> coordinator(seconds -> cappedWaits.incrementAndGet()).download(
                    fixture.url(), new File(failedDir, "never.bin"), fastWifi(),
                    request(payload.length, false, true), 1),
                    "repeated HTTP failure stops after the configured retry cap");
            check(fixture.requests() == 2 && cappedWaits.get() == 1,
                    "retry cap of one means exactly two attempts and one wait");
            check(!new File(failedDir, "never.bin").exists(), "failed transfer never publishes a destination");
        } finally {
            deleteTree(failedDir);
        }
    }

    private static void testNetworkAndMeteredDeferrals() throws Exception {
        byte[] payload = payload(256 * 1024);
        File dir = Files.createTempDirectory("ma-rl-policy-gates-").toFile();
        try (Fixture fixture = new Fixture(payload).start()) {
            NetworkCoachPolicy.NetworkState offline = new NetworkCoachPolicy.NetworkState(
                    NetworkCoachPolicy.Transport.NONE, false, false, false, 0);
            expectIOException(() -> coordinator(null).download(fixture.url(), new File(dir, "offline.bin"),
                    offline, request(payload.length, false, true), 0), "offline transfer is deferred");
            check(fixture.requests() == 0, "offline policy deferral makes no HTTP request");

            NetworkCoachPolicy.NetworkState metered = new NetworkCoachPolicy.NetworkState(
                    NetworkCoachPolicy.Transport.WIFI, true, true, true, 50000);
            expectIOException(() -> coordinator(null).download(fixture.url(), new File(dir, "metered-blocked.bin"),
                    metered, request(payload.length, false, false), 0),
                    "metered transfer is deferred unless explicitly allowed");
            check(fixture.requests() == 0, "disallowed metered transfer makes no HTTP request");

            NetworkCoachPolicy.Decision allowed = NetworkCoachPolicy.decide(metered,
                    request(payload.length, false, true));
            check(allowed.shouldResume() && allowed.maxConcurrentTransfers == 1,
                    "explicitly allowed metered transfer is serialized by policy");
            OwnedTransferCoordinator.TransferResult result = coordinator(null).download(
                    fixture.url(), new File(dir, "metered-allowed.bin"), metered,
                    request(payload.length, false, true), 0);
            check(Arrays.equals(payload, Files.readAllBytes(new File(dir, "metered-allowed.bin").toPath())),
                    "explicitly allowed metered fixture transfer completes");
            check(result.maxConcurrentTransfers == 1 && result.peakConcurrentRequests <= 1,
                    "metered transfer's measured concurrency stays at one");
            check(fixture.peakActive() <= 1,
                    "metered fixture-observed concurrency stays at one");
            check(fixture.requests() == 4, "256 KiB metered payload uses four 64 KiB ranges");

            NetworkCoachPolicy.NetworkState unknown = new NetworkCoachPolicy.NetworkState(
                    NetworkCoachPolicy.Transport.OTHER, true, true, false, 50000);
            expectIOException(() -> coordinator(null).download(fixture.url(), new File(dir, "unknown.bin"),
                    unknown, request(payload.length, false, true), 0),
                    "unknown transport is deferred rather than treated as safe");
            check(fixture.requests() == 4, "unknown transport deferral makes no HTTP request");
        } finally {
            deleteTree(dir);
        }
    }

    private static void testSizeBoundAndDestinationSerialization() throws Exception {
        byte[] payload = payload(2 * MIB);
        File sizeDir = Files.createTempDirectory("ma-rl-size-bound-").toFile();
        try (Fixture fixture = new Fixture(payload).start()) {
            expectIOException(() -> coordinator(null).download(fixture.url(),
                    new File(sizeDir, "oversized.bin"), fastWifi(),
                    request(OwnedTransferCoordinator.MAX_TRANSFER_BYTES + 1, false, true), 0),
                    "transfer above the documented prototype size cap is rejected");
            check(fixture.requests() == 0 && sizeDir.list().length == 0,
                    "oversized transfer creates no network request or partial file");
        } finally {
            deleteTree(sizeDir);
        }

        File sharedDir = Files.createTempDirectory("ma-rl-same-destination-").toFile();
        File destination = new File(sharedDir, "shared.bin");
        try (Fixture fixture = new Fixture(payload).start()) {
            ExecutorService callers = Executors.newFixedThreadPool(2);
            CountDownLatch start = new CountDownLatch(1);
            AtomicInteger completed = new AtomicInteger();
            AtomicInteger refused = new AtomicInteger();
            try {
                java.util.concurrent.Future<?> first = callers.submit(() -> {
                    start.await();
                    try {
                        coordinator(null).download(fixture.url(), destination, fastWifi(),
                                request(payload.length, false, true), 0);
                        completed.incrementAndGet();
                    } catch (IOException expected) {
                        refused.incrementAndGet();
                    }
                    return null;
                });
                java.util.concurrent.Future<?> second = callers.submit(() -> {
                    start.await();
                    try {
                        coordinator(null).download(fixture.url(), destination, fastWifi(),
                                request(payload.length, false, true), 0);
                        completed.incrementAndGet();
                    } catch (IOException expected) {
                        refused.incrementAndGet();
                    }
                    return null;
                });
                start.countDown();
                first.get();
                second.get();
            } finally {
                callers.shutdownNow();
            }
            check(completed.get() == 1 && refused.get() == 1,
                    "same-destination callers serialize; only one publishes and the other refuses overwrite");
            check(Arrays.equals(payload, Files.readAllBytes(destination.toPath())),
                    "serialized same-destination transfer publishes the intact payload");
            check(fixture.requests() == 2,
                    "serialized same-destination calls make only the winning transfer's two range requests");
        } finally {
            deleteTree(sharedDir);
        }
    }

    private static void testCrossProcessDestinationSerialization() throws Exception {
        byte[] payload = payload(2 * MIB);
        File dir = Files.createTempDirectory("ma-rl-cross-process-lock-").toFile();
        File destination = new File(dir, "shared.bin");
        try (Fixture fixture = new Fixture(payload).start()) {
            String java = new File(System.getProperty("java.home"), "bin/java").getAbsolutePath();
            Process child = new ProcessBuilder(java, "-cp", System.getProperty("java.class.path"),
                    OwnedTransferCoordinatorHarness.class.getName(), "--child-download",
                    fixture.url().toExternalForm(), destination.getAbsolutePath(),
                    Long.toString(payload.length))
                    .redirectErrorStream(true)
                    .redirectOutput(ProcessBuilder.Redirect.DISCARD)
                    .start();
            boolean parentCompleted = false;
            boolean parentRefused = false;
            try {
                coordinator(null).download(fixture.url(), destination, fastWifi(),
                        request(payload.length, false, true), 0);
                parentCompleted = true;
            } catch (IOException expected) {
                if ("Destination already exists; refusing to overwrite it.".equals(expected.getMessage()))
                    parentRefused = true;
                else throw expected;
            }
            int childExit = child.waitFor();
            check((parentCompleted && childExit == 2) || (parentRefused && childExit == 0),
                    "cross-process file lock permits exactly one same-destination publisher");
            check(Arrays.equals(payload, Files.readAllBytes(destination.toPath())),
                    "cross-process serialization leaves the complete expected payload");
            check(fixture.requests() == 2,
                    "the cross-process loser waits, sees the completed destination, and makes no requests");
        } finally {
            deleteTree(dir);
        }
    }

    private static void testStaleEtagAndUnsafeResponseRejection() throws Exception {
        byte[] payload = payload(2 * MIB);
        File staleDir = Files.createTempDirectory("ma-rl-stale-etag-").toFile();
        File staleDestination = new File(staleDir, "changed.bin");
        try (Fixture fixture = new Fixture(payload).failFirstResponse(1L * MIB, 0).start()) {
            expectIOException(() -> coordinator(null).download(fixture.url(), staleDestination,
                    fastWifi(), request(payload.length, false, true), 0),
                    "first interrupted generation retains a partial file for the stale-resource test");
            fixture.etag("\"fixture-v2\"");
            OwnedTransferCoordinator.TransferResult result = coordinator(null).download(
                    fixture.url(), staleDestination, fastWifi(), request(payload.length, false, true), 0);
            check(Arrays.equals(payload, Files.readAllBytes(staleDestination.toPath())),
                    "changed ETag clears stale chunks and safely restarts from the new resource version");
            check(fixture.requests() == 5 && result.totalChunks == 2,
                    "stale ETag causes one restart, then only the new version's two ranges complete");
        } finally {
            deleteTree(staleDir);
        }

        File unsafeDir = Files.createTempDirectory("ma-rl-unsafe-response-").toFile();
        try (Fixture redirect = new Fixture(payload).alwaysRespond(302).start()) {
            expectIOException(() -> coordinator(null).download(redirect.url(),
                    new File(unsafeDir, "redirect.bin"), fastWifi(), request(payload.length, false, true), 0),
                    "HTTP redirects are rejected rather than followed");
            check(redirect.requests() == 1 && !new File(unsafeDir, "redirect.bin").exists(),
                    "redirect fixture does not publish a destination or follow another request");
        }
        try (Fixture weakEtag = new Fixture(payload).etag("W/\"weak\"").start()) {
            File destination = new File(unsafeDir, "weak-etag.bin");
            expectIOException(() -> coordinator(null).download(weakEtag.url(), destination,
                    fastWifi(), request(payload.length, false, true), 0),
                    "weak ETag is rejected because it cannot anchor safe resume");
            check(weakEtag.requests() == 1 && !destination.exists(),
                    "weak validator failure leaves no completed destination");
        }

        AtomicInteger opened = new AtomicInteger();
        OwnedTransferCoordinator guarded = new OwnedTransferCoordinator(url -> {
            opened.incrementAndGet();
            return (java.net.HttpURLConnection) url.openConnection();
        }, seconds -> { });
        expectIOException(() -> guarded.download(new URL("http://example.com/bulk"),
                new File(unsafeDir, "public-http.bin"), fastWifi(),
                request(payload.length, false, true), 0),
                "non-loopback HTTP is rejected before a connection is opened");
        check(opened.get() == 0, "public HTTP rejection makes no connection attempt");

        AtomicInteger ipv6Opened = new AtomicInteger();
        OwnedTransferCoordinator ipv6Loopback = new OwnedTransferCoordinator(url -> {
            ipv6Opened.incrementAndGet();
            throw new IOException("intentional fixture stop after URL validation");
        }, seconds -> { });
        expectIOException(() -> ipv6Loopback.download(new URL("http://[::1]/fixture"),
                new File(unsafeDir, "ipv6.bin"), fastWifi(),
                request(payload.length, false, true), 0),
                "bracketed IPv6 loopback passes the fixture URL gate");
        check(ipv6Opened.get() == 1, "IPv6 loopback reaches only the injected local connection factory");
        deleteTree(unsafeDir);
    }

    private static BaselineResult baselineRetryFromZero(URL url, File destination, int expectedBytes)
            throws IOException {
        long bytesRead = 0;
        int requests = 0;
        boolean done = false;
        for (int attempt = 0; attempt < 2 && !done; attempt++) {
            java.net.HttpURLConnection connection = (java.net.HttpURLConnection) url.openConnection();
            connection.setConnectTimeout(3000);
            connection.setReadTimeout(3000);
            requests++;
            ByteArrayOutputStream response = new ByteArrayOutputStream();
            try (InputStream input = connection.getInputStream()) {
                byte[] buffer = new byte[8192];
                int read;
                while ((read = input.read(buffer)) != -1) {
                    response.write(buffer, 0, read);
                    bytesRead += read;
                }
                done = response.size() == expectedBytes;
                if (done) Files.write(destination.toPath(), response.toByteArray());
            } catch (IOException partialResponse) {
                // Bytes are counted as they are read, even when the body ends early.
            } finally {
                connection.disconnect();
            }
        }
        if (!done) throw new IOException("Baseline did not complete after a full restart retry.");
        return new BaselineResult(requests, bytesRead);
    }

    private static OwnedTransferCoordinator coordinator(OwnedTransferCoordinator.Backoff backoff) {
        return new OwnedTransferCoordinator(url ->
                (java.net.HttpURLConnection) url.openConnection(), backoff);
    }

    private static NetworkCoachPolicy.NetworkState fastWifi() {
        return new NetworkCoachPolicy.NetworkState(NetworkCoachPolicy.Transport.WIFI,
                true, true, false, 50000);
    }

    private static NetworkCoachPolicy.TransferRequest request(long bytes, boolean wifiOnly,
                                                               boolean allowMetered) {
        return new NetworkCoachPolicy.TransferRequest(bytes, wifiOnly, allowMetered, 0, 0);
    }

    private static byte[] payload(int length) {
        byte[] bytes = new byte[length];
        for (int i = 0; i < bytes.length; i++) bytes[i] = (byte) ((i * 31 + i / 97) & 0xff);
        return bytes;
    }

    private static void expectIOException(ThrowingCall call, String message) throws Exception {
        boolean thrown = false;
        try { call.run(); } catch (IOException expected) { thrown = true; }
        check(thrown, message);
    }

    private static void check(boolean condition, String message) {
        checks++;
        if (!condition) throw new AssertionError(message);
    }

    private static void deleteTree(File file) {
        if (file == null || !file.exists()) return;
        File[] children = file.listFiles();
        if (children != null) for (File child : children) deleteTree(child);
        file.delete();
    }

    private interface ThrowingCall { void run() throws Exception; }

    private static final class BaselineResult {
        final int requests;
        final long bytesRead;
        BaselineResult(int requests, long bytesRead) { this.requests = requests; this.bytesRead = bytesRead; }
    }

    /** A loopback-only fixture with byte-range support, ETags, truncation and status-failure controls. */
    private static final class Fixture implements AutoCloseable {
        private final byte[] payload;
        private final HttpServer server;
        private final ExecutorService executor;
        private final LongAdder servedBytes = new LongAdder();
        private final AtomicInteger requestCount = new AtomicInteger();
        private final AtomicInteger active = new AtomicInteger();
        private final AtomicInteger peakActive = new AtomicInteger();
        private final AtomicBoolean failPending = new AtomicBoolean();
        private volatile Long failRangeStart;
        private volatile int failAfter;
        private volatile Integer forcedStatus;
        private volatile String etag = "\"fixture-v1\"";
        private volatile URL url;

        Fixture(byte[] payload) throws IOException {
            this.payload = payload;
            server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            executor = Executors.newCachedThreadPool();
            server.setExecutor(executor);
            server.createContext("/fixture", this::handle);
        }

        Fixture failFirstResponse(Long rangeStart, int bytesBeforeFailure) {
            failRangeStart = rangeStart;
            failAfter = bytesBeforeFailure;
            failPending.set(true);
            return this;
        }

        Fixture alwaysRespond(int status) { forcedStatus = status; return this; }
        Fixture etag(String value) { etag = value; return this; }

        Fixture start() {
            server.start();
            try { url = new URL("http://127.0.0.1:" + server.getAddress().getPort() + "/fixture"); }
            catch (Exception error) { throw new IllegalStateException(error); }
            return this;
        }

        URL url() { return url; }
        long bytesServed() { return servedBytes.sum(); }
        int requests() { return requestCount.get(); }
        int peakActive() { return peakActive.get(); }

        private void handle(HttpExchange exchange) throws IOException {
            int activeNow = active.incrementAndGet();
            peakActive.accumulateAndGet(activeNow, Math::max);
            requestCount.incrementAndGet();
            try {
                if (forcedStatus != null) {
                    exchange.sendResponseHeaders(forcedStatus, -1);
                    return;
                }
                String range = exchange.getRequestHeaders().getFirst("Range");
                long start = 0;
                long end = payload.length - 1L;
                int status = 200;
                if (range != null && range.startsWith("bytes=")) {
                    String[] bounds = range.substring(6).split("-", 2);
                    start = Long.parseLong(bounds[0]);
                    end = Math.min(payload.length - 1L, Long.parseLong(bounds[1]));
                    String ifRange = exchange.getRequestHeaders().getFirst("If-Range");
                    if (ifRange == null || etag.equals(ifRange)) status = 206;
                    else { start = 0; end = payload.length - 1L; status = 200; }
                }
                int length = (int) (end - start + 1);
                Headers headers = exchange.getResponseHeaders();
                headers.set("ETag", etag);
                headers.set("Accept-Ranges", "bytes");
                if (status == 206) headers.set("Content-Range", "bytes " + start + "-" + end + "/" + payload.length);
                exchange.sendResponseHeaders(status, length);
                try {
                    Thread.sleep(25L);
                } catch (InterruptedException ignored) {
                    Thread.currentThread().interrupt();
                }
                int writeLength = length;
                boolean matchingFail = failPending.get()
                        && (failRangeStart == null || failRangeStart.longValue() == start);
                if (matchingFail && failPending.compareAndSet(true, false))
                    writeLength = Math.max(1, Math.min(length - 1, length / 2));
                try (java.io.OutputStream output = exchange.getResponseBody()) {
                    output.write(payload, (int) start, writeLength);
                    servedBytes.add(writeLength);
                }
            } finally {
                active.decrementAndGet();
                exchange.close();
            }
        }

        @Override public void close() {
            server.stop(0);
            executor.shutdownNow();
        }
    }
}
