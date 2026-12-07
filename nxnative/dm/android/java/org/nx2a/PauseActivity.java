package org.nx2a;

import android.app.NativeActivity;
import android.content.res.Configuration;

/** Owns the phone's pause drawer across display changes. */
abstract class PauseActivity extends NativeActivity {
    private final PauseMenu pauseMenu = new PauseMenu(this);

    protected final void showPauseMenu() { runOnUiThread(pauseMenu::refresh); }
    protected final void phonePadShown() { pauseMenu.bringToFront(); }

    @Override protected void onResume() { super.onResume(); pauseMenu.setActive(true); }
    @Override protected void onPause() { pauseMenu.setActive(false); super.onPause(); }
    @Override public void onConfigurationChanged(Configuration configuration) {
        super.onConfigurationChanged(configuration);
        pauseMenu.configurationChanged(configuration);
    }
}
