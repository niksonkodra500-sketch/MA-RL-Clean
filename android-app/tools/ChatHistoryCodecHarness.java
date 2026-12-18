package com.agentcodebase.app;

import java.util.ArrayList;
import java.util.Arrays;

public final class ChatHistoryCodecHarness {
    private static int checks;

    public static void main(String[] args) {
        check(ChatHistoryCodec.encode(new ArrayList<>()).isEmpty(), "empty history stays empty");
        check(ChatHistoryCodec.decode(null).isEmpty(), "missing history restores empty");
        check(ChatHistoryCodec.decode("not a MA-RL transcript").isEmpty(), "unknown format restores empty");

        ArrayList<String[]> unusual = new ArrayList<>();
        unusual.add(new String[]{"user", "line one\nline two · 🙂"});
        unusual.add(new String[]{"assistant", "A: 12\nU: payload-like text survives"});
        ArrayList<String[]> unusualRoundTrip = ChatHistoryCodec.decode(ChatHistoryCodec.encode(unusual));
        check(unusualRoundTrip.size() == 2, "round trip retains both sides of a turn");
        check(Arrays.equals(unusual.get(0), unusualRoundTrip.get(0)), "Unicode and newlines survive user message");
        check(Arrays.equals(unusual.get(1), unusualRoundTrip.get(1)), "delimiter-like text survives assistant message");

        ArrayList<String[]> longHistory = new ArrayList<>();
        for (int pair = 0; pair < 8; pair++) {
            longHistory.add(new String[]{"user", "question " + pair});
            longHistory.add(new String[]{"assistant", "answer " + pair});
        }
        ArrayList<String[]> cappedMessages = ChatHistoryCodec.decode(ChatHistoryCodec.encode(longHistory));
        check(cappedMessages.size() == ChatHistoryCodec.MAX_MESSAGES, "storage retains at most twelve messages");
        check("question 2".equals(cappedMessages.get(0)[1]), "message cap keeps the newest six exchanges");
        check("answer 7".equals(cappedMessages.get(11)[1]), "message cap retains the newest reply");

        ArrayList<String[]> longTurns = new ArrayList<>();
        String sixThousand = repeat('x', 6000);
        for (int pair = 0; pair < 8; pair++) {
            longTurns.add(new String[]{"user", pair + sixThousand});
            longTurns.add(new String[]{"assistant", pair + sixThousand});
        }
        ArrayList<String[]> cappedCharacters = ChatHistoryCodec.decode(ChatHistoryCodec.encode(longTurns));
        int characters = 0;
        for (String[] turn : cappedCharacters) characters += turn[1].length();
        check(characters <= ChatHistoryCodec.MAX_CHARACTERS, "storage stays within the 64,000-character budget");
        check("7".equals(cappedCharacters.get(cappedCharacters.size() - 1)[1].substring(0, 1)),
                "character cap retains the most recent complete exchange");
        check((cappedCharacters.size() & 1) == 0, "character cap never restores a partial exchange");

        check(ChatHistoryCodec.decode("MA-RL-CHAT-1\n13\n").isEmpty(), "oversized message count is rejected");
        check(ChatHistoryCodec.decode("MA-RL-CHAT-1\n1\n").isEmpty(), "partial exchange is rejected");
        check(ChatHistoryCodec.decode("MA-RL-CHAT-1\n2\nA\n0\n\nU\n0\n\n").isEmpty(),
                "out-of-order roles are rejected");
        check(ChatHistoryCodec.decode("MA-RL-CHAT-1\n2\nU\n999999999999\n").isEmpty(),
                "oversized length header is rejected");
        check(ChatHistoryCodec.decode("MA-RL-CHAT-1\n2\nU\n1\nx\nA\n1\ny\ntrailing").isEmpty(),
                "trailing corruption is rejected instead of partially restoring");

        ArrayList<String[]> invalidRoles = new ArrayList<>();
        invalidRoles.add(new String[]{"assistant", "unexpected"});
        invalidRoles.add(new String[]{"user", "unexpected"});
        check(ChatHistoryCodec.encode(invalidRoles).isEmpty(), "invalid roles are not persisted");
        ArrayList<String[]> unpaired = new ArrayList<>();
        unpaired.add(new String[]{"user", "incomplete"});
        check(ChatHistoryCodec.encode(unpaired).isEmpty(), "incomplete exchanges are not persisted");

        System.out.println("ChatHistoryCodec: " + checks + " checks passed.");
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
