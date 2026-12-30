# JumperFree Studio

Studio 是 Windows 上的 Mini 辅助应用。对话留在 Codex、Claude Code 或 Cursor。Studio 负责首次设置、灯光和器件库。Agent 可以按需打开录入、插接核对或波形小窗。

- [快速上手](使用说明.txt)
- [配套 MCP 的 Agent 指南](SKILL.md)
- [共享 Host 源码](../host/)

## 从源码构建

在 Windows x64 上使用 PowerShell 7、Python 3.12、Node.js 和 .NET Framework 4.8。运行时需要 Edge WebView2。连接 Mini 时需要 CH342 驱动。

从仓库根目录执行下列命令。示例使用 NuGet CLI 获取 WebView2 SDK。已有该 SDK 时可以直接传入解压目录。每次构建使用一个新的输出目录。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install pyserial==3.5 "pyinstaller>=6.3,<7"
nuget install Microsoft.Web.WebView2 -Version 1.0.2903.40 -ExcludeVersion -OutputDirectory build\sdk -NonInteractive
.\software\studio\build.ps1 -Python .\.venv\Scripts\python.exe -WebViewSDK .\build\sdk\Microsoft.Web.WebView2 -OutputDir .\dist\studio
```

脚本检查 JavaScript、运行离线测试，再生成便携目录 `JumperFree Studio`、压缩包 `Studio.zip` 和当前用户安装程序 `JumperFree Studio Setup.exe`。开发构建未签名。运行便携版前应完整解压。安装程序本身不会改动 Agent 配置。

| 目录 | 用途 |
| --- | --- |
| [windows/](windows/) | 窗口、WebView2 宿主、单实例通信和安装程序 |
| [bridge/](bridge/) | Studio 随附的 MCP 入口、本地消息、设备适配和数据存储 |
| [ui/](ui/) | 设备页、灯光、器件卡和 Agent 小窗 |
| [ui/vendor/](ui/vendor/) | uPlot、Inter 和对应许可 |
| [tests/](tests/) | 不依赖实板的交互与软件测试 |

## 首次使用

在空板上完成环境检查和设备识别，再选择要接入的 Agent。确认配置后重新打开所选客户端，在新对话中使用 Studio 提供的首次亮灯提示。可从设置重新进入引导。

同步灯光后，支持保存的 Mini 会在下次通电时播放。停止同步只结束本次播放。取消开机灯光时选择「熄灯」并同步。

器件卡、偏好、最近 20 次采集和 WebView 数据存放在 `%LOCALAPPDATA%\JumperFree\Studio`。开发试填请用独立的临时用户数据目录。

## 由 Agent 唤起视图

主窗口和 Agent 小窗默认都在鼠标所在屏幕的可用区域居中。手动启动时主窗口为 1140 × 790，Agent 首次展示时小窗为 700 × 540。尺寸随系统缩放，避开任务栏。连续展示和更新保留手动拖动后的位置。小窗保留放大和关闭两个按钮，关闭或按 Esc 可以退出当前视图。录入时 Esc 优先收起菜单或预览。

- Windows 当前登录会话只开一个窗口。MCP 通过同目录应用的固定入口和受限命名管道投递数据，收到页面回执才返回 view_id。冷启动只加载视图，不启动硬件桥。已打开时临时复用原窗口，关闭后恢复原页面、位置和窗口状态。手动关闭或换会话后，旧的更新和关闭请求失效。展示失败不会重试硬件操作。
- show_board 默认显示本会话最近成功的指引，跟随新的灯光回执。引脚、预览、已执行记录分开显示。只看位置用 source=layout，focus 传 Clip 列表。板图不证明插孔占用或电气导通。
- capture_signals 保存成功会返回 capture_id。list_captures 列出最近 20 条本地记录。show_waveform 接受单个 capture_id，或来源明确的 data，包括 mode、nodes、hz 和按节点排列的 channels，模拟量以 mV 表示，逻辑值为 0 或 1。回放不重新采集。图表采用随包分发的 uPlot，许可见 licenses/uPlot.txt。
- update_view 和 close_view 需要原 view_id。波形可设置 focus、window 和 annotations。区间用从 0 开始且包含两端的 start_sample、end_sample，标注另含 label。reset=true 恢复全段，annotations=[] 清空标注。关闭视图不会执行接线或灯光操作。

## 批量补齐器件资料

先查 `list_module_cards` 和 `get_state`。只对缺少的信息打开一张临时卡。示例请求使用 `request_input`。

```json
{"template":"parts","items":[{"item_id":"display","name":"四针显示屏","model":{"kind":"oled","rows":1,"cols":4},"need":["variant","pins"]}]}
```

- 在同一会话用 `get_input_result(request_id, wait_ms=1500)` 取回结果。有设备连接时立即返回。避免连续轮询。一次只保留一批，等待上限 15 分钟，最多保留最近 32 份结果。
- 同一个人卡可通过 `candidate_ids` 供多个独立的 `item_id` 选用。用 `list_module_cards(card_id=...)` 回读。旧卡只展示已有顺序。新卡按正面参考位置保留重复名称、空槽和 NC。
- 仅对已插器件请求 `placement`。定位脚、孔和方向仅留在当前会话。候选映射要求已知 2.54 mm 脚距、明确的排距和无遮挡。每排超过 12 针只录入资料。无法核实的字段见 `unresolved`。
- 所有文字仅作资料。完成录入不点灯、不接线、不赋予运行许可。移动前执行原有布局变更和释放流程，操作前仍须独立核对。

## 离线验收

以下命令在仓库根目录执行。PowerShell 会话中的 `PYTHONPATH` 同时指向共享 Host 和 Studio 桥接代码。

```powershell
$env:PYTHONPATH = "software\host\src;software\studio\bridge"
.\.venv\Scripts\python.exe -m unittest discover -s software\studio\tests -v
```

安装 Playwright 和 Edge 后，可用同一组界面测试分别检查源码与打包结果。

```powershell
npm install --no-save --no-package-lock playwright
node software/studio/tests/test_parts_ui.cjs
node software/studio/tests/test_parts_ui.cjs "dist/studio/JumperFree Studio"
```

离线测试覆盖设备响应格式、器件录入、取消、视图切换和回执校验。实板接线、电气状态和跨屏显示需要另行验证。
