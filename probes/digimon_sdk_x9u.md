# 数码宝贝 SDK 两条补丁：X9U 正式包验证

2026-12-04，在 OPPO PMA110（X9U，SM8850，Android 17/API 37）验证
《数码宝贝物语 时空异客》1.2.2（v262144）。包名
`org.nx2a.t010062e01fe0c000`，Android 用户 0。

## 部署范围

沿用设备已安装的非 debuggable 正式 APK，宿主提交 `7e2b1be`；没有换测试包或重建宿主。
只将仓库 `sdk_patches.py` 中该 SDK Build ID 对应的两条补丁应用到已安装的重写镜像，
并更新 `sdk.cuts.tsv`。此操作是校验过的镜像增量，不是完整重新导出。
两处原始指令、Build ID 和重写 site/window 均检查匹配；文件仅两个指令字中的四个字节变化。

| 项目 | 身份/摘要 |
|---|---|
| main Build ID | `135c83cdea06aec2d858e1bc7d53d72f` |
| SDK Build ID | `c668ae02ea221e429677aa61d3dab7c6` |
| subsdk0 Build ID | `a870a783a09f57256d3630b73485398e` |
| APK SHA-256（前后相同） | `71845507371a0a5c50ad4fdbf7fdc74723933d288f2d9703eba5131f3e0d44de` |
| libdmhost.so SHA-256 | `e53668f23d33b21bce9aad2e127dc422d9a57993af28d57db6da0741baa2f3dd` |
| 包内 Turnip libvulkan_freedreno.so SHA-256（本轮未实际加载） | `398b838b5d0b82b46ba2a209f8c2bd47bf3245c1059d5eed950b1db342b5cb39` |
| SDK 补丁前 SHA-256 | `1b72036f9a47dcddd09903fd7409ba00fac6e1d08945fe8e118c84dcdcc3af41` |
| SDK 补丁后 SHA-256 | `df5f6060d3e38aa468c1f26b0e140502f785a35ca547310ca3d2f7ee97e73d08` |

`sdk+0x145d0c` 的 `mov w8,#0x3fe00000` 和 `sdk+0x145d78` 的
`mov w9,#0x3fe00000` 同时改为 `#0x3e00000`。这改变地址区域管理器节点区的虚拟地址
预留，不代表实测减少同等物理内存或提升帧率。沿用 `mem_reserve=0x940000000`、
`mem_alias=0x918000000` 和原有玩家设置（包括 docked 与 Lossless Scaling 插帧）。

历史 `x9u` 导出配置保留不变；新增 `x9u-sdk-cuts` 配置记录此组合。
实际部署的增量来源另存设备 `files/sdk-delta-20261204.json`，没有伪造完整导出凭据。

后续渲染排查核对了本轮日志：实际使用 Qualcomm 系统驱动（id 8，512.842.53），
玩家的“系统驱动”选择覆盖了包内 Turnip 默认值。上表库摘要仅表示安装内容。

## 分项实测

设备最初没有检查点：同签名临时备份 instrumentation 读取私有目录，仅有
`save`、`temp`、`save.work`，`runtime-checkpoint.current` 不存在；正式启动也没有恢复提示。
因此没有历史旧检查点样本可供验证。以下跨补丁测试使用本轮在未打补丁正式包中新建的基线。

| 验证 | 结果与证据 |
|---|---|
| 补丁前读取原手动存档 01 | 读取完成；铁路废线场景，0 小时 33 分；X 键打开 Digivice 菜单 |
| 补丁前基线捕获 | `baseline-capture.log`：`scene core result=0`，目录 `.runtime-survey-core.nZv3LA` |
| 同 SDK 基线冷恢复 | `baseline-restored.log`：33 个线程放行，`resumed playable field session`，恢复到保存的菜单 |
| 应用两条补丁后恢复同一基线 | **失败**：`cross-sdk-restore.log`：`scene module data refused: -22`，UI 显示无法恢复检查点 |
| 补丁后读取原存档 01 | 读取完成，进入同一场景，X 键打开菜单；`patched-field`、`patched-input` 画面与日志 |
| 补丁后新检查点捕获 | `patched-capture.log`：`scene core result=0`，目录 `.runtime-survey-core.0Ikdk0` |
| 新检查点冷恢复 | `patched-restored.log`：315/315 个图像条目恢复，`resumed playable field session`；持续出帧，B/方向键切换菜单状态 |
| 恢复后游戏内写档 | `patched-postrestore-save.log`：自动存档 `save commit #1` 成功；导出正常存档与检查点的 `trial-save.next` 五个文件相同 |
| 正常冷启动读取该写档 | 自动槽 00 时间变为 2026-12-04 19:51，选择后显示“读取完毕”；`postrestore-save-list.png`、`postrestore-save-read.png` |

SDK 镜像 CRC32 从 `012d2079` 变为 `6c388acd`。`checkpoint_modules.inc` 将原始镜像
CRC 纳入模块身份，并在恢复时比较身份；这解释了跨补丁拒绝，而同一镜像下的新快照可以恢复。
没有关闭校验或篡改旧检查点。**此验证不支持“补丁兼容旧检查点”的结论。**

补丁前已存在场景背景黑色和部分 UI 叠影；补丁后仍存在。存档解码、菜单输入和检查点
往返的成功不能证明画面正常或完整可玩。声音仅核对到 AudioOut 重建及持续回调日志，
没有人工听音验收；未验证战斗、播片、长期稳定性、物理内存收益或性能改善。

后续使用同一正式 APK 切回“安装包默认驱动”并冷启动，场景和菜单恢复正常；
见 [驱动对照记录](digimon_render_x9u.md)。此后续结果不扩大上述 SDK 检查点测试范围。

## 数据保护与最终状态

原 SDK、原存档与两份检查点均有本机备份。检查点分别校验 24 和 34 个文件 SHA-256。
原手动槽 01 的两个文件与 `system_data.bin` 在测试中未变；自动存档更新后，使用正式
存档导入接口恢复测试前的全部五个文件，再导出核对全部逐字节相同。

通过正式“删除检查点”入口移除本次测试槽，私有目录再次确认无检查点，恢复最初状态。
正式 APK 保持安装，SDK 两条补丁保留。除 SDK 镜像和 cuts 表外，所有模块、`env.txt`、
`settings.txt`、`nx2a-data.json` 的摘要与开始前一致。
移除临时备份 APK 及本次外部临时副本；游戏已 force-stop，`pidof` 确认无进程。

本机文件不纳入 Git：

- `dist/backups/digimon-sdk-20261204-original/`：原模块、原存档、补丁前基线检查点。
- `dist/backups/digimon-sdk-20261204-checkpoint-patched/`：新检查点及恢复后事务存档。
- `dist/verification/digimon-sdk-20261204/`：完整日志、截图、增量收据及最终存档核对记录。

配置测试 `test_export_presets.py` 五项通过；各模块补丁收据与 `x9u-sdk-cuts` 匹配。
此次没有原生源码变化，没有重新构建 APK，也没有执行完整游戏重新导出。
