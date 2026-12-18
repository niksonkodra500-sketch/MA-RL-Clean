package com.agentcodebase.app;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.RandomAccessFile;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.channels.FileLock;
import java.security.MessageDigest;
import java.util.BitSet;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Properties;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Opt-in byte-range transfer prototype for MA-RL-owned downloads.
 *
 * Nothing runs in the background: a caller must invoke download() explicitly and
 * supply its own Android network snapshot and ConnectionFactory. Production
 * callers must preserve the existing pinned HTTPS configuration in that factory.
 * This class does not inspect Android state, scan networks, change radios, or
 * collect Wi-Fi identifiers or location. Partial metadata stores only a SHA-256
 * URL identity, ETag, byte counts, chunk size, completed indexes, and chunk digests.
 */
public final class OwnedTransferCoordinator {
    private static final Pattern CONTENT_RANGE = Pattern.compile("bytes ([0-9]+)-([0-9]+)/([0-9]+)");
    private static final int CONNECT_TIMEOUT_MS = 10000;
    private static final int READ_TIMEOUT_MS = 15000;
    public static final long MAX_TRANSFER_BYTES = 512L * 1024L * 1024L;
    private static final int MAX_TRANSFER_CHUNKS = 8192;
    private static final Object[] DESTINATION_LOCKS = createDestinationLocks();

    private static Object[] createDestinationLocks() {
        Object[] locks = new Object[64];
        for (int i = 0; i < locks.length; i++) locks[i] = new Object();
        return locks;
    }

    private static Object destinationLock(String canonicalPath) {
        return DESTINATION_LOCKS[Math.floorMod(canonicalPath.hashCode(), DESTINATION_LOCKS.length)];
    }

    public interface ConnectionFactory {
        HttpURLConnection open(URL url) throws IOException;
    }

    public interface Backoff {
        void waitBeforeRetry(long seconds) throws InterruptedException;
    }

    public static final class TransferResult {
        public final long totalBytes;
        public final long bytesReadThisRun;
        public final int chunksCompleted;
        public final int chunksReused;
        public final int totalChunks;
        public final int requests;
        public final int peakConcurrentRequests;
        public final int maxConcurrentTransfers;
        public final long chunkSizeBytes;

        private TransferResult(long totalBytes, long bytesReadThisRun, int chunksCompleted,
                               int chunksReused, int totalChunks, int requests,
                               int peakConcurrentRequests, int maxConcurrentTransfers,
                               long chunkSizeBytes) {
            this.totalBytes = totalBytes;
            this.bytesReadThisRun = bytesReadThisRun;
            this.chunksCompleted = chunksCompleted;
            this.chunksReused = chunksReused;
            this.totalChunks = totalChunks;
            this.requests = requests;
            this.peakConcurrentRequests = peakConcurrentRequests;
            this.maxConcurrentTransfers = maxConcurrentTransfers;
            this.chunkSizeBytes = chunkSizeBytes;
        }
    }

    private static final class State {
        final String urlIdentity;
        final long totalBytes;
        final long chunkSizeBytes;
        final BitSet completed;
        final Map<Integer, String> chunkHashes;
        String etag;

        State(String urlIdentity, long totalBytes, long chunkSizeBytes, String etag,
              BitSet completed, Map<Integer, String> chunkHashes) {
            this.urlIdentity = urlIdentity;
            this.totalBytes = totalBytes;
            this.chunkSizeBytes = chunkSizeBytes;
            this.etag = etag;
            this.completed = completed;
            this.chunkHashes = chunkHashes;
        }
    }

    private static final class Counters {
        final AtomicLong bytes = new AtomicLong();
        final AtomicInteger requests = new AtomicInteger();
        final AtomicInteger active = new AtomicInteger();
        final AtomicInteger peak = new AtomicInteger();
    }

    private static final class RangeResponse {
        final byte[] body;
        final String etag;
        RangeResponse(byte[] body, String etag) { this.body = body; this.etag = etag; }
    }

    private static final class StaleResourceException extends IOException {
        StaleResourceException(String message) { super(message); }
    }

    private final ConnectionFactory connectionFactory;
    private final Backoff backoff;

    public OwnedTransferCoordinator(ConnectionFactory connectionFactory, Backoff backoff) {
        if (connectionFactory == null) throw new IllegalArgumentException("connectionFactory is required");
        this.connectionFactory = connectionFactory;
        this.backoff = backoff == null ? seconds -> Thread.sleep(seconds * 1000L) : backoff;
    }

    /**
     * Download an expected-size resource after an explicit caller action.
     * Supports byte-range servers with a strong ETag. Failed chunks remain in a
     * private adjacent .ma-rl.part file and can be resumed by a later invocation.
     * The caller's TransferRequest preferences are honored by NetworkCoachPolicy.
     */
    public TransferResult download(URL url, File destination,
                                  NetworkCoachPolicy.NetworkState network,
                                  NetworkCoachPolicy.TransferRequest request,
                                  int maxRetries) throws IOException, InterruptedException {
        if (url == null || destination == null) throw new IllegalArgumentException("url and destination are required");
        if (request == null) throw new IllegalArgumentException("request is required");
        if (maxRetries < 0 || maxRetries > 8) throw new IllegalArgumentException("maxRetries must be between 0 and 8");
        if (request.totalBytes > MAX_TRANSFER_BYTES)
            throw new IOException("Transfer exceeds the prototype limit of " + MAX_TRANSFER_BYTES + " bytes.");
        validateUrl(url);
        NetworkCoachPolicy.Decision decision = NetworkCoachPolicy.decide(network, request);
        if (!decision.shouldResume()) {
            throw new IOException("Transfer deferred by network policy: " + decision.reason
                    + (decision.retryWaitSeconds > 0 ? " Retry in " + decision.retryWaitSeconds + " seconds." : ""));
        }
        File canonicalDestination = new File(destination.getCanonicalPath());
        File lockParent = canonicalDestination.getParentFile();
        if (lockParent == null || (!lockParent.isDirectory() && !lockParent.mkdirs()))
            throw new IOException("Could not create the destination directory.");
        synchronized (destinationLock(canonicalDestination.getPath())) {
            File lockFile = new File(lockParent, canonicalDestination.getName() + ".ma-rl.lock");
            try (FileOutputStream lockStream = new FileOutputStream(lockFile, true);
                 FileLock ignored = lockStream.getChannel().lock()) {
                return downloadLocked(url, destination, request, decision, maxRetries);
            }
        }
    }

    private TransferResult downloadLocked(URL url, File destination,
                                          NetworkCoachPolicy.TransferRequest request,
                                          NetworkCoachPolicy.Decision decision,
                                          int maxRetries) throws IOException, InterruptedException {
        if (destination.exists()) throw new IOException("Destination already exists; refusing to overwrite it.");
        File parent = destination.getAbsoluteFile().getParentFile();
        if (parent == null || (!parent.isDirectory() && !parent.mkdirs()))
            throw new IOException("Could not create the destination directory.");

        File partial = new File(parent, destination.getName() + ".ma-rl.part");
        File metadata = new File(parent, destination.getName() + ".ma-rl.meta");
        String identity = sha256(url.toExternalForm());
        Counters counters = new Counters();

        for (int generation = 0; generation < 2; generation++) {
            State state = loadState(metadata, partial, identity, request.totalBytes,
                    decision.chunkSizeBytes);
            if (state != null) verifyCompletedChunks(partial, state);
            int reused = state == null ? 0 : state.completed.cardinality();
            if (state == null) {
                deleteQuietly(partial);
                deleteQuietly(metadata);
                state = new State(identity, request.totalBytes, decision.chunkSizeBytes,
                        "", new BitSet(), new HashMap<>());
            }
            try {
                return runTransfer(url, destination, partial, metadata, state, decision,
                        counters, reused, maxRetries);
            } catch (StaleResourceException stale) {
                deleteQuietly(partial);
                deleteQuietly(metadata);
                if (generation == 1) throw new IOException("Remote content changed repeatedly; partial data was cleared.", stale);
            }
        }
        throw new IOException("Transfer could not start.");
    }

    private TransferResult runTransfer(URL url, File destination, File partial, File metadata,
                                       State state, NetworkCoachPolicy.Decision decision,
                                       Counters counters, int reused, int maxRetries)
            throws IOException, InterruptedException {
        final int totalChunks = chunkCount(state.totalBytes, state.chunkSizeBytes);
        if (state.etag.isEmpty()) {
            runChunkWithRetries(url, partial, metadata, state, 0, counters, maxRetries);
        }

        if (state.completed.cardinality() < totalChunks) {
            ExecutorService executor = Executors.newFixedThreadPool(
                    Math.max(1, Math.min(decision.maxConcurrentTransfers, totalChunks)));
            try {
                java.util.ArrayList<Callable<Void>> tasks = new java.util.ArrayList<>();
                for (int index = state.completed.nextClearBit(0); index < totalChunks;
                     index = state.completed.nextClearBit(index + 1)) {
                    final int chunkIndex = index;
                    tasks.add(() -> {
                        runChunkWithRetries(url, partial, metadata, state, chunkIndex,
                                counters, maxRetries);
                        return null;
                    });
                }
                java.util.List<Future<Void>> futures = executor.invokeAll(tasks);
                IOException failure = null;
                for (Future<Void> future : futures) {
                    try {
                        future.get();
                    } catch (ExecutionException error) {
                        Throwable cause = error.getCause();
                        if (cause instanceof StaleResourceException) {
                            if (failure == null) failure = (StaleResourceException) cause;
                        } else if (failure == null) {
                            failure = cause instanceof IOException ? (IOException) cause
                                    : new IOException("Transfer chunk failed.", cause);
                        }
                    }
                }
                if (failure != null) throw failure;
            } finally {
                executor.shutdownNow();
            }
        }

        if (state.completed.cardinality() != totalChunks)
            throw new IOException("Transfer is incomplete; completed chunks remain saved for a later retry.");
        if (partial.length() != state.totalBytes)
            throw new IOException("Saved partial file has an unexpected size; it was not finalized.");
        if (destination.exists()) throw new IOException("Destination appeared during transfer; refusing to overwrite it.");
        if (!partial.renameTo(destination)) throw new IOException("Could not finalize the completed transfer file.");
        deleteQuietly(metadata);
        return new TransferResult(state.totalBytes, counters.bytes.get(), totalChunks,
                reused, totalChunks, counters.requests.get(), counters.peak.get(),
                decision.maxConcurrentTransfers, decision.chunkSizeBytes);
    }

    private void runChunkWithRetries(URL url, File partial, File metadata, State state,
                                     int chunkIndex, Counters counters, int maxRetries)
            throws IOException, InterruptedException {
        IOException last = null;
        for (int attempt = 0; attempt <= maxRetries; attempt++) {
            try {
                String expectedEtag;
                synchronized (state) { expectedEtag = state.etag.isEmpty() ? null : state.etag; }
                RangeResponse response = requestRange(url, state, chunkIndex, expectedEtag, counters);
                synchronized (state) {
                    if (state.etag.isEmpty()) {
                        if (!isStrongEtag(response.etag))
                            throw new IOException("Resumable transfer requires a strong ETag from the server.");
                        state.etag = response.etag;
                        createPartial(partial, state.totalBytes);
                    } else if (!state.etag.equals(response.etag)) {
                        throw new StaleResourceException("Remote ETag changed during transfer.");
                    }
                    writeChunk(partial, state, chunkIndex, response.body);
                    state.chunkHashes.put(chunkIndex, sha256(response.body));
                    state.completed.set(chunkIndex);
                    writeState(metadata, state);
                }
                return;
            } catch (StaleResourceException stale) {
                throw stale;
            } catch (IOException error) {
                last = error;
                if (attempt < maxRetries)
                    backoff.waitBeforeRetry(NetworkCoachPolicy.retryDelaySeconds(attempt + 1));
            }
        }
        throw new IOException("Chunk " + chunkIndex + " failed after " + (maxRetries + 1)
                + " attempt(s); completed chunks are retained for resume.", last);
    }

    private RangeResponse requestRange(URL url, State state, int chunkIndex, String expectedEtag,
                                       Counters counters) throws IOException {
        long start = chunkIndex * state.chunkSizeBytes;
        long end = Math.min(state.totalBytes - 1L, start + state.chunkSizeBytes - 1L);
        HttpURLConnection connection = null;
        int active = counters.active.incrementAndGet();
        counters.peak.accumulateAndGet(active, Math::max);
        counters.requests.incrementAndGet();
        try {
            connection = connectionFactory.open(url);
            connection.setRequestMethod("GET");
            connection.setConnectTimeout(CONNECT_TIMEOUT_MS);
            connection.setReadTimeout(READ_TIMEOUT_MS);
            connection.setUseCaches(false);
            connection.setInstanceFollowRedirects(false);
            connection.setRequestProperty("Range", "bytes=" + start + "-" + end);
            if (expectedEtag != null) connection.setRequestProperty("If-Range", expectedEtag);
            int status = connection.getResponseCode();
            String responseEtag = connection.getHeaderField("ETag");
            if (status == HttpURLConnection.HTTP_OK && expectedEtag != null)
                throw new StaleResourceException("Server no longer matches the saved ETag.");
            if (status != HttpURLConnection.HTTP_PARTIAL)
                throw new IOException("Server did not honor the byte-range request (HTTP " + status + ").");
            Matcher match = CONTENT_RANGE.matcher(connection.getHeaderField("Content-Range") == null
                    ? "" : connection.getHeaderField("Content-Range"));
            if (!match.matches() || Long.parseLong(match.group(1)) != start
                    || Long.parseLong(match.group(2)) != end
                    || Long.parseLong(match.group(3)) != state.totalBytes)
                throw new IOException("Server returned an invalid Content-Range.");
            if (expectedEtag != null && !expectedEtag.equals(responseEtag))
                throw new StaleResourceException("Remote ETag changed during transfer.");
            int expectedLength = (int) (end - start + 1L);
            ByteArrayOutputStream bytes = new ByteArrayOutputStream(expectedLength);
            try (InputStream input = connection.getInputStream()) {
                byte[] buffer = new byte[16 * 1024];
                int read;
                while ((read = input.read(buffer)) != -1) {
                    counters.bytes.addAndGet(read);
                    if (bytes.size() + read > expectedLength)
                        throw new IOException("Server sent more bytes than the requested range.");
                    bytes.write(buffer, 0, read);
                }
            }
            if (bytes.size() != expectedLength)
                throw new IOException("Range response ended before all requested bytes arrived.");
            return new RangeResponse(bytes.toByteArray(), responseEtag);
        } finally {
            if (connection != null) connection.disconnect();
            counters.active.decrementAndGet();
        }
    }

    private static void writeChunk(File partial, State state, int chunkIndex, byte[] content) throws IOException {
        long start = chunkIndex * state.chunkSizeBytes;
        long expected = Math.min(state.chunkSizeBytes, state.totalBytes - start);
        if (content.length != expected) throw new IOException("Chunk length did not match its assigned range.");
        try (RandomAccessFile file = new RandomAccessFile(partial, "rw")) {
            file.seek(start);
            file.write(content);
            file.getFD().sync();
        }
    }

    private static void createPartial(File partial, long totalBytes) throws IOException {
        try (RandomAccessFile file = new RandomAccessFile(partial, "rw")) {
            file.setLength(totalBytes);
            file.getFD().sync();
        }
    }

    private static State loadState(File metadata, File partial, String identity,
                                   long totalBytes, long chunkSizeBytes) {
        if (!metadata.isFile() || !partial.isFile() || partial.length() != totalBytes) return null;
        Properties properties = new Properties();
        try (FileInputStream input = new FileInputStream(metadata)) {
            properties.load(input);
            String savedIdentity = properties.getProperty("urlSha256", "");
            long savedTotal = Long.parseLong(properties.getProperty("totalBytes", "-1"));
            long savedChunk = Long.parseLong(properties.getProperty("chunkSizeBytes", "-1"));
            String etag = properties.getProperty("etag", "");
            if (!identity.equals(savedIdentity) || savedTotal != totalBytes
                    || savedChunk != chunkSizeBytes || !isStrongEtag(etag)) return null;
            BitSet completed = BitSet.valueOf(hexToBytes(properties.getProperty("completedHex", "")));
            if (completed.length() > chunkCount(totalBytes, chunkSizeBytes)) return null;
            Map<Integer, String> chunkHashes = new HashMap<>();
            for (int index = completed.nextSetBit(0); index >= 0;
                 index = completed.nextSetBit(index + 1)) {
                String hash = properties.getProperty("chunkSha256." + index, "");
                if (!isSha256(hash)) return null;
                chunkHashes.put(index, hash);
            }
            return new State(identity, totalBytes, chunkSizeBytes, etag, completed, chunkHashes);
        } catch (Exception ignored) {
            return null;
        }
    }

    private static void verifyCompletedChunks(File partial, State state) throws IOException {
        for (int index = state.completed.nextSetBit(0); index >= 0;
             index = state.completed.nextSetBit(index + 1)) {
            long start = index * state.chunkSizeBytes;
            long length = Math.min(state.chunkSizeBytes, state.totalBytes - start);
            if (!state.chunkHashes.get(index).equals(sha256Range(partial, start, length))) {
                state.completed.clear(index);
                state.chunkHashes.remove(index);
            }
        }
    }

    private static String sha256Range(File file, long offset, long length) throws IOException {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            try (RandomAccessFile input = new RandomAccessFile(file, "r")) {
                input.seek(offset);
                byte[] buffer = new byte[16 * 1024];
                long remaining = length;
                while (remaining > 0) {
                    int read = input.read(buffer, 0, (int) Math.min(buffer.length, remaining));
                    if (read < 0) throw new IOException("Saved partial chunk ended before its digest could be checked.");
                    digest.update(buffer, 0, read);
                    remaining -= read;
                }
            }
            return bytesToHex(digest.digest());
        } catch (IOException error) {
            throw error;
        } catch (Exception error) {
            throw new IOException("Could not verify a saved transfer chunk.", error);
        }
    }

    private static void writeState(File metadata, State state) throws IOException {
        Properties properties = new Properties();
        properties.setProperty("urlSha256", state.urlIdentity);
        properties.setProperty("totalBytes", Long.toString(state.totalBytes));
        properties.setProperty("chunkSizeBytes", Long.toString(state.chunkSizeBytes));
        properties.setProperty("etag", state.etag);
        properties.setProperty("completedHex", bytesToHex(state.completed.toByteArray()));
        for (Map.Entry<Integer, String> entry : state.chunkHashes.entrySet())
            properties.setProperty("chunkSha256." + entry.getKey(), entry.getValue());
        File temp = new File(metadata.getParentFile(), metadata.getName() + ".tmp");
        try (FileOutputStream output = new FileOutputStream(temp)) {
            properties.store(output, "MA-RL resumable transfer state");
            output.getFD().sync();
        }
        if (!temp.renameTo(metadata)) {
            deleteQuietly(temp);
            throw new IOException("Could not save transfer metadata.");
        }
    }

    private static int chunkCount(long totalBytes, long chunkSize) {
        if (totalBytes <= 0 || chunkSize <= 0)
            throw new IllegalArgumentException("Transfer size and chunk size must be positive.");
        long count = 1L + (totalBytes - 1L) / chunkSize;
        if (count > MAX_TRANSFER_CHUNKS)
            throw new IllegalArgumentException("Transfer chunk count is outside the supported bounds.");
        return (int) count;
    }

    private static boolean isStrongEtag(String etag) {
        return etag != null && etag.length() >= 2 && etag.charAt(0) == '"'
                && etag.charAt(etag.length() - 1) == '"' && !etag.startsWith("W/");
    }

    private static void validateUrl(URL url) throws IOException {
        String protocol = url.getProtocol();
        if ("https".equalsIgnoreCase(protocol)) return;
        String host = url.getHost().toLowerCase(Locale.ROOT);
        if (host.startsWith("[") && host.endsWith("]"))
            host = host.substring(1, host.length() - 1);
        if ("http".equalsIgnoreCase(protocol)
                && ("localhost".equals(host) || "127.0.0.1".equals(host) || "::1".equals(host))) return;
        throw new IOException("Transfer URLs must use HTTPS; HTTP is allowed only for loopback fixtures.");
    }

    private static String sha256(String value) throws IOException {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(value.getBytes("UTF-8"));
            return bytesToHex(digest);
        } catch (Exception error) {
            throw new IOException("Could not identify the transfer URL.", error);
        }
    }

    private static String sha256(byte[] value) throws IOException {
        try {
            return bytesToHex(MessageDigest.getInstance("SHA-256").digest(value));
        } catch (Exception error) {
            throw new IOException("Could not verify a downloaded transfer chunk.", error);
        }
    }

    private static boolean isSha256(String value) {
        return value != null && value.matches("[0-9a-f]{64}");
    }

    private static String bytesToHex(byte[] bytes) {
        StringBuilder out = new StringBuilder(bytes.length * 2);
        for (byte value : bytes) out.append(String.format(Locale.ROOT, "%02x", value & 0xff));
        return out.toString();
    }

    private static byte[] hexToBytes(String hex) {
        if (hex.length() % 2 != 0) return new byte[0];
        byte[] result = new byte[hex.length() / 2];
        for (int i = 0; i < result.length; i++) {
            int value = Integer.parseInt(hex.substring(i * 2, i * 2 + 2), 16);
            result[i] = (byte) value;
        }
        return result;
    }

    private static void deleteQuietly(File file) {
        if (file != null && file.exists()) file.delete();
    }
}
