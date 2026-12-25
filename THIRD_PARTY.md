# 组件和改动说明

本项目是独立的 Windows 辅助工具。项目名称用于说明兼容对象，OpenAI 没有为本项目签名或背书。

## OpenAI Codex

发行包中的命令行工具和专用引擎基于 [OpenAI Codex rust-v0.180.0](https://github.com/openai/codex/tree/cc8ab2ea5654c15673ca3095fee461c88429a0c3)。保留上游 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。上游组件适用其各自的许可条款。该许可文件随上游组件提供，本私有项目没有授予额外的公开分发权限。

| 发行包文件 | 来源与处理 |
| --- | --- |
| `bin/codex.exe`、`bin/codex-code-mode-host.exe`、`bin/codex-command-runner.exe`、`bin/codex-windows-sandbox-setup.exe` | 官方 npm 平台包 [@openai/codex@0.180.0-win32-x64](https://registry.npmjs.org/@openai/codex/-/codex-0.180.0-win32-x64.tgz) 中的原签名文件 |
| `bin/codex-exec-server.exe` | 同版官方 Windows x64 配套执行器，原签名文件。来自对应版本的 Windows 发布包 |
| `bin/codex-app-server.exe` | 本项目自行编译的修改版，未由 OpenAI 签名。它与上述可执行文件配套使用 |

专用引擎只修改了 `codex-rs/state/src/runtime/memories.rs` 内第一阶段启动时的候选筛选。相同的启动请求只允许指定的一条本地、未归档、未置顶用户聊天提前参与筛选。要求分组名称、分组 ID、聊天 ID、更新时间、入组时间和记录文件路径匹配。修改见 [queue.patch](https://github.com/luhang-dev/codex-memory-queue/blob/main/engine/queue.patch)。构建准备还将 `Cargo.lock` 的本地占位版本对齐到工作区版本，外部依赖不变。保留上游记忆的读取、提示词、提取、汇总与整合流程。

## Python

随包附带 [CPython 3.14.11 Windows x64 嵌入版](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip)。其许可和随附组件声明保存在发行包的 `runtime/LICENSE.txt`。程序只用标准库，不会替换系统 Python。

## 本地数据

助手不包含他人的 Codex 配置、令牌、会话、记忆或工作区。安装时通过当前 Windows 用户的 Codex 访问账号能力。使用范围和数据处理仍受本人账号与组织设置约束。
