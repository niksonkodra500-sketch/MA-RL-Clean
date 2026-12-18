#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
javac --add-modules jdk.httpserver -source 17 -target 17 -d "$WORK" \
  "$ROOT/app/src/main/java/com/agentcodebase/app/ChatHistoryCodec.java" \
  "$ROOT/app/src/main/java/com/agentcodebase/app/AgentRunHistoryCodec.java" \
  "$ROOT/app/src/main/java/com/agentcodebase/app/NetworkCoachPolicy.java" \
  "$ROOT/app/src/main/java/com/agentcodebase/app/OwnedTransferCoordinator.java" \
  "$ROOT/app/src/main/java/com/agentcodebase/app/AgentJobPollSchedule.java" \
  "$ROOT/app/src/main/java/com/agentcodebase/app/AgentJobPollState.java" \
  "$ROOT/app/src/main/java/com/agentcodebase/app/AgentPendingRunPolicy.java" \
  "$ROOT/app/src/main/java/com/agentcodebase/app/AgentPollFailurePolicy.java" \
  "$ROOT/tools/NetworkCoachPolicyHarness.java" \
  "$ROOT/tools/OwnedTransferCoordinatorHarness.java" \
  "$ROOT/tools/AgentJobPollScheduleHarness.java" \
  "$ROOT/tools/ChatHistoryCodecHarness.java" \
  "$ROOT/tools/AgentRunHistoryCodecHarness.java" \
  "$ROOT/tools/AgentPendingRunPolicyHarness.java" \
  "$ROOT/tools/AgentPollFailurePolicyHarness.java"
java -cp "$WORK" com.agentcodebase.app.ChatHistoryCodecHarness
java -cp "$WORK" com.agentcodebase.app.AgentRunHistoryCodecHarness
java -cp "$WORK" com.agentcodebase.app.AgentPendingRunPolicyHarness
java -cp "$WORK" com.agentcodebase.app.AgentPollFailurePolicyHarness
java -cp "$WORK" com.agentcodebase.app.NetworkCoachPolicyHarness
java --add-modules jdk.httpserver -cp "$WORK" com.agentcodebase.app.OwnedTransferCoordinatorHarness
java -cp "$WORK" com.agentcodebase.app.AgentJobPollScheduleHarness
