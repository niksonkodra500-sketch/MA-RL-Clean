package com.agentcodebase.app;

import android.app.AlertDialog;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Handler;
import android.os.Looper;
import android.text.method.LinkMovementMethod;
import android.text.util.Linkify;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.UUID;

/** Owner-facing draft/review/approval surface for the server-side Executioner. */
final class ExecutionerView extends ScrollView {
    interface Api {
        boolean isConnected();
        JSONObject getObject(String path) throws Exception;
        JSONArray getArray(String path) throws Exception;
        JSONObject postJson(String path, JSONObject body, String idempotencyKey) throws Exception;
        JSONObject postEmpty(String path) throws Exception;
    }

    private static final int BG = Color.rgb(8, 14, 25);
    private static final int CARD = Color.rgb(17, 27, 43);
    private static final int TEXT = Color.rgb(241, 246, 252);
    private static final int MUTED = Color.rgb(151, 168, 188);
    private static final int ACCENT = Color.rgb(92, 227, 194);
    private static final int WARNING = Color.rgb(255, 202, 111);
    private static final int MAX_GOAL_CHARS = 2000;

    private final Api api;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final EditText goalInput;
    private final TextView statusView;
    private final TextView plannerDisclosureView;
    private final LinearLayout planContainer;
    private final Button draftButton;
    private final Button refreshButton;
    private final Button approveButton;
    private final Button cancelButton;
    private JSONObject plannerInfo;
    private JSONObject currentTask;
    private JSONArray capabilities = new JSONArray();
    private boolean busy;

    ExecutionerView(Context context, Api api) {
        super(context);
        this.api = api;
        setFillViewport(true);
        setBackgroundColor(BG);
        setClipToPadding(false);
        setPadding(0, 0, 0, dp(10));

        LinearLayout root = new LinearLayout(context);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(2), dp(3), dp(2), dp(10));
        addView(root, new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT));

        TextView title = text("Agent Hub Executioner", 20, TEXT, true);
        root.addView(title);
        TextView subtitle = text("A bounded planner proposes registered tools. Review every step before running it.",
                13, MUTED, false);
        addTop(root, subtitle, 5);

        plannerDisclosureView = text("Connect to the authenticated server to inspect planner settings.",
                12, MUTED, false);
        plannerDisclosureView.setPadding(dp(12), dp(11), dp(12), dp(11));
        plannerDisclosureView.setBackground(roundRect(CARD, 12, Color.rgb(41, 56, 75), 1));
        addTop(root, plannerDisclosureView, 12);

        TextView goalLabel = text("Goal", 13, TEXT, true);
        addTop(root, goalLabel, 10);
        goalInput = new EditText(context);
        goalInput.setTextColor(TEXT);
        goalInput.setHintTextColor(MUTED);
        goalInput.setHint("Describe what you want the Agent Hub to do");
        goalInput.setTextSize(14);
        goalInput.setMinLines(3);
        goalInput.setMaxLines(5);
        goalInput.setGravity(Gravity.TOP | Gravity.START);
        goalInput.setPadding(dp(12), dp(11), dp(12), dp(11));
        goalInput.setBackground(roundRect(Color.rgb(12, 20, 33), 10, Color.rgb(50, 68, 90), 1));
        addTop(root, goalInput, 6);
        TextView goalLimit = text("Up to 2,000 characters. The goal is sent to the configured planner only after you confirm.",
                11, MUTED, false);
        addTop(root, goalLimit, 4);

        LinearLayout actions = new LinearLayout(context);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        draftButton = button("Draft plan", true);
        refreshButton = button("Refresh", false);
        actions.addView(draftButton, new LinearLayout.LayoutParams(0, dp(46), 1));
        LinearLayout.LayoutParams refreshParams = new LinearLayout.LayoutParams(0, dp(46), 1);
        refreshParams.leftMargin = dp(7);
        actions.addView(refreshButton, refreshParams);
        addTop(root, actions, 10);

        statusView = text("No Executioner task loaded.", 13, MUTED, false);
        statusView.setPadding(dp(12), dp(10), dp(12), dp(10));
        statusView.setBackground(roundRect(Color.rgb(13, 23, 36), 10, Color.rgb(41, 56, 75), 1));
        addTop(root, statusView, 10);

        planContainer = new LinearLayout(context);
        planContainer.setOrientation(LinearLayout.VERTICAL);
        addTop(root, planContainer, 8);

        LinearLayout taskActions = new LinearLayout(context);
        taskActions.setOrientation(LinearLayout.HORIZONTAL);
        approveButton = button("Approve & run", true);
        cancelButton = button("Cancel task", false);
        taskActions.addView(approveButton, new LinearLayout.LayoutParams(0, dp(46), 1));
        LinearLayout.LayoutParams cancelParams = new LinearLayout.LayoutParams(0, dp(46), 1);
        cancelParams.leftMargin = dp(7);
        taskActions.addView(cancelButton, cancelParams);
        addTop(root, taskActions, 8);

        draftButton.setOnClickListener(v -> requestDraft());
        refreshButton.setOnClickListener(v -> refresh());
        approveButton.setOnClickListener(v -> confirmApproval());
        cancelButton.setOnClickListener(v -> confirmCancel());
        setActionState();
    }

    void refresh() {
        if (busy) return;
        if (!api.isConnected()) {
            plannerInfo = null;
            currentTask = null;
            capabilities = new JSONArray();
            plannerDisclosureView.setText("Connect to the authenticated, certificate-pinned Agent Hub server before using Executioner.");
            statusView.setText("No server connection.");
            planContainer.removeAllViews();
            setActionState();
            return;
        }
        setBusy(true, "Loading planner settings and latest task…");
        new Thread(() -> {
            JSONObject info = null;
            JSONArray catalog = new JSONArray();
            JSONObject latest = null;
            String error = null;
            try {
                info = api.getObject("/api/planner");
                catalog = api.getArray("/api/capabilities");
                JSONArray tasks = api.getArray("/api/tasks");
                if (tasks.length() > 0) {
                    String id = tasks.getJSONObject(0).optString("id", "");
                    if (!id.isEmpty()) latest = api.getObject("/api/tasks/" + id);
                }
            } catch (Exception ex) {
                error = safeError(ex);
            }
            JSONObject finalInfo = info;
            JSONArray finalCatalog = catalog;
            JSONObject finalLatest = latest;
            String finalError = error;
            mainHandler.post(() -> {
                setBusy(false, finalError == null ? "Executioner status refreshed." : "Refresh failed: " + finalError);
                if (finalError == null) {
                    plannerInfo = finalInfo;
                    capabilities = finalCatalog;
                    currentTask = finalLatest;
                    renderPlannerDisclosure();
                    renderTask();
                }
                setActionState();
            });
        }, "executioner-refresh").start();
    }

    private void requestDraft() {
        if (busy) return;
        if (!api.isConnected()) {
            statusView.setText("Connect to the Agent Hub server before drafting a plan.");
            return;
        }
        String goal = goalInput.getText().toString().trim();
        if (goal.isEmpty() || goal.length() > MAX_GOAL_CHARS) {
            statusView.setText("Enter a goal between 1 and " + MAX_GOAL_CHARS + " characters.");
            return;
        }
        if (plannerInfo == null || !plannerInfo.optBoolean("enabled", false)) {
            statusView.setText("The connected server has external model planning disabled.");
            return;
        }
        String model = plannerInfo.optString("model", "configured model");
        String provider = plannerInfo.optString("provider", "provider");
        String message = "Send this goal and the public capability catalog (IDs, titles, descriptions, input/output schemas, and supported binding fields) to "
                + provider + " using " + model + "?\n\n"
                + "No project source snippets are sent. Model/provider charges may apply. This creates a draft only; "
                + "no tool or agent will run until you inspect the plan and separately choose Approve & run.";
        if (plannerInfo.optBoolean("online_search_available", false)) {
            message += "\n\nThe approved plan may also include public web search; the query is sent to OpenRouter and search-provider charges may apply.";
        }
        new AlertDialog.Builder(getContext())
                .setTitle("External planner disclosure")
                .setMessage(message)
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Send goal & draft", (dialog, which) -> sendDraft(goal))
                .show();
    }

    private void sendDraft(String goal) {
        setBusy(true, "Sending the confirmed goal for a plan draft…");
        new Thread(() -> {
            JSONObject response = null;
            String error = null;
            try {
                JSONObject body = new JSONObject();
                body.put("goal", goal);
                body.put("max_parallel", 2);
                body.put("confirm_external_model", true);
                response = api.postJson("/api/tasks/draft", body, UUID.randomUUID().toString());
            } catch (Exception ex) {
                error = safeError(ex);
            }
            JSONObject finalResponse = response;
            String finalError = error;
            mainHandler.post(() -> {
                setBusy(false, finalError == null ? "Plan draft created; it has not run." : "Draft failed: " + finalError);
                if (finalError == null && finalResponse != null) {
                    currentTask = finalResponse.optJSONObject("task");
                    renderTask();
                }
                setActionState();
            });
        }, "executioner-draft").start();
    }

    private void confirmApproval() {
        if (currentTask == null || !"awaiting_approval".equals(currentTask.optString("status"))) return;
        new AlertDialog.Builder(getContext())
                .setTitle("Review exact plan before running")
                .setMessage(formatPlanForApproval(currentTask))
                .setNegativeButton("Back", null)
                .setPositiveButton("Approve & run", (dialog, which) -> approveCurrentTask())
                .show();
    }

    private void approveCurrentTask() {
        if (currentTask == null) return;
        String id = currentTask.optString("id", "");
        if (id.isEmpty()) return;
        setBusy(true, "Submitting explicit approval…");
        new Thread(() -> {
            JSONObject response = null;
            String error = null;
            try {
                response = api.postEmpty("/api/tasks/" + id + "/approve");
            } catch (Exception ex) {
                error = safeError(ex);
            }
            JSONObject finalResponse = response;
            String finalError = error;
            mainHandler.post(() -> {
                setBusy(false, finalError == null ? "Approved. The server is executing the reviewed plan." : "Approval failed: " + finalError);
                if (finalError == null && finalResponse != null) currentTask = finalResponse.optJSONObject("task");
                renderTask();
                setActionState();
            });
        }, "executioner-approve").start();
    }

    private void confirmCancel() {
        if (currentTask == null) return;
        String id = currentTask.optString("id", "");
        String status = currentTask.optString("status", "");
        if (id.isEmpty() || !("awaiting_approval".equals(status)
                || "queued".equals(status) || "running".equals(status))) return;
        new AlertDialog.Builder(getContext())
                .setTitle("Cancel this task?")
                .setMessage("The server will cancel any active steps it can stop and mark the task accordingly.")
                .setNegativeButton("Keep task", null)
                .setPositiveButton("Cancel task", (dialog, which) -> cancelCurrentTask(id))
                .show();
    }

    private void cancelCurrentTask(String id) {
        setBusy(true, "Submitting cancellation…");
        new Thread(() -> {
            JSONObject response = null;
            String error = null;
            try {
                response = api.postEmpty("/api/tasks/" + id + "/cancel");
            } catch (Exception ex) {
                error = safeError(ex);
            }
            JSONObject finalResponse = response;
            String finalError = error;
            mainHandler.post(() -> {
                setBusy(false, finalError == null ? "Cancellation requested." : "Cancellation failed: " + finalError);
                if (finalError == null && finalResponse != null) currentTask = finalResponse.optJSONObject("task");
                renderTask();
                setActionState();
            });
        }, "executioner-cancel").start();
    }

    private void renderPlannerDisclosure() {
        if (plannerInfo == null) {
            plannerDisclosureView.setText("Planner settings unavailable.");
            return;
        }
        if (!plannerInfo.optBoolean("enabled", false)) {
            plannerDisclosureView.setText("External model planning is disabled on this server. No goal is sent to a provider.");
            return;
        }
        String text = "Planner: " + plannerInfo.optString("provider", "OpenRouter") + " · "
                + plannerInfo.optString("model", "configured model")
                + "\nShares: your goal and public capability IDs, titles, descriptions, input/output schemas, and supported binding fields."
                + "\nProject snippets shared: no. Provider/model charges may apply."
                + "\nPlan drafts never run until you separately approve them.";
        if (plannerInfo.optBoolean("online_search_available", false)) {
            text += "\nWeb search is available to approved plans and may incur additional search-provider charges.";
        }
        plannerDisclosureView.setText(text);
    }

    private void renderTask() {
        planContainer.removeAllViews();
        if (currentTask == null) {
            statusView.setText("No Executioner task found on this server.");
            return;
        }
        String state = currentTask.optString("status", "unknown");
        statusView.setText("Task " + currentTask.optString("id", "") + " · " + state
                + " · approval: " + currentTask.optString("approval_state", "unknown"));
        JSONArray steps = currentTask.optJSONArray("steps");
        if (steps == null || steps.length() == 0) {
            planContainer.addView(text("This task has no valid steps.", 12, WARNING, false));
            return;
        }
        for (int i = 0; i < steps.length(); i++) {
            JSONObject step = steps.optJSONObject(i);
            if (step == null) continue;
            String capabilityId = step.optString("capability_id", "unknown capability");
            LinearLayout card = new LinearLayout(getContext());
            card.setOrientation(LinearLayout.VERTICAL);
            card.setPadding(dp(12), dp(10), dp(12), dp(10));
            card.setBackground(roundRect(CARD, 11, Color.rgb(41, 56, 75), 1));
            TextView heading = text((i + 1) + ". " + capabilityId + " · " + step.optString("status", "pending"),
                    13, TEXT, true);
            card.addView(heading);
            JSONObject input = step.optJSONObject("input");
            if (input != null && input.length() > 0) {
                addTop(card, text("Input: " + input.toString(), 11, MUTED, false), 5);
            }
            JSONArray bindings = step.optJSONArray("input_bindings");
            if (bindings != null) {
                for (int j = 0; j < bindings.length(); j++) {
                    JSONObject binding = bindings.optJSONObject(j);
                    if (binding == null) continue;
                    addTop(card, text("Input binding: " + binding.optString("target") + " ← "
                            + binding.optString("source_step") + "." + binding.optString("source_field"),
                            11, WARNING, false), 5);
                }
            }
            JSONObject resolvedInput = step.optJSONObject("resolved_input");
            if (resolvedInput != null && resolvedInput.length() > 0) {
                addTop(card, text("Resolved input: " + resolvedInput, 11, TEXT, false), 5);
            }
            JSONArray dependencies = step.optJSONArray("depends_on");
            if (dependencies != null && dependencies.length() > 0) {
                addTop(card, text("Waits for: " + dependencies.toString(), 11, MUTED, false), 4);
            }
            String effects = capabilityEffects(capabilityId);
            if (!effects.isEmpty()) addTop(card, text("Effects: " + effects, 11,
                    effects.contains("external") || effects.contains("charge") ? WARNING : MUTED, false), 5);
            String output = step.optString("output_tail", "");
            if (!output.isEmpty()) {
                TextView result = text("Result: " + output, 11, TEXT, false);
                result.setAutoLinkMask(Linkify.WEB_URLS);
                result.setMovementMethod(LinkMovementMethod.getInstance());
                addTop(card, result, 6);
            }
            addTop(planContainer, card, 7);
        }
    }

    private String capabilityEffects(String capabilityId) {
        for (int i = 0; i < capabilities.length(); i++) {
            JSONObject capability = capabilities.optJSONObject(i);
            if (capability == null || !capabilityId.equals(capability.optString("id"))) continue;
            JSONArray effects = capability.optJSONArray("effects");
            if (effects == null) return "";
            String joined = effects.toString();
            if (capabilityId.equals("online.web_search")) {
                return "external Internet request; query shared with OpenRouter; provider charges may apply";
            }
            if (joined.contains("local_process")) {
                return "runs a registered local process; project output is possible";
            }
            return joined.replace('[', ' ').replace(']', ' ').replace('"', ' ').trim();
        }
        return "";
    }

    private String formatPlanForApproval(JSONObject task) {
        StringBuilder builder = new StringBuilder();
        builder.append("Task ").append(task.optString("id", "")).append(" will run up to ")
                .append(task.optInt("max_parallel", 1)).append(" steps in parallel.\n\n");
        JSONArray steps = task.optJSONArray("steps");
        if (steps != null) {
            for (int i = 0; i < steps.length(); i++) {
                JSONObject step = steps.optJSONObject(i);
                if (step == null) continue;
                String cap = step.optString("capability_id", "unknown capability");
                builder.append(i + 1).append(". ").append(cap).append("\n");
                JSONObject input = step.optJSONObject("input");
                if (input != null && input.length() > 0) builder.append("   Input: ").append(input).append("\n");
                JSONArray bindings = step.optJSONArray("input_bindings");
                if (bindings != null) {
                    for (int j = 0; j < bindings.length(); j++) {
                        JSONObject binding = bindings.optJSONObject(j);
                        if (binding != null) {
                            builder.append("   Input binding: ")
                                    .append(binding.optString("target")).append(" ← ")
                                    .append(binding.optString("source_step")).append('.')
                                    .append(binding.optString("source_field")).append("\n");
                        }
                    }
                }
                JSONArray deps = step.optJSONArray("depends_on");
                if (deps != null && deps.length() > 0) builder.append("   Waits for: ").append(deps).append("\n");
                String effects = capabilityEffects(cap);
                if (!effects.isEmpty()) builder.append("   Effects: ").append(effects).append("\n");
                builder.append('\n');
            }
        }
        builder.append("Bindings resolve only from a declared direct dependency into local project.search; "
                + "online search inputs remain literal reviewed text. The exact resolved local inputs are "
                + "saved with the task. Approving starts the registered steps on the server. Local agent "
                + "processes run under the server account and are not OS-sandboxed.");
        return builder.toString();
    }

    private void setActionState() {
        boolean connected = api.isConnected();
        boolean plannerReady = connected && plannerInfo != null && plannerInfo.optBoolean("enabled", false);
        boolean awaiting = currentTask != null && "awaiting_approval".equals(currentTask.optString("status"));
        String state = currentTask == null ? "" : currentTask.optString("status", "");
        boolean canCancel = "awaiting_approval".equals(state) || "queued".equals(state) || "running".equals(state);
        draftButton.setEnabled(!busy && plannerReady);
        refreshButton.setEnabled(!busy && connected);
        approveButton.setEnabled(!busy && awaiting);
        cancelButton.setEnabled(!busy && canCancel);
        draftButton.setAlpha(draftButton.isEnabled() ? 1f : 0.55f);
        refreshButton.setAlpha(refreshButton.isEnabled() ? 1f : 0.55f);
        approveButton.setAlpha(approveButton.isEnabled() ? 1f : 0.55f);
        cancelButton.setAlpha(cancelButton.isEnabled() ? 1f : 0.55f);
    }

    private void setBusy(boolean value, String message) {
        busy = value;
        if (message != null) statusView.setText(message);
        setActionState();
    }

    private static String safeError(Exception ex) {
        String message = ex.getMessage();
        if (message == null || message.trim().isEmpty()) return ex.getClass().getSimpleName();
        return message.length() > 400 ? message.substring(0, 400) : message;
    }

    private Button button(String label, boolean primary) {
        Button result = new Button(getContext());
        result.setAllCaps(false);
        result.setText(label);
        result.setTextSize(13);
        result.setTypeface(null, Typeface.BOLD);
        result.setTextColor(primary ? Color.rgb(7, 22, 25) : TEXT);
        result.setBackground(roundRect(primary ? ACCENT : Color.rgb(17, 27, 43),
                11, primary ? Color.rgb(70, 186, 166) : Color.rgb(50, 68, 90), 1));
        result.setPadding(dp(10), dp(6), dp(10), dp(6));
        return result;
    }

    private TextView text(String value, int size, int color, boolean bold) {
        TextView view = new TextView(getContext());
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        if (bold) view.setTypeface(null, Typeface.BOLD);
        view.setLineSpacing(dp(2), 1.0f);
        return view;
    }

    private void addTop(LinearLayout parent, View child, int marginDp) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(marginDp);
        parent.addView(child, params);
    }

    private GradientDrawable roundRect(int color, int radiusDp, int strokeColor, int strokeDp) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(color);
        drawable.setCornerRadius(dp(radiusDp));
        if (strokeDp > 0) drawable.setStroke(dp(strokeDp), strokeColor);
        return drawable;
    }

    private int dp(float value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
