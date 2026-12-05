# JumperFree Host（给本地 Agent 用）

JumperFree Host 是可安装的 Python 包 `jumperfree` 里的 stdio MCP 服务 `jumperfree-mcp`。
Agent 在一次对话开始时拉起它，对话期间它保持运行，对话结束就退出。Claude Code、Cursor、
Codex 共用这一个程序。

- 安装与注册：[`docs/agent/install.md`](../docs/agent/install.md)
- 工具、会话生命周期、分层：[`docs/agent/tools.md`](../docs/agent/tools.md)
- Agent 行为规则：[`python/src/jumperfree/agent/SKILL.md`](../python/src/jumperfree/agent/SKILL.md)

多条普通信号网用 `plan_circuit(guide=true)` 一次规划并亮灯，再用返回的计划 ID 执行。供电、地和服务通道
继续用 `plan_net_change` 单独处理。Agent 提交网名与 Clip，Host 计算路径，板上固件执行。
用 `scan_voltages` 一次读取多个 Clip。指给用户看具体引脚前先调用 `guide_pins` 或
`guide_leds`，然后按工具返回的颜色逐脚告诉用户引脚、Clip 和灯色。
