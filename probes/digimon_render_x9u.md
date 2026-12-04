# 数码宝贝黑背景与界面叠影：X9U 驱动对照

2026-12-04，OPPO PMA110（X9U，SM8850 / Adreno 840，Android 17/API 37），
游戏 1.2.2（v262144），正式宿主 `7e2b1be`。APK、模块身份及两条 SDK 补丁
沿用 [SDK 验证记录](digimon_sdk_x9u.md)，本轮没有替换 APK 或修改原生代码。

## 历史提交核对

- `3f9685e074980c1de9d1721dd28f725f7edf89c5`：从 MVGL 与 main 提取 202 个
  嵌入式 NVN 着色器，其中 143 个曾缺失。该提交已在当前历史中。
- `f7dccd1cc7958be9bb3730f631ee5688b5ae1376`：数码宝贝 Android 配置采用
  Turnip，并记录 Poco F5 上的实测；该提交也已包含。
- 手机 `shaders.dmsv` 为 v2，19,932 项，与当前 `shader_map.tsv` 的键集合完全
  一致，202 个 main 嵌入式键全部存在。SHA-256：
  `2810f6c04dc8a01c84fad08e1ffbb570eec6ae8b3ea81c24c495e42a3046a613`。

因此本轮无需重做历史着色器提取修复。

## 现场对照与处理

`env.txt` 虽指定 `libvulkan_freedreno.so`，但游戏菜单实际选中了“系统驱动”。
`GameDriver.forLaunch()` 的玩家选择覆盖安装包默认值；包内存在 Turnip 库不能证明
运行时使用了它。此前 SDK 补丁测试日志同样记录为 Qualcomm 系统驱动。

| 对照 | 实际加载驱动 | 观察 |
|---|---|---|
| 原设置，正常启动读取存档 | Qualcomm，id 8，512.842.53，Vulkan 1.4.295 | 铁路废线背景黑色，菜单叠影 |
| 同一运行关闭插帧 | 同上 | 背景仍黑；随后恢复原插帧设置 |
| 选择“安装包默认驱动”，完全退出后重开 | Turnip，id 18，Mesa 27.0.0-devel (git-2648b2059f)，26.99.99，Vulkan 1.4.367 | 场景背景恢复，Digivice 菜单无此前叠影；用户也确认正常 |

保留“安装包默认驱动”选择。本次定位到该系统驱动组合下的渲染兼容问题，尚未
缩小到具体 Vulkan 调用或着色器指令。不将结论推广到所有高通驱动或其他游戏。
没有重测战斗、播片、检查点冷恢复或长期稳定性，也未改变旧检查点兼容性结论。

## 数据与证据

通过正式存档导出接口备份；测试前后五个存档文件 SHA-256 全部相同，没有导入或
回滚进度。本轮未保存、删除或恢复检查点。插帧保持开启、目标 60；设置写回仅移除
已不在当前注册表中的旧 `gsr2_input`、`gsr2_percent`、`gsr2_output` 三行，其余
`settings.txt` 内容一致。取证完成后停止游戏并确认 `pidof` 无进程。

本机证据（不纳入 Git）：`dist/verification/digimon-render-20261204/`。

- `system-driver.log`、`driver-selection.png`：原实际驱动与菜单选择。
- `framegen-off-stable.png`：关闭插帧的对照。
- `default-field.log`、`default-current.png`、`default-menu.png`：Turnip 实际加载及场景、菜单。
- `original/saves/20261204-200359/`、`final/saves/20261204-200632/`、
  `save-comparison.json`：前后五个存档文件核对。

本轮仓库改动只有验证文档；未重建 APK 或运行代码测试。
