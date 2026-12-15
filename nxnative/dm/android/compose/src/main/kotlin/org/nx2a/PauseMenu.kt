package org.nx2a

import android.app.Dialog
import android.content.Context
import android.content.res.Configuration
import android.graphics.Color as AndroidColor
import android.graphics.drawable.ColorDrawable
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.WindowManager
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ComposeView
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.setViewTreeLifecycleOwner
import androidx.savedstate.SavedStateRegistryOwner
import androidx.savedstate.SavedStateRegistryController
import androidx.savedstate.setViewTreeSavedStateRegistryOwner

/** The native input looper owns gameplay and settings. The dialog owns input to its window. */
internal class PauseMenu(private val activity: PauseActivity) {
    private val handler = Handler(Looper.getMainLooper())
    private val tick = Runnable { refresh() }
    private val prefs by lazy { activity.getSharedPreferences("pause_menu", Context.MODE_PRIVATE) }
    private var active = false
    private var dialog: MenuDialog? = null
    private var model by mutableStateOf(MenuSnapshot())
    private var theme by mutableStateOf(MenuTheme.SYSTEM)
    private var systemDark by mutableStateOf(false)

    private var hasSceneMode = true
    private external fun sceneMode(): Int
    private var hasFramegenOptions = true
    private external fun framegenOptions(): Int
    private var hasFpsOptions = true
    private external fun fpsOptions(): IntArray?
    private var legacyState = false
    private external fun readStateV2(): IntArray
    private external fun readState(): IntArray
    private external fun exportName(): String
    private external fun send(item: Int, value: Int)

    fun setActive(value: Boolean) {
        active = value
        if (value) {
            theme = MenuTheme.entries.getOrElse(prefs.getInt("theme", 0)) { MenuTheme.SYSTEM }
            configurationChanged(activity.resources.configuration)
            // Older host libraries can still run this APK after a host-only update.
            refresh()
        } else {
            handler.removeCallbacks(tick)
            hide()
        }
    }

    fun configurationChanged(configuration: Configuration) {
        systemDark = isDark(configuration)
    }

    fun bringToFront() {
        if (dialog != null) {
            hide()
            refresh()
        }
    }

    fun refresh() {
        handler.removeCallbacks(tick)
        if (!active || activity.isFinishing || activity.isDestroyed) return
        val state = try {
            if (legacyState) readState() else try {
                readStateV2()
            } catch (_: UnsatisfiedLinkError) {
                legacyState = true
                readState()
            }
        } catch (error: UnsatisfiedLinkError) {
            Log.d("nx2a-menu", "Native pause bridge is unavailable", error)
            return
        }
        val lastItem = if (legacyState) MenuItem.DISPLAY else MenuItem.entries.last()
        if (state.size - 4 != lastItem.nativeId + 1) {
            Log.e("nx2a-menu", "Unexpected pause state size ${state.size}")
            hide()
            send(-1, 0)
            return
        }
        if (state[0] == 0) {
            hide()
            return
        }
        if (state[0] == 1) {
            val slot = 4 + MenuItem.FRAMEGEN.nativeId
            val legacy = state[slot]
            if (hasFramegenOptions) {
                try { state[slot] = framegenOptions() }
                catch (_: UnsatisfiedLinkError) { hasFramegenOptions = false }
            }
            if (!hasFramegenOptions && legacy >= 0) state[slot] = (3 shl 2) or legacy
            val mode = if (hasSceneMode && state[4 + MenuItem.MODE.nativeId] >= 0) {
                try { sceneMode() } catch (_: UnsatisfiedLinkError) { hasSceneMode = false; -1 }
            } else -1
            if (mode >= 0) state[4 + MenuItem.MODE.nativeId] = mode
            model = MenuSnapshot(
                fpsOptions = if (hasFpsOptions) {
                    try { fpsOptions()?.toList().orEmpty() }
                    catch (_: UnsatisfiedLinkError) { hasFpsOptions = false; emptyList() }
                } else emptyList(),
                supports1080p = mode >= 0,
                section = MenuSection.entries.getOrElse(state[1]) { MenuSection.GAME },
                checkpoint = state[2],
                export = state[3],
                values = state.drop(4),
                exportName = if (state[3] == 2) exportName() else "",
            )
            if (dialog == null) show()
        } else {
            hide() // The C layout editor or save picker takes the game's input again.
        }
        handler.postDelayed(tick, 80)
    }

    private fun show() {
        val window = MenuDialog(activity)
        dialog = window
        try {
            window.open()
        } catch (error: RuntimeException) {
            Log.e("nx2a-menu", "Unable to display the pause menu", error)
            hide()
            send(-1, 0) // Let the still-paused native game display its own panel.
        }
    }

    private fun hide() {
        dialog?.close()
        dialog = null
    }

    private fun act(item: MenuItem, value: Int = 0) {
        if (!model.saving) send(item.nativeId, value)
    }

    private fun selectSection(section: MenuSection) {
        if (section != model.section) act(MenuItem.TAB, section.ordinal)
    }

    private fun changeSection(delta: Int) {
        val sections = MenuSection.entries
        selectSection(sections[(sections.indexOf(model.section) + delta + sections.size) % sections.size])
    }

    private fun selectTheme(value: MenuTheme) {
        theme = value
        prefs.edit().putInt("theme", value.ordinal).apply()
    }

    private inner class MenuDialog(context: Context) :
        Dialog(context, android.R.style.Theme_Material_NoActionBar), LifecycleOwner, SavedStateRegistryOwner {
        private val registry = LifecycleRegistry(this)
        private val savedState = SavedStateRegistryController.create(this)
        private var hatX = 0
        private var hatY = 0

        override val lifecycle: Lifecycle get() = registry
        override val savedStateRegistry get() = savedState.savedStateRegistry

        fun open() {
            setCancelable(false)
            val window = requireNotNull(window)
            window.setBackgroundDrawable(ColorDrawable(AndroidColor.TRANSPARENT))
            window.clearFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND)
            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            WindowCompat.setDecorFitsSystemWindows(window, false)
            savedState.performAttach()
            savedState.performRestore(null)
            registry.currentState = Lifecycle.State.CREATED

            val root = ComposeView(context).apply {
                setViewTreeLifecycleOwner(this@MenuDialog)
                setViewTreeSavedStateRegistryOwner(this@MenuDialog)
                setContent {
                    PauseDrawer(
                        model = model,
                        theme = theme,
                        dark = theme == MenuTheme.DARK || (theme == MenuTheme.SYSTEM && systemDark),
                        act = ::act,
                        selectSection = ::selectSection,
                        selectTheme = ::selectTheme,
                    )
                }
            }
            setContentView(root)
            show()
            window.setLayout(WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.MATCH_PARENT)
            WindowCompat.getInsetsController(window, root).apply {
                systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                hide(WindowInsetsCompat.Type.systemBars())
            }
            registry.currentState = Lifecycle.State.RESUMED
        }

        fun close() {
            dismiss()
            if (registry.currentState.isAtLeast(Lifecycle.State.CREATED))
                registry.currentState = Lifecycle.State.DESTROYED
        }

        @Suppress("DEPRECATION")
        override fun onBackPressed() = act(MenuItem.RESUME)

        override fun dispatchKeyEvent(event: KeyEvent): Boolean {
            val byLabel = model[MenuItem.PAD] == 1
            val confirm = if (byLabel) KeyEvent.KEYCODE_BUTTON_A else KeyEvent.KEYCODE_BUTTON_B
            val back = if (byLabel) KeyEvent.KEYCODE_BUTTON_B else KeyEvent.KEYCODE_BUTTON_A
            return when (event.keyCode) {
                back, KeyEvent.KEYCODE_BACK, KeyEvent.KEYCODE_BUTTON_MODE, KeyEvent.KEYCODE_MENU,
                KeyEvent.KEYCODE_BUTTON_START -> {
                    if (event.action == KeyEvent.ACTION_UP && !event.isCanceled) act(MenuItem.RESUME)
                    true
                }
                confirm -> {
                    super.dispatchKeyEvent(KeyEvent(event.downTime, event.eventTime, event.action,
                        KeyEvent.KEYCODE_DPAD_CENTER, event.repeatCount, event.metaState,
                        event.deviceId, event.scanCode, event.flags, InputDevice.SOURCE_DPAD))
                    true
                }
                KeyEvent.KEYCODE_BUTTON_L1, KeyEvent.KEYCODE_BUTTON_L2,
                KeyEvent.KEYCODE_BUTTON_R1, KeyEvent.KEYCODE_BUTTON_R2 -> {
                    if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) {
                        val left = event.keyCode == KeyEvent.KEYCODE_BUTTON_L1 || event.keyCode == KeyEvent.KEYCODE_BUTTON_L2
                        changeSection(if (left) -1 else 1)
                    }
                    true
                }
                else -> super.dispatchKeyEvent(event)
            }
        }

        override fun dispatchGenericMotionEvent(event: MotionEvent): Boolean {
            if (!event.isFromSource(InputDevice.SOURCE_JOYSTICK) || event.action != MotionEvent.ACTION_MOVE)
                return super.dispatchGenericMotionEvent(event)

            fun direction(hat: Int, stick: Int): Int {
                val hatValue = event.getAxisValue(hat)
                val axis = if (kotlin.math.abs(hatValue) >= 0.5f) hatValue else event.getAxisValue(stick)
                return when {
                    axis < -0.5f -> -1
                    axis > 0.5f -> 1
                    else -> 0
                }
            }
            fun move(code: Int) {
                super.dispatchKeyEvent(KeyEvent(event.eventTime, event.eventTime, KeyEvent.ACTION_DOWN,
                    code, 0, 0, event.deviceId, 0, 0, InputDevice.SOURCE_DPAD))
                super.dispatchKeyEvent(KeyEvent(event.eventTime, event.eventTime, KeyEvent.ACTION_UP,
                    code, 0, 0, event.deviceId, 0, 0, InputDevice.SOURCE_DPAD))
            }

            val x = direction(MotionEvent.AXIS_HAT_X, MotionEvent.AXIS_X)
            val y = direction(MotionEvent.AXIS_HAT_Y, MotionEvent.AXIS_Y)
            if (y != 0 && y != hatY) move(if (y < 0) KeyEvent.KEYCODE_DPAD_UP else KeyEvent.KEYCODE_DPAD_DOWN)
            if (x != 0 && x != hatX) move(if (x < 0) KeyEvent.KEYCODE_DPAD_LEFT else KeyEvent.KEYCODE_DPAD_RIGHT)
            hatX = x
            hatY = y
            return true
        }
    }

    private fun isDark(configuration: Configuration): Boolean =
        (configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES
}
