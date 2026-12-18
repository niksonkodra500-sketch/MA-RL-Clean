package com.agentcodebase.app;

import java.util.ArrayList;
import java.util.Arrays;

public final class AgentRunHistoryCodecHarness {
    private static int checks;

    public static void main(String[] args) {
        check(AgentRunHistoryCodec.encode(null).isEmpty(), "missing history encodes empty");
        check(AgentRunHistoryCodec.decode(null).isEmpty(), "missing history restores empty");
        check(AgentRunHistoryCodec.decode("future-version").isEmpty(), "unknown format restores empty");

        AgentRunHistoryCodec.Entry sample = new AgentRunHistoryCodec.Entry(
                "independent-q", "Completed · exit code 0", 1766074800123L, 0,
                "Greedy evaluation: 200/200\nRESULT: coordination learned · 🙂");
        ArrayList<AgentRunHistoryCodec.Entry> roundTrip = AgentRunHistoryCodec.decode(
                AgentRunHistoryCodec.encode(Arrays.asList(sample)));
        check(roundTrip.size() == 1, "round trip retains one completed run");
        check(roundTrip.get(0).agentId.equals(sample.agentId)
                        && roundTrip.get(0).status.equals(sample.status)
                        && roundTrip.get(0).timestampMs == sample.timestampMs
                        && roundTrip.get(0).exitCode == sample.exitCode
                        && roundTrip.get(0).output.equals(sample.output),
                "agent, status, timestamp, exit code, Unicode, and multiline output survive");

        ArrayList<AgentRunHistoryCodec.Entry> many = new ArrayList<>();
        for (int i = 0; i < 15; i++) {
            many.add(new AgentRunHistoryCodec.Entry("agent-" + i, "finished", i, i,
                    "result-" + i));
        }
        ArrayList<AgentRunHistoryCodec.Entry> capped = AgentRunHistoryCodec.decode(
                AgentRunHistoryCodec.encode(many));
        check(capped.size() == AgentRunHistoryCodec.MAX_RUNS, "storage caps history at ten runs");
        check("agent-0".equals(capped.get(0).agentId)
                        && "agent-9".equals(capped.get(9).agentId),
                "history retains the newest entries and drops the oldest");

        String longOutput = "HEAD" + repeat('x', AgentRunHistoryCodec.MAX_OUTPUT_CHARACTERS + 50) + "TAIL";
        ArrayList<AgentRunHistoryCodec.Entry> cappedOutput = AgentRunHistoryCodec.decode(
                AgentRunHistoryCodec.encode(Arrays.asList(new AgentRunHistoryCodec.Entry(
                        "agent", "done", 1, 0, longOutput))));
        String savedOutput = cappedOutput.get(0).output;
        check(savedOutput.length() == AgentRunHistoryCodec.MAX_OUTPUT_CHARACTERS,
                "each saved run has a bounded output tail");
        check(savedOutput.endsWith("TAIL") && !savedOutput.startsWith("HEAD"),
                "output truncation preserves the most useful tail");

        check(AgentRunHistoryCodec.decode("MA-RL-RUNS-1\n11\n").isEmpty(),
                "oversized run count is rejected");
        check(AgentRunHistoryCodec.decode("MA-RL-RUNS-1\n1\n").isEmpty(),
                "truncated run record is rejected");
        check(AgentRunHistoryCodec.decode("MA-RL-RUNS-1\n1\n2\nid\n4\ndone\n1\n1\n4\nout\n")
                        .isEmpty(), "truncated field body is rejected");
        check(AgentRunHistoryCodec.decode("MA-RL-RUNS-1\n1\n2\nid\n4\ndone\nx\n1\n1\n0\n0\n\n")
                        .isEmpty(), "invalid timestamp is rejected");
        check(AgentRunHistoryCodec.decode("MA-RL-RUNS-1\n1\n2\nid\n4\ndone\n1\n1\nx\n0\n0\n\n")
                        .isEmpty(), "invalid exit code is rejected");
        check(AgentRunHistoryCodec.decode("MA-RL-RUNS-1\n1\n2\nid\n4\ndone\n1\n1\n0\n0\n\nextra")
                        .isEmpty(), "trailing corruption is rejected");

        ArrayList<AgentRunHistoryCodec.Entry> invalid = new ArrayList<>();
        invalid.add(new AgentRunHistoryCodec.Entry("", "done", 1, 0, "output"));
        check(AgentRunHistoryCodec.encode(invalid).isEmpty(), "empty agent identifiers are not stored");
        invalid.clear();
        invalid.add(new AgentRunHistoryCodec.Entry("agent", "", 1, 0, "output"));
        check(AgentRunHistoryCodec.encode(invalid).isEmpty(), "empty statuses are not stored");
        invalid.clear();
        invalid.add(new AgentRunHistoryCodec.Entry("agent", "done", -1, 0, "output"));
        check(AgentRunHistoryCodec.encode(invalid).isEmpty(), "negative timestamps are not stored");

        System.out.println("AgentRunHistoryCodec: " + checks + " checks passed.");
    }

    private static String repeat(char value, int count) {
        StringBuilder result = new StringBuilder(count);
        for (int i = 0; i < count; i++) result.append(value);
        return result.toString();
    }

    private static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
        checks++;
    }
}
