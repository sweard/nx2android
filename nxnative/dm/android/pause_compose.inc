// The Compose dialog owns the drawer's input. Apply its commands on the native
// input looper, alongside touch, controllers and the existing native submenu actions.
enum { PAUSE_CLOSED, PAUSE_MAIN, PAUSE_CHILD };
enum { PAUSE_FALLBACK = -1 };
enum { PAUSE_MODE, PAUSE_TAB, PAUSE_CHECKPOINT, PAUSE_EXPORT, PAUSE_VALUES };
// Indexed by the Compose JNI action ID.
static const int pause_items[] = {
    OVM_OVERLAY, OVM_OPACITY, OVM_EDIT, OVM_RUMBLE, OVM_FPS, OVM_MODE, OVM_EXPORT,
    OVM_IMPORT, OVM_PAD, OVM_AUDIO, OVM_FRAMEGEN, OVM_FG_TARGET, OVM_FG_IMPORT,
    OVM_ROW_FPS, OVM_ROW_SOC, OVM_ROW_BAT, OVM_ROW_DRV, OVM_ROW_GRAPH, OVM_POS,
    OVM_COLOUR, OVM_OUTLINE, OVM_SIZE, OVM_RESUME, OVM_TAB, OVM_CHECKPOINT,
    OVM_DRIVER, OVM_SR, OVM_SHARP, OVM_ZONE,
    -1, -1,   // retired action IDs in installed Compose drawers
    OVM_TOUCH, OVM_EXTERNAL_SIZE, OVM_DISPLAY, OVM_MENU_BTN,
};
enum { PAUSE_ITEM_COUNT = sizeof pause_items / sizeof *pause_items };

static int pause_item(int index) {
    return index >= 0 && index < PAUSE_ITEM_COUNT ? pause_items[index] : -1;
}

typedef struct pause_action {
    int item, value;
    struct pause_action *next;
} pause_action;
static pthread_mutex_t g_pause_actions_mu = PTHREAD_MUTEX_INITIALIZER;
static pause_action *g_pause_head, *g_pause_tail;

static int pause_tab(int tab) {
    switch (tab) {
    case 0: return OV_TAB_GAMEPAD;
    case 1: return OV_TAB_GAME;
    case 2: return OV_TAB_COUNTER;
    case 3: return OV_TAB_STYLE;
    default: return -1;
    }
}

static int pause_mode(void) {
    if (atomic_load(&g_menu) != MENU_DRAWER) return PAUSE_CLOSED;
    return atomic_load(&g_edit) || atomic_load(&g_sp_on) || atomic_load(&g_tx_on) ? PAUSE_CHILD : PAUSE_MAIN;
}

static int pause_value(int item) {
    int fps = atomic_load(&g_fps_opts);
    switch (item) {
    case OVM_OVERLAY: return atomic_load(&g_set_overlay);
    case OVM_MENU_BTN: return dm_menu_btn_autohide();
    case OVM_TOUCH: return dm_touch_passthrough();
    case OVM_OPACITY: return atomic_load(&g_set_opacity);
    case OVM_RUMBLE: return atomic_load(&g_set_rumble);
    case OVM_FPS: return atomic_load(&g_set_fps);
    case OVM_MODE: return dm_opmode() != 0;
    case OVM_PAD: return pad_labels();
    case OVM_FRAMEGEN: return vk_lsfg_available() ? dm_framegen_backend() == FG_LSFG : -1;
    case OVM_FG_TARGET: {
        int hz = dm_framegen_target();
        return hz == 0 ? 2 : hz >= 90 ? 1 : 0;
    }
    case OVM_SR: return dm_overlay_sr();
    case OVM_SHARP: return dm_overlay_sharp();
    case OVM_ZONE: return dm_overlay_stick_zone();
    case OVM_DISPLAY: return dm_overlay_display();
    case OVM_ROW_FPS: return !!(fpso_rows(fps) & FPSO_FPS);
    case OVM_ROW_SOC: return !!(fpso_rows(fps) & FPSO_SOC);
    case OVM_ROW_BAT: return !!(fpso_rows(fps) & FPSO_BAT);
    case OVM_ROW_DRV: return !!(fpso_rows(fps) & FPSO_DRV);
    case OVM_ROW_GRAPH: return !!(fpso_rows(fps) & FPSO_GRAPH);
    case OVM_POS: return fpso_pos(fps);
    case OVM_COLOUR: return fpso_colour(fps);
    case OVM_OUTLINE: return fpso_outline(fps);
    case OVM_SIZE: return fpso_size(fps);
    default: return 0;
    }
}

static jintArray pause_read_state(JNIEnv *env, int count) {
    jint state[PAUSE_VALUES + PAUSE_ITEM_COUNT];
    state[PAUSE_MODE] = pause_mode();
    state[PAUSE_CHECKPOINT] = dm_checkpoint_state();
    state[PAUSE_EXPORT] = atomic_load(&g_sv_st);
    state[PAUSE_TAB] = 0;
    for (int i = 0; i < count; i++) state[PAUSE_VALUES + i] = -1;
    const int active = atomic_load(&g_drawer_tab);
    for (int i = 0; i < OVM_TABS; i++) {
        int tab = pause_tab(i);
        if (tab < 0) continue;
        if (tab == active) state[PAUSE_TAB] = i;
        for (int row = 1; row < OVM_ROWS - 1; row++) {
            int item = ov_menu_item(tab, row);
            if (item < 0) continue;
            for (int index = 0; index < count; index++)
                if (pause_items[index] == item) state[PAUSE_VALUES + index] = pause_value(item);
        }
    }
    jintArray array = (*env)->NewIntArray(env, PAUSE_VALUES + count);
    if (array) (*env)->SetIntArrayRegion(env, array, 0, PAUSE_VALUES + count, state);
    return array;
}

// Installed drawers expect exactly 34 action slots on a host-only update.
JNIEXPORT jintArray JNICALL Java_org_nx2a_PauseMenu_readState(JNIEnv *env, jobject self) {
    (void)self;
    return pause_read_state(env, 34);
}

JNIEXPORT jintArray JNICALL Java_org_nx2a_PauseMenu_readStateV2(JNIEnv *env, jobject self) {
    (void)self;
    return pause_read_state(env, PAUSE_ITEM_COUNT);
}

// Old drawers keep seeing a boolean Docked value. New drawers can query all three modes.
JNIEXPORT jint JNICALL Java_org_nx2a_PauseMenu_sceneMode(JNIEnv *env, jobject self) {
    (void)env; (void)self;
    return dm_render_modes() == 3 ? dm_render_mode() : -1;
}

// Kept separate from readState so installed drawers still see their original LSFG switch.
JNIEXPORT jint JNICALL Java_org_nx2a_PauseMenu_framegenOptions(JNIEnv *env, jobject self) {
    (void)env; (void)self;
    // Bit 6 identifies the two RIFE choices even when neither model is available.
    return (1 << 6) | (dm_framegen_modes() << 2) | dm_framegen_backend();
}

// Installed drawers keep their three legacy indices. New drawers send the actual
// output rate so a delayed tap cannot pick a different tier after a backend change.
JNIEXPORT jintArray JNICALL Java_org_nx2a_PauseMenu_fpsOptions(JNIEnv *env, jobject self) {
    (void)self;
    if (!dm_fps_review_mask()) return NULL;
    jint data[2 + FPS_RATE_COUNT];
    data[0] = dm_framegen_target();
    data[1] = dm_framegen_enabled() ? 2 : 1;
    int n = 2 + ov_fps_list(data + 2);
    jintArray out = (*env)->NewIntArray(env, n);
    if (out) (*env)->SetIntArrayRegion(env, out, 0, n, data);
    return out;
}

JNIEXPORT jstring JNICALL Java_org_nx2a_PauseMenu_exportName(JNIEnv *env, jobject self) {
    (void)self;
    char name[96];
    dm_save_note(name, sizeof name);
    return (*env)->NewStringUTF(env, name);
}

// Older installed drawers still call this for the frame generation label. NULL selects their built-in label.
JNIEXPORT jstring JNICALL Java_org_nx2a_PauseMenu_renderLabel(JNIEnv *env, jobject self, jint item) {
    (void)self;
    (void)item;
    (void)env;
    return NULL;
}

JNIEXPORT void JNICALL Java_org_nx2a_PauseMenu_send(JNIEnv *env, jobject self, jint item, jint value) {
    (void)env;
    (void)self;
    ALooper *looper = atomic_load(&g_ilooper);
    if (!looper || !atomic_load(&g_pause_menu_method)) return;
    pause_action *action = malloc(sizeof *action);
    if (!action) return;
    *action = (pause_action){item, value, NULL};
    pthread_mutex_lock(&g_pause_actions_mu);
    if (g_pause_tail) g_pause_tail->next = action;
    else g_pause_head = action;
    g_pause_tail = action;
    pthread_mutex_unlock(&g_pause_actions_mu);
    ALooper_wake(looper);
}

static void pause_apply(int index, int value) {
    if (pause_mode() != PAUSE_MAIN) return;
    if (index == PAUSE_FALLBACK) {
        atomic_store(&g_pause_menu_method, NULL);
        atomic_store(&g_menu, MENU_LEGACY);
        dm_overlay_redraw();
        return;
    }
    if (dm_checkpoint_state() == DM_CHECKPOINT_SAVING) return;
    const int item = pause_item(index);
    if (item < 0) return;
    if (item == OVM_RESUME || (item == OVM_CHECKPOINT && dm_checkpoint_state() != DM_CHECKPOINT_DISABLED)) {
        menu_do(item);
        return;
    }
    if (item == OVM_TAB) {
        int tab = pause_tab(value);
        if (tab >= 0 && atomic_exchange(&g_drawer_tab, tab) != tab) {
            dm_haptics_android_tap();
            dm_overlay_redraw();
        }
        return;
    }
    const int tab = atomic_load(&g_drawer_tab);
    for (int row = 1; row < OVM_ROWS - 1; row++) {
        if (item != ov_menu_item(tab, row)) continue;
        if (item == OVM_FRAMEGEN && value >= 1 && value <= FG_MODE_COUNT) { menu_set_backend(value - 1); return; }
        if (pause_value(item) < 0) continue;
        switch (item) {
        case OVM_FRAMEGEN: menu_set_backend(dm_framegen_backend() == FG_LSFG ? FG_OFF : FG_LSFG); break;
        case OVM_OPACITY: menu_opacity(value); settings_save(); break;
        case OVM_SHARP: menu_sharp(value); settings_save(); break;
        case OVM_MODE: menu_mode(value); break;
        case OVM_DISPLAY: menu_display(value); break;
        case OVM_FG_TARGET:
            if (!dm_fps_review_mask()) menu_set_fg_choice(value);
            else {
                int hz = value;
                if (value >= 0 && value <= 2)
                    hz = fps_output_goal(dm_fps_review_mask(), dm_framegen_enabled(), value == 0 ? 60 : value == 1 ? 90 : 0);
                int choice = ov_fps_choice(hz);
                if (ov_fps_limit(choice) == hz) menu_set_fg_choice(choice);
            }
            break;
        default: menu_do(item); break;
        }
        return;
    }
}

static void pause_actions_drain(void) {
    pthread_mutex_lock(&g_pause_actions_mu);
    pause_action *action = g_pause_head;
    g_pause_head = g_pause_tail = NULL;
    pthread_mutex_unlock(&g_pause_actions_mu);
    while (action) {
        pause_action *next = action->next;
        pause_apply(action->item, action->value);
        free(action);
        action = next;
    }
}

static void pause_open_drawer(void) {
    if (menu_open_as(-1, MENU_DRAWER))
        menu_java(atomic_load(&g_pause_menu_method), "Android pause drawer");
}

enum { PAUSE_EDGE_POINTER = -1 };
static float pause_swipe_dp(void) {
    return g_dpi > 0 && g_dpi < 0xfffe ? g_dpi / 160.0f : 1.0f;
}
static int pause_swipe_at(float x) {
    return atomic_load(&g_running) && atomic_load(&g_immersive) &&
           atomic_load(&g_pause_menu_method) && x <= 18 * pause_swipe_dp();
}
// Android disables edge Back with the immersive navigation bar hidden. The
// menu strip takes priority over floating half-screen sticks. Unclaimed game
// touches still reach the game while the swipe is being recognized.
static int pause_swipe(AInputEvent *e, int act, int pause_edge) {
    enum { IDLE, TRACKING, CLAIMED };
    static int phase;
    static int64_t started;
    if (act == AMOTION_EVENT_ACTION_DOWN) {
        phase = pause_edge ? TRACKING : IDLE;
        if (pause_edge) started = AMotionEvent_getEventTime(e);
        return 0;
    }
    if (phase == CLAIMED) {
        if (act == AMOTION_EVENT_ACTION_UP || act == AMOTION_EVENT_ACTION_CANCEL) phase = IDLE;
        return 1;
    }
    if (phase != TRACKING) return 0;
    if ((act != AMOTION_EVENT_ACTION_MOVE && act != AMOTION_EVENT_ACTION_UP) ||
        AMotionEvent_getPointerCount(e) != 1 || AMotionEvent_getEventTime(e) - started > 500000000) {
        phase = IDLE;
        return 0;
    }
    const int id = AMotionEvent_getPointerId(e, 0) & 31;
    const float dx = AMotionEvent_getX(e, 0) - g_ptr_origin[id][0];
    const float dy = fabsf(AMotionEvent_getY(e, 0) - g_ptr_origin[id][1]);
    const float dp = pause_swipe_dp();
    if (dx >= 56 * dp && dx >= 2 * dy) {
        phase = act == AMOTION_EVENT_ACTION_UP ? IDLE : CLAIMED;
        pause_open_drawer();
        return 1;
    }
    if (act == AMOTION_EVENT_ACTION_UP || dx < -12 * dp || (dy >= 18 * dp && dy > dx))
        phase = IDLE;
    return 0;
}
