package org.nx2a

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.tween
import androidx.compose.animation.slideInHorizontally
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.AbsoluteAlignment
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt
import org.nx2a.MenuItem.*

internal enum class MenuTheme(val english: String, val chinese: String) {
    SYSTEM("System", "跟随系统"), LIGHT("Light", "浅色"), DARK("Dark", "深色");
}

// Enum order matches the drawer's action table in pause_compose.inc.
internal enum class MenuItem(val english: String, val chinese: String, id: Int? = null) {
    OVERLAY("Show gamepad", "显示手柄"),
    OPACITY("Opacity", "透明度"),
    EDIT("Edit layout", "编辑布局"),
    RUMBLE("Rumble", "震动"),
    FPS("Show FPS", "显示帧率"),
    MODE("Mode", "模式"),
    EXPORT("Export save", "导出存档"),
    IMPORT("Import save", "导入存档"),
    PAD("Face buttons", "按键布局"),
    AUDIO("Audio output", "音频输出"),
    FRAMEGEN("Frame generation", "帧生成"),
    FG_TARGET("FPS limit", "帧率上限"),
    FG_IMPORT("Import Lossless.dll", "导入 Lossless.dll"),
    ROW_FPS("FPS row", "帧率行"),
    ROW_SOC("SOC row", "SoC 行"),
    ROW_BAT("BAT row", "电量行"),
    ROW_DRV("Driver row", "驱动行"),
    ROW_GRAPH("Graph row", "帧时图"),
    POS("Position", "位置"),
    COLOUR("Colour", "颜色"),
    OUTLINE("Outline", "描边"),
    SIZE("Size", "大小"),
    RESUME("Resume", "继续游戏"),
    TAB("", ""),
    CHECKPOINT("Save checkpoint", "保存检查点"),
    DRIVER("Vulkan driver", "Vulkan 驱动"),
    SR("Super resolution", "超级分辨率"),
    SHARP("Sharpness", "锐度"),
    ZONE("Stick area", "摇杆区域"),
    TOUCH("Touch input", "触控输入", 31),
    EXTERNAL_SIZE("External resolution", "外屏分辨率", 32),
    DISPLAY("Display", "画面", 33),
    MENU_BTN("Auto-hide menu button", "自动隐藏菜单按钮", 34);

    // Keep action IDs stable across host-only updates. Slots 29 and 30 are retired.
    val nativeId = id ?: ordinal
}

internal enum class MenuSection(val english: String, val chinese: String, val items: List<MenuItem>) {
    GAMEPAD("Gamepad", "手柄", listOf(OVERLAY, TOUCH, MENU_BTN, OPACITY, EDIT, ZONE, RUMBLE, PAD, AUDIO)),
    GAME("Game", "游戏", listOf(FPS, SR, SHARP, DISPLAY, MODE, EXPORT, IMPORT, FRAMEGEN, FG_TARGET, DRIVER, FG_IMPORT, EXTERNAL_SIZE)),
    COUNTER("Counter", "计数", listOf(ROW_FPS, ROW_SOC, ROW_BAT, ROW_DRV, ROW_GRAPH)),
    STYLE("Style", "样式", listOf(POS, COLOUR, OUTLINE, SIZE));
}

internal data class MenuSnapshot(
    val fpsOptions: List<Int> = emptyList(),
    val section: MenuSection = MenuSection.GAMEPAD,
    val checkpoint: Int = 0,
    val export: Int = 0,
    val values: List<Int> = emptyList(),
    val exportName: String = "",
    val supports1080p: Boolean = false,
) {
    operator fun get(item: MenuItem): Int = values.getOrElse(item.nativeId) { -1 }
    val saving get() = checkpoint == 2
}

private val LightColors = lightColorScheme(
    primary = Color(0xFF225E57), onPrimary = Color.White,
    secondaryContainer = Color(0xFFCFE9E2), onSecondaryContainer = Color(0xFF143B35),
    surface = Color(0xFFF7FAF8), onSurface = Color(0xFF172522),
    onSurfaceVariant = Color(0xFF43544F),
)
private val DarkColors = darkColorScheme(
    primary = Color(0xFF95D4C7), onPrimary = Color(0xFF003730),
    secondaryContainer = Color(0xFF254944), onSecondaryContainer = Color(0xFFCCEBE3),
    surface = Color(0xFF131C1A), onSurface = Color(0xFFE1EFEA),
    onSurfaceVariant = Color(0xFFACBFB8),
)

@Composable
internal fun PauseDrawer(
    model: MenuSnapshot,
    theme: MenuTheme,
    dark: Boolean,
    act: (MenuItem, Int) -> Unit,
    selectSection: (MenuSection) -> Unit,
    selectTheme: (MenuTheme) -> Unit,
) {
    val initialFocus = remember { FocusRequester() }
    val initialSection = remember { model.section }
    var revealed by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { revealed = true }
    LaunchedEffect(revealed, model.saving) {
        if (revealed && !model.saving) {
            withFrameNanos { }
            initialFocus.requestFocus()
        }
    }

    MaterialTheme(colorScheme = if (dark) DarkColors else LightColors) {
        BoxWithConstraints(Modifier.fillMaxSize()) {
            val drawerWidth = minOf(448.dp, maxWidth * 0.94f)
            Box(
                Modifier.fillMaxSize()
                    .background(Color.Black.copy(alpha = 0.48f))
                    .focusProperties { canFocus = false }
                    .clickable(
                        enabled = !model.saving,
                        onClickLabel = GameUi.tr("Resume", "继续游戏"),
                        onClick = { act(MenuItem.RESUME, 0) },
                    ),
            )
            AnimatedVisibility(
                visible = revealed,
                modifier = Modifier.align(AbsoluteAlignment.CenterLeft),
                enter = slideInHorizontally(animationSpec = tween(220)) { -it },
            ) {
                Surface(
                    modifier = Modifier.width(drawerWidth).fillMaxHeight(),
                    color = MaterialTheme.colorScheme.surface,
                    shadowElevation = 10.dp,
                ) {
                    Column(
                        Modifier.windowInsetsPadding(WindowInsets.safeDrawing)
                            .padding(horizontal = 20.dp),
                    ) {
                        Text(
                            GameUi.tr("Paused", "游戏暂停"),
                            style = MaterialTheme.typography.headlineSmall,
                            modifier = Modifier.padding(top = 12.dp, bottom = 4.dp),
                        )
                        Row(
                            Modifier.horizontalScroll(rememberScrollState()),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            MenuSection.entries.forEach { section ->
                                FilterChip(
                                    selected = model.section == section,
                                    enabled = !model.saving,
                                    onClick = { selectSection(section) },
                                    label = { Text(GameUi.tr(section.english, section.chinese)) },
                                    modifier = if (section == initialSection) Modifier.focusRequester(initialFocus) else Modifier,
                                )
                            }
                        }
                        HorizontalDivider()
                        key(model.section) {
                            Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(vertical = 4.dp)) {
                                if (model.section == MenuSection.STYLE) ThemeChoices(theme, !model.saving, selectTheme)
                                model.section.items.forEach { item ->
                                    val value = model[item]
                                    if (value >= 0) {
                                        val label = GameUi.tr(item.english, item.chinese)
                                        SettingRow(item, label, value, model, act)
                                    }
                                }
                            }
                        }
                        HorizontalDivider()
                        Row(
                            Modifier.fillMaxWidth().padding(vertical = 8.dp),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            if (model.checkpoint != 0) {
                                OutlinedButton(
                                    onClick = { act(MenuItem.CHECKPOINT, 0) },
                                    enabled = !model.saving,
                                ) {
                                    Text(if (model.saving) GameUi.tr("Saving…", "正在保存…")
                                    else GameUi.tr("Save checkpoint", "保存检查点"))
                                }
                            }
                            Spacer(Modifier.weight(1f))
                            Button(onClick = { act(MenuItem.RESUME, 0) }, enabled = !model.saving) {
                                Text(GameUi.tr("Resume", "继续游戏"))
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ThemeChoices(theme: MenuTheme, enabled: Boolean, select: (MenuTheme) -> Unit) {
    Text(GameUi.tr("Menu theme", "菜单主题"), style = MaterialTheme.typography.bodyLarge, modifier = Modifier.padding(top = 8.dp))
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        MenuTheme.entries.forEach { choice ->
            FilterChip(
                selected = theme == choice,
                enabled = enabled,
                onClick = { select(choice) },
                label = { Text(GameUi.tr(choice.english, choice.chinese)) },
            )
        }
    }
    HorizontalDivider()
}

@Composable
private fun SettingRow(
    item: MenuItem,
    label: String,
    value: Int,
    model: MenuSnapshot,
    act: (MenuItem, Int) -> Unit,
) {
    val enabled = !model.saving && (item != MenuItem.EXPORT || model.export != 1)
    val choice = choiceLabels(item, model.supports1080p)
    when (item) {
        MenuItem.FG_TARGET -> {
            val options = model.fpsOptions
            val rates = options.drop(2)
            val hz = options.firstOrNull()
            val index = if (rates.isEmpty()) value else rates.indexOf(hz)
            val count = rates.size.takeIf { it > 0 } ?: choice.size
            val text = when {
                hz == null -> choice.getOrNull(index)
                options.getOrNull(1) == 2 -> "${hz / 2} → $hz FPS"
                else -> "$hz FPS"
            }
            MenuRow(label, text, Modifier.clickable(enabled = enabled && count > 1, role = Role.Button) {
                val next = (index + 1) % count
                act(item, rates.getOrNull(next) ?: next)
            })
        }
        MenuItem.FRAMEGEN -> {
            Column(Modifier.fillMaxWidth()) {
                Text(label, style = MaterialTheme.typography.bodyLarge)
                val npuModes = if (value and (1 shl 6) != 0) listOf("RIFE Ultra Fast", "RIFE Quality") else listOf("NPU 2×")
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    (listOf(GameUi.tr("Off", "关闭"), "LSFG 2×") + npuModes).forEachIndexed { mode, text ->
                        val selected = (value and 3) == mode
                        FilterChip(selected = selected, enabled = enabled && (value and (4 shl mode)) != 0,
                            onClick = { if (!selected) act(item, mode + 1) }, label = { Text(text) })
                    }
                }
            }
        }
        MenuItem.OPACITY, MenuItem.SHARP -> {
            val opacity = item == MenuItem.OPACITY
            val range = if (opacity) 20f..80f else 0f..100f
            var position by remember(value) { mutableFloatStateOf(value.toFloat()) }
            Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text(label, style = MaterialTheme.typography.bodyLarge)
                    Text("${position.roundToInt()}%")
                }
                Slider(
                    value = position,
                    onValueChange = { position = it },
                    onValueChangeFinished = { act(item, position.roundToInt()) },
                    enabled = enabled,
                    valueRange = range,
                    steps = if (opacity) 11 else 3,
                )
            }
        }
        MenuItem.OVERLAY, MenuItem.TOUCH, MenuItem.MENU_BTN, MenuItem.RUMBLE, MenuItem.FPS, MenuItem.SR,
        MenuItem.ROW_FPS, MenuItem.ROW_SOC, MenuItem.ROW_BAT,
        MenuItem.ROW_DRV, MenuItem.ROW_GRAPH -> {
            val checked = value != 0
            MenuRow(
                label, null,
                interaction = Modifier.toggleable(checked, enabled, Role.Switch) { act(item, 0) },
            ) { Switch(checked = checked, onCheckedChange = null, enabled = enabled) }
        }
        else -> {
            val summary = when (item) {
                MenuItem.EXPORT -> when (model.export) {
                    1 -> GameUi.tr("Exporting…", "正在导出…")
                    2 -> model.exportName
                    3 -> GameUi.tr("No save yet", "还没有存档")
                    4 -> GameUi.tr("Export failed", "导出失败")
                    else -> null
                }
                else -> choice.getOrNull(value)
            }
            MenuRow(label, summary, Modifier.clickable(enabled = enabled, role = Role.Button) {
                act(item, if (choice.isEmpty()) 0 else (value + 1) % choice.size)
            })
        }
    }
}

@Composable
private fun MenuRow(label: String, summary: String?, interaction: Modifier, end: @Composable () -> Unit = {}) {
    var focused by remember { mutableStateOf(false) }
    val background = if (focused) MaterialTheme.colorScheme.secondaryContainer else Color.Transparent
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp)
            .background(background, MaterialTheme.shapes.small)
            .onFocusChanged { focused = it.isFocused }
            .then(interaction)
            .padding(horizontal = 8.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(label, style = MaterialTheme.typography.bodyLarge)
            if (summary != null) Text(summary, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        end()
    }
}

private fun choiceLabels(item: MenuItem, supports1080p: Boolean): List<String> {
    fun localized(english: List<String>, chinese: List<String>) = english.zip(chinese, GameUi::tr)
    return when (item) {
        MenuItem.MODE -> if (supports1080p)
            localized(listOf("Handheld", "Docked", "1080p scene"), listOf("掌机", "底座", "场景 1080p"))
        else localized(listOf("Handheld", "Docked"), listOf("掌机", "底座"))
        MenuItem.PAD -> localized(listOf("Position", "Label"), listOf("位置", "标签"))
        MenuItem.ZONE -> localized(listOf("Circle", "Half screen"), listOf("圆圈", "半屏"))
        MenuItem.DISPLAY -> localized(listOf("Fit", "Fill", "Stretch"), listOf("适应", "填充", "拉伸"))
        MenuItem.FG_TARGET -> listOf("60 FPS", "90 FPS", GameUi.tr("No limit", "不限"))
        MenuItem.POS -> localized(listOf("Top left", "Top right", "Bottom left", "Bottom right", "Top row"),
            listOf("左上", "右上", "左下", "右下", "顶部横排"))
        MenuItem.COLOUR -> localized(listOf("White", "Yellow", "Green", "Cyan", "Magenta"),
            listOf("白色", "黄色", "绿色", "青色", "洋红"))
        MenuItem.OUTLINE -> localized(listOf("Box", "None", "Thin", "Medium", "Thick"),
            listOf("黑底", "无", "细边", "中边", "粗边"))
        MenuItem.SIZE -> localized(listOf("Small", "Normal", "Large", "Extra large"), listOf("小", "标准", "大", "特大"))
        else -> emptyList()
    }
}
