package org.nx2a;

import android.content.Intent;
import java.nio.charset.StandardCharsets;

/** System text input and document import for ordinary single-screen games. */
public class GameActivity extends CheckpointActivity {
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

    // Keep the original JNI entry points for single-screen hosts built before external checkpoints.
    @Override native void chooseCheckpoint(int choice);
    @Override native void requestCheckpoint();
    @Override native long saveConflictId();
    @Override native int resolveSaveConflict(long ticket, boolean overwrite);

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
        }
    }
    @Override protected void onDestroy() { driver.close(); files.close(); keyboard.pause(true); super.onDestroy(); }
}
