package com.agentcodebase.app;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** Bounded, versioned serialization for the recent on-device chat transcript. */
public final class ChatHistoryCodec {
    public static final int MAX_MESSAGES = 12;
    public static final int MAX_CHARACTERS = 64000;
    private static final String MAGIC = "MA-RL-CHAT-1\n";

    private ChatHistoryCodec() {}

    public static String encode(List<String[]> messages) {
        if (messages == null || messages.isEmpty() || (messages.size() & 1) != 0) return "";
        int end = messages.size();
        int start = Math.max(0, end - MAX_MESSAGES);
        if ((start & 1) != 0) start++;

        ArrayList<String[]> selectedInReverse = new ArrayList<>();
        int usedCharacters = 0;
        for (int i = end - 2; i >= start; i -= 2) {
            String[] user = messages.get(i);
            String[] assistant = messages.get(i + 1);
            if (!isTurn(user, "user") || !isTurn(assistant, "assistant")) return "";
            int pairCharacters = user[1].length() + assistant[1].length();
            if (pairCharacters > MAX_CHARACTERS - usedCharacters) break;
            selectedInReverse.add(assistant);
            selectedInReverse.add(user);
            usedCharacters += pairCharacters;
        }
        Collections.reverse(selectedInReverse);

        StringBuilder encoded = new StringBuilder(MAGIC).append(selectedInReverse.size()).append('\n');
        for (String[] turn : selectedInReverse) {
            encoded.append("user".equals(turn[0]) ? 'U' : 'A').append('\n')
                    .append(turn[1].length()).append('\n').append(turn[1]).append('\n');
        }
        return encoded.toString();
    }

    public static ArrayList<String[]> decode(String encoded) {
        ArrayList<String[]> result = new ArrayList<>();
        if (encoded == null || !encoded.startsWith(MAGIC)) return result;
        int[] position = {MAGIC.length()};
        String countLine = readLine(encoded, position);
        int count = parseBoundedInt(countLine, MAX_MESSAGES);
        if (count < 0 || (count & 1) != 0) return result;

        int totalCharacters = 0;
        for (int i = 0; i < count; i++) {
            String role = readLine(encoded, position);
            String expectedRole = (i & 1) == 0 ? "U" : "A";
            if (!expectedRole.equals(role)) return new ArrayList<>();
            int length = parseBoundedInt(readLine(encoded, position), MAX_CHARACTERS);
            if (length < 0 || length > MAX_CHARACTERS - totalCharacters
                    || position[0] > encoded.length() - length - 1) return new ArrayList<>();
            String message = encoded.substring(position[0], position[0] + length);
            position[0] += length;
            if (encoded.charAt(position[0]) != '\n') return new ArrayList<>();
            position[0]++;
            result.add(new String[]{(i & 1) == 0 ? "user" : "assistant", message});
            totalCharacters += length;
        }
        if (position[0] != encoded.length()) return new ArrayList<>();
        return result;
    }

    private static boolean isTurn(String[] turn, String role) {
        return turn != null && turn.length >= 2 && role.equals(turn[0]) && turn[1] != null;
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
        } catch (NumberFormatException ignored) {
            return -1;
        }
    }
}
