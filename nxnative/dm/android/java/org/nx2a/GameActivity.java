package org.nx2a;

import android.content.Intent;
import java.nio.charset.StandardCharsets;

/** System text input and document import for ordinary single-screen games. */
public class GameActivity extends PauseActivity {
    private final GameKeyboard keyboard = new GameKeyboard(this);
    private final GameFiles files = new GameFiles(this);
    private int preferredGameRefreshRate;

    // Called by the Vulkan presenter when the selected FPS limit changes.
    private void setPreferredGameRefreshRate(int hz) {
        runOnUiThread(() -> {
            preferredGameRefreshRate = hz;
            GameRefreshRate.apply(getWindow(), preferredGameRefreshRate);
        });
    }

    private final GameCheckpoint checkpoint = new GameCheckpoint(this);
    native void chooseCheckpoint(int choice);
    native void requestCheckpoint();
    native long saveConflictId();
    native int resolveSaveConflict(long ticket, boolean overwrite);

    // Called from the native checkpoint coordinator.
    private void checkpointStatus(int state) { checkpoint.checkpointStatus(state); }
    private void offerRuntimeCheckpoint() { checkpoint.offerRuntimeCheckpoint(); }
    private void offerCheckpoint() { checkpoint.offerCheckpoint(); }

    private final GameDriver driver = new GameDriver(this);
    public void openVulkanDriver() { driver.open(); }
    public String vulkanDriverForLaunch() { return driver.forLaunch(); }
    public void importLosslessDll() { files.openLossless(); }
    @Override protected void onActivityResult(int request, int result, Intent data) {
        if (!driver.result(request, result, data) && !files.result(request, result, data)) super.onActivityResult(request, result, data);
    }

    private static String text(byte[] value) {
        return value == null ? "" : new String(value, StandardCharsets.UTF_8);
    }

    // Guest callers wait off the UI thread. Ordinary UTF-8, not JNI modified UTF-8.
    public byte[] readKeyboard(byte[] title, byte[] subtitle, byte[] guide, byte[] initial, int min, int max) {
        return keyboard.read(text(title), text(subtitle), text(guide), text(initial), min, max);
    }

    @Override protected void onResume() { super.onResume(); keyboard.pause(false); }
    @Override protected void onPause() { keyboard.pause(true); super.onPause(); }
    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (focused) {
            GameRefreshRate.apply(getWindow(), preferredGameRefreshRate);
            checkpoint.saveWhenReady();
        }
    }
    @Override protected void onDestroy() { checkpoint.close(); driver.close(); files.close(); keyboard.pause(true); super.onDestroy(); }
}
