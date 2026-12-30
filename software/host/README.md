# JumperFree Host

JumperFree Host 是可安装的 Python 包 `jumperfree` 里的 stdio MCP 服务 `jumperfree-mcp`。
Agent 在一次对话开始时拉起它，对话期间它保持运行，对话结束就退出。Claude Code、Cursor、
Codex 共用这一个程序。

- 安装与注册：[`docs/agent/install.md`](../../docs/agent/install.md)
- 工具、会话生命周期、分层：[`docs/agent/tools.md`](../../docs/agent/tools.md)
- Agent 行为规则：[`src/jumperfree/agent/SKILL.md`](src/jumperfree/agent/SKILL.md)

需要器件录入、波形展示和本地核对时，使用 [Studio](../studio/README.md) 随附的 MCP。它直接复用本目录的 Host。Mini 的信号连接需要在 Studio 中单独核对，器件卡和对话不能代替授权。

## 从源码运行

在本目录用 Python 3.11 或更新版本运行以下命令。

```sh
python -m pip install -e .
jumperfree-mcp --help
python -m unittest discover -s tests -t .
```

`src/jumperfree/` 包含 Agent 接口、板型配置、路由、会话控制和设备通信。`tests/` 为软件测试，协议用例读取仓库中的共享向量。`hil/` 下的脚本会使用实际设备，独立于单元测试执行。

环境变量 `JF_CONTROLLER` 指向已编译的本地控制器测试程序时，测试还会运行 Mini 会话与安全回归。未设置时会跳过该组测试。
