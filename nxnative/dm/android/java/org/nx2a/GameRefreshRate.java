package org.nx2a;

import android.view.Display;
import android.view.Window;
import android.view.WindowManager;

final class GameRefreshRate {
    static void apply(Window window, int hz) {
        int preferredModeId = 0;
        if (hz > 0) {
            Display display = window.getWindowManager().getDefaultDisplay();
            Display.Mode current = display.getMode();
            for (Display.Mode mode : display.getSupportedModes()) {
                if (mode.getPhysicalWidth() == current.getPhysicalWidth()
                        && mode.getPhysicalHeight() == current.getPhysicalHeight()
                        && Math.abs(mode.getRefreshRate() - hz) < 0.5f) {
                    preferredModeId = mode.getModeId();
                    break;
                }
            }
        }
        WindowManager.LayoutParams attrs = window.getAttributes();
        if (attrs.preferredDisplayModeId != preferredModeId || attrs.preferredRefreshRate != hz) {
            attrs.preferredDisplayModeId = preferredModeId;
            attrs.preferredRefreshRate = hz;
            window.setAttributes(attrs);
        }
    }
}
