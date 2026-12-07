package org.nx2a;

import android.app.NativeActivity;
import android.content.Intent;
import android.content.res.Configuration;
import android.view.Display;
import android.view.WindowManager;
import java.nio.charset.StandardCharsets;

/** System text input and document import for ordinary single-screen games. */
public class GameActivity extends NativeActivity {
    private final GameKeyboard keyboard = new GameKeyboard(this);
    private final GameFiles files = new GameFiles(this);
    private final PauseMenu pauseMenu = new PauseMenu(this);

    // The native input thread hands the paused game to the Android UI thread.
    private void showPauseMenu() { runOnUiThread(pauseMenu::refresh); }

    private boolean uncappedFrameGeneration;

    // Called by the Vulkan presenter when the effective frame-generation setting changes.
    private void setUncappedFrameGeneration(boolean enabled) {
        runOnUiThread(() -> {
            uncappedFrameGeneration = enabled;
            updateDisplayMode();
        });
    }

    private void updateDisplayMode() {
        int preferredModeId = 0;
        if (uncappedFrameGeneration) {
            Display display = getWindowManager().getDefaultDisplay();
            Display.Mode current = display.getMode();
            for (Display.Mode mode : display.getSupportedModes()) {
                if (mode.getPhysicalWidth() == current.getPhysicalWidth()
                        && mode.getPhysicalHeight() == current.getPhysicalHeight()
                        && Math.abs(mode.getRefreshRate() - 120f) < 0.5f) {
                    preferredModeId = mode.getModeId();
                    break;
                }
            }
        }
        WindowManager.LayoutParams attrs = getWindow().getAttributes();
        if (attrs.preferredDisplayModeId != preferredModeId) {
            attrs.preferredDisplayModeId = preferredModeId;
            getWindow().setAttributes(attrs);
        }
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

    @Override protected void onResume() { super.onResume(); keyboard.pause(false); pauseMenu.setActive(true); }
    @Override protected void onPause() { pauseMenu.setActive(false); keyboard.pause(true); super.onPause(); }
    @Override public void onConfigurationChanged(Configuration configuration) {
        super.onConfigurationChanged(configuration);
        pauseMenu.configurationChanged(configuration);
    }
    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (focused) {
            updateDisplayMode();
            checkpoint.saveWhenReady();
        }
    }
    @Override protected void onDestroy() { pauseMenu.setActive(false); checkpoint.close(); driver.close(); files.close(); keyboard.pause(true); super.onDestroy(); }
}
