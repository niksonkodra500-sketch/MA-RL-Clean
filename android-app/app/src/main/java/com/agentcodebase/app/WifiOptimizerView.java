package com.agentcodebase.app;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** Internet Enhancer: app-owned request measurements plus clearly scoped connection diagnostics. */
public final class WifiOptimizerView extends ScrollView {
    private static final int BG = Color.rgb(8, 14, 25);
    private static final int SURFACE = Color.rgb(17, 27, 43);
    private static final int SURFACE_ALT = Color.rgb(15, 23, 37);
    private static final int TEXT = Color.rgb(241, 246, 252);
    private static final int MUTED = Color.rgb(151, 168, 188);
    private static final int ACCENT = Color.rgb(92, 227, 194);
    private static final int BORDER = Color.rgb(39, 55, 75);

    private final Activity activity;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final Runnable refreshRunnable = this::refresh;
    private TextView connectionValue;
    private TextView signalValue;
    private TextView signalDetail;
    private TextView linkRateValue;
    private TextView bandValue;
    private TextView responseValue;
    private TextView checkStatus;
    private TextView policyValue;
    private TextView adviceValue;
    private TextView requestMetricsValue;
    private Button checkButton;
    private ConnectivityManager connectivityManager;
    private ConnectivityManager.NetworkCallback networkCallback;
    private Network wifiNetwork;
    private boolean connected;
    private int rssi = Integer.MIN_VALUE;
    private int linkSpeed = -1;
    private int frequency = -1;
    private boolean onWifi;
    private boolean vpnActive;
    private boolean internetValidated;
    private boolean metered;
    private boolean meteredKnown;
    private boolean checking;
    private boolean monitoring;

    public WifiOptimizerView(Context context) {
        super(context);
        if (!(context instanceof Activity)) throw new IllegalArgumentException("Activity context required");
        activity = (Activity) context;
        setFillViewport(true);
        setBackgroundColor(BG);
        buildContent();
    }

    private void buildContent() {
        LinearLayout content = new LinearLayout(activity);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(1), dp(8), dp(1), dp(16));
        addView(content, new ScrollView.LayoutParams(
                LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT));

        TextView eyebrow = text("INTERNET ENHANCER", 10, ACCENT, true);
        eyebrow.setLetterSpacing(0.10f);
        addTop(content, eyebrow, 0);
        addTop(content, text("Improve MA-RL requests", 24, TEXT, true), 5);
        TextView intro = text("Measure MA-RL agent-status checks against a modeled baseline; Google probes are optional connection diagnostics, not a system-wide Wi-Fi speed boost.",
                13, MUTED, false);
        intro.setLineSpacing(dp(2), 1.0f);
        addTop(content, intro, 4);

        LinearLayout requestCard = panel();
        addTop(content, requestCard, 14);
        addTop(requestCard, text("MA-RL OWNED REQUESTS", 10, ACCENT, true), 0);
        TextView requestExplanation = text("Agent job status checks use an adaptive 2–10 second cadence over the existing pinned HTTPS connection.",
                11, MUTED, false);
        requestExplanation.setLineSpacing(dp(2), 1.0f);
        addTop(requestCard, requestExplanation, 5);
        TextView scheduleModel = text("", 12, TEXT, false);
        scheduleModel.setLineSpacing(dp(2), 1.0f);
        int scheduled = AgentJobPollSchedule.scheduledRequestCount(AgentJobPollSchedule.MAX_WINDOW_MS);
        int reference = AgentJobPollSchedule.oneSecondReferenceCount(AgentJobPollSchedule.MAX_WINDOW_MS);
        int modeledAvoided = Math.max(0, reference - scheduled);
        double modeledPercent = reference == 0 ? 0.0 : modeledAvoided * 100.0 / reference;
        scheduleModel.setText("15-minute schedule model: " + scheduled + " checks vs " + reference
                + " at a fixed 1-second cadence (" + modeledAvoided + " fewer; "
                + String.format(java.util.Locale.ROOT, "%.1f", modeledPercent)
                + "% modeled). This is a schedule comparison, not a live A/B test.");
        addTop(requestCard, scheduleModel, 6);
        requestMetricsValue = text("No agent status checks recorded yet. Connect to your server and run a local agent to measure this app's actual requests.",
                11, TEXT, false);
        requestMetricsValue.setLineSpacing(dp(2), 1.0f);
        addTop(requestCard, requestMetricsValue, 7);
        renderAgentStatusMetrics();

        LinearLayout transferPrototypeCard = panel();
        addTop(content, transferPrototypeCard, 10);
        addTop(transferPrototypeCard, text("RESUMABLE TRANSFER · TEST PROTOTYPE", 10, MUTED, true), 0);
        TextView transferScope = text("The byte-range helper is not wired to production app downloads or a live endpoint. It is exercised only by deterministic loopback tests; this screen does not start a transfer.",
                11, MUTED, false);
        transferScope.setLineSpacing(dp(2), 1.0f);
        addTop(transferPrototypeCard, transferScope, 5);

        LinearLayout connectionCard = panel();
        addTop(content, connectionCard, 14);
        addTop(connectionCard, text("ACTIVE NETWORK", 10, MUTED, true), 0);
        connectionValue = text("Checking active network…", 14, TEXT, true);
        addTop(connectionCard, connectionValue, 8);
        signalValue = text("Signal hidden", 24, TEXT, true);
        addTop(connectionCard, signalValue, 8);
        signalDetail = text("Android may withhold Wi-Fi link details on this device.", 12, MUTED, false);
        addTop(connectionCard, signalDetail, 3);
        TextView privacy = text("No Wi-Fi name, router address, or nearby-network scan is collected.",
                11, MUTED, false);
        privacy.setLineSpacing(dp(2), 1.0f);
        addTop(connectionCard, privacy, 12);

        LinearLayout metrics = new LinearLayout(activity);
        metrics.setOrientation(LinearLayout.HORIZONTAL);
        addTop(content, metrics, 10);
        LinearLayout rateCard = metricCard("LINK RATE EST.", "OS-reported · not internet speed");
        metrics.addView(rateCard, new LinearLayout.LayoutParams(0,
                LayoutParams.WRAP_CONTENT, 1f));
        View metricGap = new View(activity);
        metrics.addView(metricGap, new LinearLayout.LayoutParams(dp(9), 1));
        LinearLayout bandCard = metricCard("WI-FI BAND", "Current network");
        metrics.addView(bandCard, new LinearLayout.LayoutParams(0,
                LayoutParams.WRAP_CONTENT, 1f));

        LinearLayout responseCard = panel();
        addTop(content, responseCard, 10);
        addTop(responseCard, text("HTTPS RESPONSE TIME", 10, MUTED, true), 0);
        responseValue = text("Not tested yet", 21, TEXT, true);
        responseValue.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        addTop(responseCard, responseValue, 7);
        checkStatus = text("Google connectivity diagnostics: 3 small HTTPS requests, not a Wi-Fi speed test.", 11, MUTED, false);
        checkStatus.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        checkStatus.setLineSpacing(dp(2), 1.0f);
        addTop(responseCard, checkStatus, 4);
        TextView checkDisclosure = text("This diagnostic sends 3 GET requests to Google at connectivitycheck.gstatic.com. Google can see your connection's public IP address. MA-RL does not send your Wi-Fi name or router address.",
                11, MUTED, false);
        checkDisclosure.setLineSpacing(dp(2), 1.0f);
        addTop(responseCard, checkDisclosure, 8);
        checkButton = button("Check connection", true);
        checkButton.setContentDescription("Run three small HTTPS checks on the active Wi-Fi network");
        addTop(responseCard, checkButton, 8);
        checkButton.setOnClickListener(v -> runCheck());

        LinearLayout policyCard = panel();
        addTop(content, policyCard, 10);
        addTop(policyCard, text("TRANSFER POLICY PREVIEW", 10, ACCENT, true), 0);
        TextView policyNote = text("Hypothetical preview only: a 64 MiB Wi-Fi-only transfer with metered data disabled. Nothing is downloaded or scheduled; this screen only applies Android's bandwidth estimate to the example and does not change the network.",
                11, MUTED, false);
        policyNote.setLineSpacing(dp(2), 1.0f);
        addTop(policyCard, policyNote, 5);
        policyValue = text("Waiting for network state…", 12, TEXT, false);
        policyValue.setLineSpacing(dp(2), 1.0f);
        addTop(policyCard, policyValue, 5);

        LinearLayout adviceCard = panel();
        adviceCard.setBackground(roundRect(Color.rgb(20, 39, 48), 16, Color.rgb(41, 85, 88), 1));
        addTop(content, adviceCard, 10);
        addTop(adviceCard, text("NEXT STEP", 10, ACCENT, true), 0);
        adviceValue = text("Run a check for a recommendation.", 13, TEXT, false);
        adviceValue.setLineSpacing(dp(3), 1.0f);
        addTop(adviceCard, adviceValue, 6);

        Button settingsButton = button("Open Android Internet settings", false);
        settingsButton.setContentDescription("Open Android Internet settings to manage Wi-Fi");
        addTop(content, settingsButton, 8);
        settingsButton.setOnClickListener(v -> openInternetSettings());

        TextView limitation = text("Android keeps Wi-Fi controls in system settings. MA-RL can diagnose and guide, but it cannot silently switch networks, edit saved Wi-Fi settings, or reboot a router.",
                11, MUTED, false);
        limitation.setLineSpacing(dp(3), 1.0f);
        addTop(content, limitation, 13);
    }

    /** Store only aggregate local request metrics; no job IDs, prompts, or server data are saved. */
    public void recordAgentStatusMetrics(int checks, long elapsedMs, String status, boolean complete) {
        SharedPreferences preferences = activity.getSharedPreferences("ma_rl_network_metrics", Context.MODE_PRIVATE);
        preferences.edit()
                .putInt("agent_status_checks", Math.max(0, checks))
                .putLong("agent_status_elapsed_ms", Math.max(0L, elapsedMs))
                .putString("agent_status_label", status == null ? "" : status)
                .putBoolean("agent_status_complete", complete)
                .apply();
        Runnable render = this::renderAgentStatusMetrics;
        if (Looper.myLooper() == Looper.getMainLooper()) render.run();
        else activity.runOnUiThread(render);
    }

    private void renderAgentStatusMetrics() {
        if (requestMetricsValue == null) return;
        SharedPreferences preferences = activity.getSharedPreferences("ma_rl_network_metrics", Context.MODE_PRIVATE);
        int checks = preferences.getInt("agent_status_checks", 0);
        long elapsedMs = preferences.getLong("agent_status_elapsed_ms", 0L);
        String status = preferences.getString("agent_status_label", "");
        boolean complete = preferences.getBoolean("agent_status_complete", true);
        if (checks <= 0) {
            requestMetricsValue.setText(status.isEmpty()
                    ? "No agent status checks recorded yet. Connect to your server and run a local agent to measure this app's actual requests."
                    : "Latest run: " + status + ". No status response was measured.");
            return;
        }
        int reference = AgentJobPollSchedule.oneSecondReferenceCount(elapsedMs);
        int difference = Math.abs(reference - checks);
        double percent = reference == 0 ? 0.0 : difference * 100.0 / reference;
        String comparison = checks <= reference
                ? difference + " fewer than the fixed 1-second reference"
                : difference + " more than the fixed 1-second reference";
        String seconds = String.format(java.util.Locale.ROOT, "%.1f", elapsedMs / 1000.0);
        requestMetricsValue.setText("Last run (observed): " + checks + " status checks in " + seconds
                + " s · " + (complete ? "run ended" : "monitoring") + ". Same-window 1-second reference: "
                + reference + " checks; " + comparison + " (" + String.format(java.util.Locale.ROOT,
                "%.1f", percent) + "% modeled). The reference is calculated, not a parallel A/B run."
                + (status.isEmpty() ? "" : "\nStatus: " + status));
    }

    private LinearLayout metricCard(String label, String caption) {
        LinearLayout card = panel();
        card.setPadding(dp(12), dp(12), dp(12), dp(12));
        addTop(card, text(label, 9, MUTED, true), 0);
        TextView value = text("—", 19, TEXT, true);
        addTop(card, value, 7);
        TextView sub = text(caption, 10, MUTED, false);
        sub.setLineSpacing(dp(2), 1.0f);
        addTop(card, sub, 3);
        if ("LINK RATE EST.".equals(label)) linkRateValue = value;
        else bandValue = value;
        return card;
    }

    /** Start a short-lived callback while the host activity is in the foreground. */
    public void startMonitoring() {
        if (monitoring || activity.isFinishing() || activity.isDestroyed()) return;
        connectivityManager = (ConnectivityManager)
                activity.getSystemService(Context.CONNECTIVITY_SERVICE);
        if (connectivityManager == null) return;
        networkCallback = new ConnectivityManager.NetworkCallback() {
            @Override public void onAvailable(Network network) { scheduleRefresh(); }
            @Override public void onLost(Network network) { scheduleRefresh(); }
            @Override public void onCapabilitiesChanged(Network network, NetworkCapabilities caps) {
                scheduleRefresh();
            }
        };
        try {
            connectivityManager.registerDefaultNetworkCallback(networkCallback);
            monitoring = true;
        } catch (RuntimeException ignored) {
            networkCallback = null;
        }
    }

    /** Unregister callbacks while the host activity is paused. */
    public void stopMonitoring() {
        mainHandler.removeCallbacks(refreshRunnable);
        if (!monitoring || connectivityManager == null || networkCallback == null) return;
        try {
            connectivityManager.unregisterNetworkCallback(networkCallback);
        } catch (RuntimeException ignored) {
            // The system may already have removed the callback during process teardown.
        }
        monitoring = false;
        networkCallback = null;
    }

    private void scheduleRefresh() {
        if (activity.isFinishing() || activity.isDestroyed()) return;
        mainHandler.removeCallbacks(refreshRunnable);
        mainHandler.postDelayed(refreshRunnable, 250);
    }

    /** Refresh the active connection snapshot; call when the tab is shown and on Activity resume. */
    public void refresh() {
        if (activity.isFinishing() || activity.isDestroyed()) return;
        NetworkCapabilities caps = null;
        try {
            ConnectivityManager manager = connectivityManager;
            if (manager == null) {
                manager = (ConnectivityManager) activity.getSystemService(Context.CONNECTIVITY_SERVICE);
                connectivityManager = manager;
            }
            Network active = manager == null ? null : manager.getActiveNetwork();
            caps = manager == null || active == null ? null : manager.getNetworkCapabilities(active);
            connected = active != null && caps != null;
            vpnActive = caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN);
            onWifi = !vpnActive && caps != null
                    && caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI);
            wifiNetwork = onWifi ? active : null;
            internetValidated = caps != null
                    && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED);
            meteredKnown = caps != null;
            metered = caps != null && !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED);
            WifiInfo info = null;
            if (onWifi && caps != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                Object transportInfo = caps.getTransportInfo();
                if (transportInfo instanceof WifiInfo) info = (WifiInfo) transportInfo;
            }
            if (info == null && onWifi) {
                WifiManager wifi = (WifiManager) activity.getApplicationContext()
                        .getSystemService(Context.WIFI_SERVICE);
                try {
                    if (wifi != null) info = wifi.getConnectionInfo();
                } catch (SecurityException ignored) {
                    // Some Android builds redact Wi-Fi details unless extra location permissions are granted.
                }
            }
            rssi = info == null ? Integer.MIN_VALUE : info.getRssi();
            linkSpeed = info == null ? -1 : info.getLinkSpeed();
            frequency = info == null ? -1 : info.getFrequency();
        } catch (Exception ignored) {
            onWifi = false;
            connected = false;
            vpnActive = false;
            wifiNetwork = null;
            internetValidated = false;
            meteredKnown = false;
            rssi = Integer.MIN_VALUE;
            linkSpeed = -1;
            frequency = -1;
        }
        renderConnection(caps);
    }

    private void renderConnection(NetworkCapabilities caps) {
        renderPolicy(caps);
        if (vpnActive) {
            connectionValue.setText("VPN route · " + networkFlags() + " · underlying Wi-Fi hidden");
            signalValue.setText("Wi-Fi not visible");
            signalDetail.setText("Android exposes the VPN route, not its underlying Wi-Fi link, to this tab.");
            linkRateValue.setText("—");
            bandValue.setText("—");
            adviceValue.setText("This tab will not guess the Wi-Fi signal or attribute VPN response time to Wi-Fi. Your VPN and server settings remain unchanged.");
            return;
        }
        if (!onWifi) {
            if (caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR))
                connectionValue.setText("Mobile data · " + networkFlags() + " · Wi-Fi not checked");
            else if (connected)
                connectionValue.setText("Other active network · " + networkFlags() + " · Wi-Fi not checked");
            else connectionValue.setText("No active network · Wi-Fi not checked");
            signalValue.setText("No Wi-Fi");
            signalDetail.setText("Connect to Wi-Fi in Android Internet settings to check its link.");
            linkRateValue.setText("—");
            bandValue.setText("—");
            adviceValue.setText("The Network tab only measures a visible Wi-Fi route. Choose a Wi-Fi network in Android settings, then return and check again.");
            return;
        }
        connectionValue.setText("Wi-Fi · " + networkFlags());
        if (rssi <= -127 || rssi == Integer.MIN_VALUE) {
            signalValue.setText("Signal hidden");
            signalDetail.setText("Android withheld signal details; no location permission is requested.");
        } else {
            signalValue.setText(qualityFor(rssi));
            signalDetail.setText(rssi + " dBm · " + signalDescription(rssi));
        }
        linkRateValue.setText(linkSpeed > 0 ? linkSpeed + " Mbps est." : "—");
        bandValue.setText(bandFor(frequency));
        updateAdvice(null, false);
    }

    private void renderPolicy(NetworkCapabilities caps) {
        NetworkCoachPolicy.Transport transport;
        if (vpnActive) transport = NetworkCoachPolicy.Transport.VPN;
        else if (caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI))
            transport = NetworkCoachPolicy.Transport.WIFI;
        else if (caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR))
            transport = NetworkCoachPolicy.Transport.CELLULAR;
        else if (caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET))
            transport = NetworkCoachPolicy.Transport.ETHERNET;
        else if (connected) transport = NetworkCoachPolicy.Transport.OTHER;
        else transport = NetworkCoachPolicy.Transport.NONE;

        int estimatedKbps = caps == null ? 0 : Math.max(0, caps.getLinkDownstreamBandwidthKbps());
        NetworkCoachPolicy.NetworkState state = new NetworkCoachPolicy.NetworkState(
                transport, connected, internetValidated, metered, estimatedKbps);
        NetworkCoachPolicy.TransferRequest example = new NetworkCoachPolicy.TransferRequest(
                64L * 1024L * 1024L, true, false, 0, 0);
        NetworkCoachPolicy.Decision decision = NetworkCoachPolicy.decide(state, example);
        if (decision.shouldResume()) {
            policyValue.setText("Hypothetical policy result: RESUME · " + decision.maxConcurrentTransfers
                    + " concurrent transfer(s) · " + (decision.chunkSizeBytes / 1024L)
                    + " KiB chunks. " + decision.reason);
        } else {
            String backoff = decision.retryWaitSeconds > 0
                    ? " Retry in " + decision.retryWaitSeconds + " seconds." : "";
            policyValue.setText("Hypothetical policy result: DEFER · " + decision.reason + backoff);
        }
    }

    private String networkFlags() {
        String validation = internetValidated ? "internet validated" : "internet not validated";
        String meteredLabel = !meteredKnown ? "metered status unknown"
                : (metered ? "metered" : "not metered");
        return validation + " · " + meteredLabel;
    }

    private void runCheck() {
        refresh();
        if (!onWifi || wifiNetwork == null) {
            responseValue.setText(vpnActive ? "VPN route" : "Wi-Fi required");
            checkStatus.setText(vpnActive
                    ? "Android does not expose the underlying Wi-Fi route here, so no Wi-Fi-specific check was run."
                    : "Connect to Wi-Fi, then run the check again.");
            return;
        }
        if (checking) return;
        checking = true;
        checkButton.setEnabled(false);
        checkButton.setText("Checking…");
        responseValue.setText("Testing…");
        checkStatus.setText("Three small HTTPS requests; each should return HTTP 204.");
        final Network network = wifiNetwork;
        new Thread(() -> {
            List<Long> times = new ArrayList<>();
            int successes = 0;
            boolean portal = false;
            for (int i = 0; i < 3; i++) {
                HttpURLConnection connection = null;
                try {
                    long start = System.nanoTime();
                    URL url = new URL("https://connectivitycheck.gstatic.com/generate_204");
                    connection = (HttpURLConnection) network.openConnection(url);
                    connection.setRequestMethod("GET");
                    connection.setConnectTimeout(3500);
                    connection.setReadTimeout(3500);
                    connection.setUseCaches(false);
                    connection.setInstanceFollowRedirects(false);
                    int code = connection.getResponseCode();
                    long elapsed = (System.nanoTime() - start) / 1_000_000L;
                    if (code == 204) {
                        times.add(elapsed);
                        successes++;
                    } else if (code >= 200 && code < 400) {
                        portal = true;
                    }
                } catch (Exception ignored) {
                    // Report the test outcome without exposing exception details.
                } finally {
                    if (connection != null) connection.disconnect();
                }
            }
            Collections.sort(times);
            final int valid = successes;
            final Long median = times.isEmpty() ? null : times.get(times.size() / 2);
            final boolean possiblePortal = portal;
            activity.runOnUiThread(() -> {
                if (activity.isFinishing() || activity.isDestroyed()) return;
                checking = false;
                checkButton.setEnabled(true);
                checkButton.setText("Check connection");
                refresh();
                if (!network.equals(wifiNetwork)) {
                    responseValue.setText("Network changed");
                    checkStatus.setText("The active Wi-Fi changed during the check. Run it again for the current network.");
                    return;
                }
                if (possiblePortal) {
                    responseValue.setText(median == null ? "Check sign-in" : median + " ms");
                    checkStatus.setText("Got a web page or redirect instead of HTTP 204; a network sign-in page may be required.");
                } else if (median == null) {
                    responseValue.setText("No valid response");
                    checkStatus.setText("No HTTP 204 response over Wi-Fi. Check the router, internet service, or test access.");
                } else {
                    responseValue.setText(median + " ms");
                    checkStatus.setText(valid == 3 ? "Median of 3 HTTPS requests · 3/3 returned HTTP 204"
                            : "Median of valid responses · " + valid + "/3 returned HTTP 204");
                }
                updateAdvice(median, possiblePortal);
            });
        }, "ma-rl-wifi-check").start();
    }

    private void updateAdvice(Long latency, boolean portal) {
        if (portal) {
            adviceValue.setText("The test got a web page or redirect instead of its expected empty response. A sign-in portal or network interception may be present; open Android Internet settings to check.");
        } else if (!onWifi) {
            adviceValue.setText("Connect to Wi-Fi in Android Internet settings, then run the check.");
        } else if (rssi > -127 && rssi != Integer.MIN_VALUE && rssi <= -75) {
            adviceValue.setText("The Wi-Fi signal is weak. Try moving closer to the router or reducing walls between you and it, then check again.");
        } else if (latency == null) {
            adviceValue.setText("Place the router in an open, central spot. Run the HTTPS response check; moving closer and retesting helps separate weak Wi-Fi from upstream delays.");
        } else if (latency > 180) {
            adviceValue.setText("Internet response is slow. Wi-Fi, the router, your provider, or the test route can contribute. Retest closer to the router; if it stays slow, check with your provider.");
        } else if (latency > 90) {
            adviceValue.setText("Response is somewhat delayed. Retest near the router; if it improves there, distance or obstacles may contribute.");
        } else {
            adviceValue.setText("This check looks responsive. Keep the router open and elevated; no system setting needs changing based on this result.");
        }
    }

    private void openInternetSettings() {
        Intent panel = new Intent("android.settings.panel.action.INTERNET_CONNECTIVITY");
        try {
            activity.startActivity(panel);
        } catch (Exception ignored) {
            try {
                activity.startActivity(new Intent(Settings.ACTION_WIFI_SETTINGS));
            } catch (Exception alsoIgnored) {
                adviceValue.setText("Open Android Settings and choose Network & internet → Internet or Wi-Fi.");
            }
        }
    }

    private String qualityFor(int value) {
        if (value >= -55) return "Excellent";
        if (value >= -67) return "Good";
        if (value >= -75) return "Fair";
        return "Weak";
    }

    private String signalDescription(int value) {
        if (value >= -55) return "strong link";
        if (value >= -67) return "reliable range";
        if (value >= -75) return "some distance or obstacles";
        return "try moving closer to the router";
    }

    private String bandFor(int value) {
        if (value <= 0) return "—";
        if (value < 2500) return "2.4 GHz";
        if (value < 5925) return "5 GHz";
        return "6 GHz";
    }

    private LinearLayout panel() {
        LinearLayout card = new LinearLayout(activity);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(14), dp(14), dp(14), dp(14));
        card.setBackground(roundRect(SURFACE, 16, BORDER, 1));
        return card;
    }

    private Button button(String title, boolean primary) {
        Button value = new Button(activity);
        value.setText(title);
        value.setTextSize(13);
        value.setAllCaps(false);
        value.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        value.setTextColor(primary ? BG : TEXT);
        value.setGravity(Gravity.CENTER);
        value.setMinHeight(dp(46));
        value.setPadding(dp(12), dp(7), dp(12), dp(7));
        value.setBackground(roundRect(primary ? ACCENT : SURFACE_ALT, 12,
                primary ? Color.TRANSPARENT : BORDER, primary ? 0 : 1));
        return value;
    }

    private TextView text(String value, float size, int color, boolean bold) {
        TextView view = new TextView(activity);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        if (bold) view.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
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
                LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(marginDp);
        parent.addView(child, params);
    }

    private int dp(float value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }
}
