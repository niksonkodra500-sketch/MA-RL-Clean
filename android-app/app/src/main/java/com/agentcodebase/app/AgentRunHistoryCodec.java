package com.agentcodebase.app;

import java.util.ArrayList;
import java.util.List;

/** Bounded, versioned serialization for recent Agent run results stored on this phone. */
public final class AgentRunHistoryCodec {
    public static final int MAX_RUNS = 10;
    public static final int MAX_OUTPUT_CHARACTERS = 5000;
    public static final int MAX_TOTAL_CHARACTERS = 64000;
    private static final int MAX_AGENT_ID_CHARACTERS = 80;
    private static final int MAX_STATUS_CHARACTERS = 200;
    private static final String MAGIC = "MA-RL-RUNS-1\n";

    public static final class Entry {
        public final String agentId;
        public final String status;
        public final long timestampMs;
        public final int exitCode;
        public final String output;

        public Entry(String agentId, String status, long timestampMs, int exitCode, String output) {
            this.agentId = agentId == null ? "" : agentId;
            this.status = status == null ? "" : status;
            this.timestampMs = timestampMs;
            this.exitCode = exitCode;
            this.output = output == null ? "" : output;
        }
    }

    private AgentRunHistoryCodec() { }

    /** Entries are ordered newest first. Oldest entries are dropped when the history is capped. */
    public static String encode(List<Entry> entries) {
        if (entries == null || entries.isEmpty()) return "";
        int count = Math.min(entries.size(), MAX_RUNS);
        ArrayList<Entry> normalized = new ArrayList<>(count);
        int totalCharacters = 0;
        for (int i = 0; i < count; i++) {
            Entry entry = entries.get(i);
            if (entry == null || entry.agentId.isEmpty() || entry.status.isEmpty()
                    || entry.timestampMs < 0) return "";
            String agentId = clipHead(entry.agentId, MAX_AGENT_ID_CHARACTERS);
            String status = clipHead(entry.status, MAX_STATUS_CHARACTERS);
            String output = clipTail(entry.output, MAX_OUTPUT_CHARACTERS);
            int entryCharacters = agentId.length() + status.length() + output.length()
                    + Long.toString(entry.timestampMs).length()
                    + Integer.toString(entry.exitCode).length();
            if (entryCharacters > MAX_TOTAL_CHARACTERS - totalCharacters) break;
            normalized.add(new Entry(agentId, status, entry.timestampMs, entry.exitCode, output));
            totalCharacters += entryCharacters;
        }
        StringBuilder encoded = new StringBuilder(MAGIC).append(normalized.size()).append('\n');
        for (Entry entry : normalized) {
            appendField(encoded, entry.agentId);
            appendField(encoded, entry.status);
            appendField(encoded, Long.toString(entry.timestampMs));
            appendField(encoded, Integer.toString(entry.exitCode));
            appendField(encoded, entry.output);
        }
        return encoded.toString();
    }

    public static ArrayList<Entry> decode(String encoded) {
        ArrayList<Entry> result = new ArrayList<>();
        if (encoded == null || encoded.length() > MAX_TOTAL_CHARACTERS + 512
                || !encoded.startsWith(MAGIC)) return result;
        int[] position = {MAGIC.length()};
        int count = parseBoundedInt(readLine(encoded, position), MAX_RUNS);
        if (count < 0) return result;
        int totalCharacters = 0;
        for (int i = 0; i < count; i++) {
            String agentId = readField(encoded, position, MAX_AGENT_ID_CHARACTERS);
            String status = readField(encoded, position, MAX_STATUS_CHARACTERS);
            String timestampText = readField(encoded, position, 20);
            String exitCodeText = readField(encoded, position, 12);
            String output = readField(encoded, position, MAX_OUTPUT_CHARACTERS);
            if (agentId == null || agentId.isEmpty() || status == null || status.isEmpty()
                    || timestampText == null || exitCodeText == null || output == null) {
                return new ArrayList<>();
            }
            long timestamp;
            int exitCode;
            try {
                timestamp = Long.parseLong(timestampText);
                exitCode = Integer.parseInt(exitCodeText);
            } catch (NumberFormatException invalidNumber) {
                return new ArrayList<>();
            }
            if (timestamp < 0) return new ArrayList<>();
            totalCharacters += agentId.length() + status.length() + timestampText.length()
                    + exitCodeText.length() + output.length();
            if (totalCharacters > MAX_TOTAL_CHARACTERS) return new ArrayList<>();
            result.add(new Entry(agentId, status, timestamp, exitCode, output));
        }
        if (position[0] != encoded.length()) return new ArrayList<>();
        return result;
    }

    private static void appendField(StringBuilder output, String value) {
        output.append(value.length()).append('\n').append(value).append('\n');
    }

    private static String readField(String value, int[] position, int maximum) {
        int length = parseBoundedInt(readLine(value, position), maximum);
        if (length < 0 || position[0] > value.length() - length - 1) return null;
        String field = value.substring(position[0], position[0] + length);
        position[0] += length;
        if (value.charAt(position[0]) != '\n') return null;
        position[0]++;
        return field;
    }

    private static String readLine(String value, int[] position) {
        if (position[0] < 0 || position[0] >= value.length()) return null;
        int end = value.indexOf('\n', position[0]);
        if (end < 0) return null;
        String line = value.substring(position[0], end);
        position[0] = end + 1;
        return line;
    }

    private static int parseBoundedInt(String value, int maximum) {
        if (value == null || value.isEmpty() || value.length() > 10) return -1;
        try {
            int parsed = Integer.parseInt(value);
            return parsed >= 0 && parsed <= maximum ? parsed : -1;
        } catch (NumberFormatException invalidNumber) {
            return -1;
        }
    }

    private static String clipHead(String value, int maximum) {
        return value.length() <= maximum ? value : value.substring(0, maximum);
    }

    private static String clipTail(String value, int maximum) {
        return value.length() <= maximum ? value : value.substring(value.length() - maximum);
    }
}
