// The Compose dialog owns the main menu's input. Apply its commands on the native
// input looper, alongside touch, controllers and the existing native submenu actions.
enum { PAUSE_CLOSED, PAUSE_MAIN, PAUSE_CHILD };
enum { PAUSE_ADAPTER_TAB = 4, PAUSE_FALLBACK = -1 };
enum { PAUSE_MODE, PAUSE_TAB, PAUSE_CHECKPOINT, PAUSE_EXPORT, PAUSE_VALUES };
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
#ifdef DM_RENDER_ADAPTER
    case PAUSE_ADAPTER_TAB: return OV_TAB_ADAPTER;
#endif
    default: return -1;
    }
}

static int pause_mode(void) {
    if (!atomic_load(&g_pause_menu_method) || !atomic_load(&g_menu)) return PAUSE_CLOSED;
    return dm_menu_draw_state() < 0 ? PAUSE_MAIN : PAUSE_CHILD;
}

static int pause_value(int item) {
    int fps = atomic_load(&g_fps_opts);
    switch (item) {
    case OVM_OVERLAY: return atomic_load(&g_set_overlay);
    case OVM_TOUCH: return dm_touch_passthrough();
    case OVM_OPACITY: return atomic_load(&g_set_opacity);
    case OVM_RUMBLE: return atomic_load(&g_set_rumble);
    case OVM_FPS: return atomic_load(&g_set_fps);
    case OVM_MODE: return dm_opmode() != 0;
    case OVM_PAD: return pad_labels();
    case OVM_FRAMEGEN: return vk_lsfg_available() ? dm_framegen_enabled() : -1;
    case OVM_FG_TARGET: return vk_lsfg_available() ? dm_framegen_target() == 0 : -1;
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
#ifdef DM_RENDER_ADAPTER
    case OVM_ADAPTER: return dm_render_option(0);
    case OVM_ADAPTER_FAST: return dm_render_option(1);
#endif
    default: return 0;
    }
}

JNIEXPORT jintArray JNICALL Java_org_nx2a_PauseMenu_readState(JNIEnv *env, jobject self) {
    (void)self;
    jint state[PAUSE_VALUES + OVM_N];
    state[PAUSE_MODE] = pause_mode();
    state[PAUSE_CHECKPOINT] = dm_checkpoint_state();
    state[PAUSE_EXPORT] = atomic_load(&g_sv_st);
    state[PAUSE_TAB] = 0;
    for (int i = 0; i < OVM_N; i++) state[PAUSE_VALUES + i] = -1;
    const int active = atomic_load(&g_menu_tab);
    for (int i = 0; i <= PAUSE_ADAPTER_TAB; i++) {
        int tab = pause_tab(i);
        if (tab < 0) continue;
        if (tab == active) state[PAUSE_TAB] = i;
        for (int row = 1; row < OVM_ROWS - 1; row++) {
            int item = ov_menu_item(tab, row);
            if (item >= 0) state[PAUSE_VALUES + item] = pause_value(item);
        }
    }
    jintArray array = (*env)->NewIntArray(env, sizeof state / sizeof *state);
    if (array) (*env)->SetIntArrayRegion(env, array, 0, sizeof state / sizeof *state, state);
    return array;
}

JNIEXPORT jstring JNICALL Java_org_nx2a_PauseMenu_exportName(JNIEnv *env, jobject self) {
    (void)self;
    char name[96];
    dm_save_note(name, sizeof name);
    return (*env)->NewStringUTF(env, name);
}

JNIEXPORT jstring JNICALL Java_org_nx2a_PauseMenu_renderLabel(JNIEnv *env, jobject self, jint item) {
    (void)self;
#ifdef DM_RENDER_ADAPTER
    if (item == OVM_ADAPTER || item == OVM_ADAPTER_FAST || item == OVM_FRAMEGEN) {
        const char *label = dm_render_label(item == OVM_ADAPTER ? 0 : item == OVM_ADAPTER_FAST ? 1 : -2, dm_ui_zh());
        if (label) return (*env)->NewStringUTF(env, label);
    }
#else
    (void)item;
    (void)env;
#endif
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

static void pause_apply(int item, int value) {
    if (pause_mode() != PAUSE_MAIN) return;
    if (item == PAUSE_FALLBACK) {
        atomic_store(&g_pause_menu_method, NULL);
        dm_overlay_redraw();
        return;
    }
    if (dm_checkpoint_state() == DM_CHECKPOINT_SAVING) return;
    if (item == OVM_RESUME || (item == OVM_CHECKPOINT && dm_checkpoint_state() != DM_CHECKPOINT_DISABLED)) {
        menu_do(item);
        return;
    }
    if (item == OVM_TAB) {
        int tab = pause_tab(value);
        if (tab >= 0) menu_tab(tab);
        return;
    }
    const int tab = atomic_load(&g_menu_tab);
    for (int row = 1; row < OVM_ROWS - 1; row++) {
        if (item != ov_menu_item(tab, row) || item < 0 || pause_value(item) < 0) continue;
        switch (item) {
        case OVM_OPACITY: menu_opacity(value); settings_save(); break;
        case OVM_SHARP: menu_sharp(value); settings_save(); break;
        case OVM_DISPLAY: menu_display(value); break;
        case OVM_FG_TARGET: if (value == 0 || value == 1) menu_set_fg_choice(value); break;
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
