package org.nx2a;

/** Phone-side checkpoint UI shared by the system-keyboard launchers. */
abstract class CheckpointActivity extends PauseActivity {
    final GameCheckpoint checkpoint = new GameCheckpoint(this);

    native void chooseCheckpoint(int choice);
    native void requestCheckpoint();
    native long saveConflictId();
    native int resolveSaveConflict(long ticket, boolean overwrite);

    protected final void checkpointStatus(int state) { checkpoint.checkpointStatus(state); }
    protected final void offerRuntimeCheckpoint() { checkpoint.offerRuntimeCheckpoint(); }
    protected final void offerCheckpoint() { checkpoint.offerCheckpoint(); }

    boolean gameInputHasFocus() { return hasWindowFocus(); }
    void checkpointDialogClosed() {}

    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (focused) checkpoint.saveWhenReady();
    }

    @Override protected void onDestroy() {
        checkpoint.close();
        super.onDestroy();
    }
}
