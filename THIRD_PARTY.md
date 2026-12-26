# 组件和改动说明

本项目是独立的 Windows 辅助工具。项目名称用于说明兼容对象，OpenAI 没有为本项目签名或背书。

## OpenAI Codex

发行包中的命令行工具和专用引擎基于 [OpenAI Codex rust-v0.180.0](https://github.com/openai/codex/tree/cc8ab2ea5654c15673ca3095fee461c88429a0c3)。保留上游 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。上游组件适用其各自的许可条款。本项目的原创部分也采用 Apache License 2.0。第三方依赖保留各自的许可与版权声明。

| 发行包文件 | 来源与处理 |
| --- | --- |
| `bin/codex.exe`、`bin/codex-code-mode-host.exe`、`bin/codex-command-runner.exe`、`bin/codex-windows-sandbox-setup.exe` | 官方 npm 平台包 [@openai/codex@0.180.0-win32-x64](https://registry.npmjs.org/@openai/codex/-/codex-0.180.0-win32-x64.tgz) 中的原签名文件 |
| `bin/codex-exec-server.exe` | 同版官方 Windows x64 配套执行器，原签名文件。来自对应版本的 Windows 发布包 |
| `bin/codex-app-server.exe` | 本项目自行编译的修改版，未由 OpenAI 签名。它与上述可执行文件配套使用 |

**修改声明**　相对上述 OpenAI 版本，本项目为提前提取修改了 `codex-rs/state/src/runtime/memories.rs` 内第一阶段启动时的候选筛选。相同的启动请求只允许指定的一条本地、未归档、未置顶用户聊天提前参与筛选。要求分组名称、分组 ID、聊天 ID、更新时间、入组时间和记录文件路径匹配。修改见 [queue.patch](https://github.com/luhang-dev/codex-memory-queue/blob/main/engine/queue.patch)。构建准备还将 `Cargo.lock` 的本地占位版本对齐到工作区版本，外部依赖不变。保留上游记忆的读取、提示词、提取、汇总与整合流程。

## 依赖声明与源码

随包的 `THIRD_PARTY_NOTICES.txt` 按名称、版本列出来源、适用许可和正文编号。以 MPL-2.0 发布的组件保持原样。nucleo 与 nucleo-matcher 的源码可从[锁定提交](https://github.com/helix-editor/nucleo/tree/4253de9faabb4e5c6d81d946a5e35a90f87347ee)取得。option-ext 和 Symphonia 系列各版本的 .crate 源码下载地址见该文件的 Origin 列。

Source for the unchanged MPL-2.0 components is available at the nucleo commit above and the exact option-ext and Symphonia source archive URLs in the Origin column of `THIRD_PARTY_NOTICES.txt`. The dependency list covers the Windows build graph, including build tools. Official executables are distributed unchanged.

## Python

随包附带 [CPython 3.14.11 Windows x64 嵌入版](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip)。其许可和随附组件声明保存在发行包的 `runtime/LICENSE.txt`。程序只用标准库，不会替换系统 Python。

请在安装或分发前阅读发行包内的 `runtime/LICENSE.txt`，特别是 **Additional Conditions for this Windows binary build** 一节。仅在接受其中 Microsoft Distributable Code 条款后安装、使用或再分发。保留程序原有声明与标识。补充说明见发行包中的 `PYTHON_NOTICES.txt` 和 `THIRD_PARTY_NOTICES.txt`。

Before installing or redistributing, review and agree to the Microsoft Distributable Code terms under **Additional Conditions for this Windows binary build** in `runtime/LICENSE.txt`. Preserve the original notices. See the accompanying Python and dependency notices.

## 本地数据

助手不包含他人的 Codex 配置、令牌、会话、记忆或工作区。安装时通过当前 Windows 用户的 Codex 访问账号能力。使用范围和数据处理仍受本人账号与组织设置约束。
