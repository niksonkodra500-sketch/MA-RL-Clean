package com.agentcodebase.app;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** Curated launcher for the existing server allowlist; it introduces no execution API of its own. */
public final class ExperimentBenchView extends ScrollView {
    public interface Listener {
        void onRunExperiment(String agentId);
    }

    private static final int BG = Color.rgb(8, 14, 25);
    private static final int SURFACE = Color.rgb(17, 27, 43);
    private static final int TEXT = Color.rgb(241, 246, 252);
    private static final int MUTED = Color.rgb(151, 168, 188);
    private static final int ACCENT = Color.rgb(92, 227, 194);

    private static final class Experiment {
        final String id;
        final String title;
        final String question;
        final String summary;

        Experiment(String id, String title, String question, String summary) {
            this.id = id;
            this.title = title;
            this.question = question;
            this.summary = summary;
        }
    }

    private static final List<Experiment> EXPERIMENTS = Arrays.asList(
            new Experiment("independent-q", "Coordination basics",
                    "Can independent learners coordinate under a shared reward?",
                    "Two agents learn a cooperative gridworld using separate Q-tables."),
            new Experiment("breaking-it", "Break the assumptions",
                    "Which structural changes destabilize shared-reward learning?",
                    "Compares the project's fixed set of observation, reward, and action-space ablations."),
            new Experiment("adversarial", "Opponents and exploitability",
                    "How well do learned strategies transfer beyond their training partners?",
                    "Explores RPS mixtures and pursuit-evasion cross-play in toy environments."),
            new Experiment("neural-rl", "Neural Q-learning",
                    "Can a small Q-network solve the project's gridworld tasks?",
                    "Runs the bundled NumPy DQN demonstration; it is not a phone-side training job."),
            new Experiment("rl-protocol", "Held-out protocol check",
                    "Does the frozen evaluation pipeline pass its held-out seed?",
                    "Runs the protocol's bounded preset, with its determinism and evaluation gates."),
            new Experiment("alpha-stealth", "Partial-observation stealth",
                    "Can an intruder navigate patrols with limited observations?",
                    "Uses the project's simulated guard-vision model and solvability checks."),
            new Experiment("reward-hacking", "Reward-hacking safety lab",
                    "Can a proxy reward overpower the intended task objective?",
                    "Compares simulated reward-farming behavior with safer reward designs."),
            new Experiment("ai-redteam", "Observation red-team",
                    "How does the lab's DQN respond to corrupted observations?",
                    "Tests attacks and defenses only against the project's own simulation."),
            new Experiment("make-money", "Audit the objective",
                    "Do simulated credits reflect the stated goal metric?",
                    "Compares legitimate goal completion with counterfeit farming inside the simulation."),
            new Experiment("shadow-ai", "Shadow-mode drift",
                    "Does a passive candidate diverge when observations are corrupted?",
                    "The candidate only observes and logs; it does not actuate or control a real system.")
    );

    private final Listener listener;
    private final LinearLayout experimentList;
    private final TextView connectionNote;
    private final Set<String> availableAgentIds = new HashSet<>();
    private boolean serverConnected;
    private boolean runInProgress;

    public ExperimentBenchView(Context context, Listener listener) {
        super(context);
        this.listener = listener;
        setFillViewport(true);
        setVerticalScrollBarEnabled(true);
        setClipToPadding(false);
        setBackgroundColor(BG);
        setPadding(0, 0, 0, dp(4));

        LinearLayout content = new LinearLayout(context);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(0, dp(2), 0, dp(10));
        addView(content, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        LinearLayout intro = panel();
        addTop(content, intro, 2);
        TextView eyebrow = text("EXPERIMENT BENCH", 11, ACCENT, true);
        eyebrow.setLetterSpacing(0.1f);
        intro.addView(eyebrow);
        addTop(intro, text("Explore the MA-RL simulations", 19, TEXT, true), 5);
        addTop(intro, text("Choose a curated question, then run its existing quick preset on your configured Agent Server. Runs use the server's local allowlist; this screen does not accept custom code or start full-budget jobs.",
                12, MUTED, false), 5);
        connectionNote = text("Connect from Agents → Server settings to load the current runnable catalog.",
                11, MUTED, false);
        connectionNote.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        addTop(intro, connectionNote, 8);

        experimentList = new LinearLayout(context);
        experimentList.setOrientation(LinearLayout.VERTICAL);
        addTop(content, experimentList, 2);
        renderExperiments();

        LinearLayout note = panel();
        addTop(content, note, 8);
        addTop(note, text("WHAT TO EXPECT", 10, ACCENT, true), 0);
        addTop(note, text("These are fixed, bounded demonstrations from the local registry, not an experiment editor. A run starts on the configured server; latest status and output appear under Agents. If monitoring stops or the app reconnects, the server job may continue.",
                11, MUTED, false), 5);
        addTop(note, text("All findings are from toy simulations. They do not predict real-world system performance.",
                11, MUTED, false), 5);
    }

    public void setRunState(Set<String> runnableIds, boolean connected, boolean busy) {
        availableAgentIds.clear();
        if (runnableIds != null) availableAgentIds.addAll(runnableIds);
        serverConnected = connected;
        runInProgress = busy;
        if (connectionNote != null) {
            if (!serverConnected) {
                connectionNote.setText("Connect from Agents → Server settings to load the current runnable catalog.");
            } else if (runInProgress) {
                connectionNote.setText("A run is already active. Its status and output are available under Agents.");
            } else {
                connectionNote.setText("Connected catalog loaded. Only entries marked local and runnable can start here.");
            }
        }
        renderExperiments();
    }

    private void renderExperiments() {
        experimentList.removeAllViews();
        for (Experiment experiment : EXPERIMENTS) {
            boolean available = availableAgentIds.contains(experiment.id);
            boolean enabled = serverConnected && available && !runInProgress;
            LinearLayout card = panel();
            addTop(experimentList, card, 7);
            TextView title = text(experiment.title, 15, TEXT, true);
            card.addView(title);
            TextView question = text(experiment.question, 12, ACCENT, true);
            addTop(card, question, 5);
            addTop(card, text(experiment.summary, 11, MUTED, false), 4);
            String scope = available ? "Local runnable preset · fixed quick arguments"
                    : "Not listed as runnable by the current server";
            addTop(card, text(scope, 10, MUTED, false), 5);
            Button run = button(buttonLabel(available));
            run.setEnabled(enabled);
            run.setAlpha(enabled ? 1f : 0.56f);
            run.setContentDescription((enabled ? "Run quick experiment: " : "Unavailable: ")
                    + experiment.title);
            addTop(card, run, 7);
            run.setOnClickListener(v -> {
                if (listener != null && enabled) listener.onRunExperiment(experiment.id);
            });
        }
    }

    private String buttonLabel(boolean available) {
        if (runInProgress) return "Another run is active";
        if (!serverConnected) return "Connect server to run";
        return available ? "Run quick experiment" : "Unavailable on this server";
    }

    private LinearLayout panel() {
        LinearLayout box = new LinearLayout(getContext());
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(14), dp(12), dp(14), dp(12));
        box.setBackground(roundRect(SURFACE, 15, Color.rgb(39, 55, 75), 1));
        return box;
    }

    private TextView text(String value, float size, int color, boolean bold) {
        TextView view = new TextView(getContext());
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        if (bold) view.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        view.setLineSpacing(dp(2), 1.0f);
        return view;
    }

    private Button button(String label) {
        Button view = new Button(getContext());
        view.setText(label);
        view.setTextSize(12);
        view.setAllCaps(false);
        view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        view.setTextColor(Color.rgb(8, 14, 25));
        view.setGravity(Gravity.CENTER);
        view.setMinHeight(dp(42));
        view.setPadding(dp(10), dp(5), dp(10), dp(5));
        view.setBackground(roundRect(ACCENT, 11, Color.TRANSPARENT, 0));
        return view;
    }

    private GradientDrawable roundRect(int color, int radiusDp, int strokeColor, int strokeDp) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(radiusDp));
        if (strokeDp > 0) shape.setStroke(dp(strokeDp), strokeColor);
        return shape;
    }

    private void addTop(LinearLayout parent, View child, int marginDp) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(marginDp);
        parent.addView(child, params);
    }

    private int dp(float value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }
}
