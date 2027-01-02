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

小板与屏幕组合的本地采集接口见 [instrument.py](bridge/instrument.py)。采集进程使用同一台 Windows 电脑、同一账户和本项目的 Host / Studio Python 环境。该接口没有 MCP 入口，不启动驱动程序。只有独立采集端完成接入后才能提供自动核对。

- 操作者在本机 Studio 数据目录的 `fixture/reference.json` 中预先登记核实过的程序摘要、字节数和目标标识，即 `sha256`、`match_bytes`、`identity`，启用双向测量时另指定 `protocol` 为 `paired-readback-1`。参考应独立于本次被测数据。旧参考仍按原格式校验。
- 使用当前 `check_placement` 返回的 `first` 和 `challenge`。受信任的本机采集进程调用 `instrument.collect`，提供三个实时读取函数。它们分别读取目标程序和引脚状态、读取指定位置的有符号毫伏值、独立核对共地、外供及上拉。不得借用当前由 Host 占用的控制端口。缺少独立条件时返回 `None`，确实不符时返回 `False`。程序和端口快照必须来自目标，不推断屏幕接触。
- 支持独立夹具时，另在参考中登记 `meter_id`，由本机采集端调用 `instrument.collect_fixture(first, challenge, read_target=target, meter=stream)`。只传入已核实且已打开的专用夹具流，读写均设正超时且不超过 1 秒。仅实现本项目定义的 `independent-fixture-1` 读数协议，未适配通用万用表。协议不提供设备身份认证，采集进程负责确认仪表、探头映射和测量方法。
- 每次一行 ASCII JSON，夹具必须在请求后实测，原样返回请求的全部字段并增加 `value`。五个供电位置按正反顺序各读一次，单位 `mV` 为有符号整数。中间读取 `common_reference`、`external_3v3` 和屏幕两个信号各自的 `pullup_3v3/<Clip>`，单位 `verified` 为布尔值。不能核实时返回 `null`，明确不符返回 `false`。禁用历史缓存、目标参考电压和矩阵读数。未接入夹具时沿用原有缺项流程，不注册虚构仪表。

- 同一挑战只接收一次新采集。每个方向的五处测量分别检验，任意一侧越界即阻断。先后两次程序与引脚状态都必须合格。完成后再查询 `check_placement`，按本轮情况核对。没有采集端时保留缺项，不使用历史结果代填。采集不能批准接线。
- 可用 `python tests/replay_acceptance.py <记录目录>` 离线复核对应的双路采样、两轮台架读数与释放记录。该命令不会写入参考或当前实验。

验收时可为独立 Studio 和配套 MCP 进程同时设置 `JF_STUDIO_AUDIT=1`。用 `JF_STUDIO_AUDIT_DIR` 指定隔离输出目录，默认 `%LOCALAPPDATA%/JumperFree/Studio/acceptance`。日志默认关闭，不记录输入内容、票据、原始帧或完整设备标识。

- 本窗日志按 UTC 和进程内审核序号分组。区分 mouse、keyboard、pointer、program、系统焦点和状态。间接激活标为 indirect，可能来自辅助技术。操作系统注入与真实用户输入无法仅凭网页事件可靠区分。
- MCP 的 `mcp-*.jsonl` 记录单调纳秒、UTC 纳秒、临时会话编号和请求序号。按事件区分通知入队、发送、设备锁、CAP、READ 页、CRC、保存、停止、END 和回读。发送成功只表明写入管道。审计写盘与采集分离，磁盘不可用或队列溢出时可能缺事件，证据缺失请单独标注。
- 本次会话保存的波形请用 `capture_id` 打开。外部历史记录用 `show_waveform` 的 `data.origin="archive"` 和原始 ISO 时间 `data.time`。示例使用 `data.origin="example"`。未标来源的外部数组只标为助手提供。图表中的波动是当前窗口的峰峰值，不表示总线已通信。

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
