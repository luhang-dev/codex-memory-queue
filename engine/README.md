# 从源码构建提前提取引擎

使用已发布安装包时可以跳过本页。这里的程序是基于 [OpenAI Codex rust-v0.180.0](https://github.com/openai/codex/releases/tag/rust-v0.180.0) 修改的独立 app-server，仅供队列程序启动。请保留官方应用原有的可执行文件。

## 修改范围

[queue.patch](https://github.com/luhang-dev/codex-memory-queue/blob/main/engine/queue.patch) 只改启动时第一阶段任务的候选查询。它把空闲时间截止点放宽到当前时间，并要求调用方通过 `CODEX_WAIT_ARCHIVE_ONE` 指定一条记录。值为五项 JSON 数组，依次是聊天 ID、更新时间（毫秒）、进入分组时间（毫秒）、记录文件路径和当前分组 ID。SQL 核对这五项，还要求分组名称为“待归档”、来源为本机 `vscode` 或 `cli`、`thread_source` 为 `user` 或兼容旧记录的 SQL 空值、无父聊天且未置顶。同名组之间不能互相代替。缺少环境变量时返回空列表，非法 JSON 可能导致查询报错。不要手工设置该变量。

原版的记忆开关、归档状态、最大年龄、当前聊天排除、任务领取和更新判定继续生效。加入队列允许提前参与筛选，不能保证立即生成记忆。原版的读取、提示词、提取、汇总和整合代码保持原样。构建时另将 Cargo.lock 中 182 个本地包的占位版本对齐到工作区版本，外部依赖不变。

## 离线校验源码

需要 Python 3.11 或更新版本以及支持 JSON 的 SQLite。先下载[官方源码压缩包](https://codeload.github.com/openai/codex/tar.gz/refs/tags/rust-v0.180.0)，保存在仓库外，例如 `..\source.tar.gz`，无需解压。以下命令在 PowerShell 中执行。工作目录必须是新路径，建议用短路径并启用 Windows 长路径支持。

```powershell
python -I -B -X utf8 tests/test_selector.py -v
python -I -B -X utf8 engine/build.py ..\source.tar.gz ..\verify --prepare-only
```

脚本核验归档 SHA-256 `fe7c2c5b7f594c902a23098c88529020372ad0f48227b2a01c16a15c7a6d115d` 和提交 `cc8ab2ea5654c15673ca3095fee461c88429a0c3`，只跳过上游 bubblewrap 指向 COPYING 的 LICENSE 符号链接。结果见工作目录的 `source.json` 和逐文件清单 `inputs.json`。预期有 11,357 个文件，其中两个记忆目录共 69 个文件保持原样。任何校验失败都应先核实来源和版本，避免直接放宽检查。

## Windows x64 编译

1. 安装 Git、Python、[Rustup](https://rustup.rs/)、Visual Studio C++ 桌面开发工具（MSVC x64 和 Windows SDK）、CMake 和 Ninja。打开启用了 x64 MSVC 环境的 Developer PowerShell，确保上述工具和 `cl.exe`、`link.exe`、`rc.exe` 均可用。预留至少 20 GiB 空间，建议使用干净的 Cargo 缓存和默认配置。
2. 按照[上游 MODULE.bazel](https://github.com/openai/codex/blob/cc8ab2ea5654c15673ca3095fee461c88429a0c3/MODULE.bazel#L1034-L1050) 下载 [V8 静态库](https://github.com/openai/codex/releases/download/rusty-v8-v152.2.0/rusty_v8_ptrcomp_sandbox_release_x86_64-pc-windows-msvc.lib.gz) 和 [Rust 绑定](https://github.com/openai/codex/releases/download/rusty-v8-v152.2.0/src_binding_ptrcomp_sandbox_release_x86_64-pc-windows-msvc.rs)，用原文件名保存在仓库外的 `..\v8` 目录，保留压缩格式。脚本会检查两个文件的 SHA-256。
3. 在仓库根目录执行下列命令。首次获取 Rust 工具链和 Cargo 依赖需要联网。若之前已做离线校验，请仍使用新的构建目录。

```powershell
rustup toolchain install 1.99.1-x86_64-pc-windows-msvc --profile minimal
python -I -B -X utf8 engine/build.py ..\source.tar.gz ..\build --v8-dir ..\v8
```

程序先运行 `cargo fetch --locked`，再离线构建 `codex-app-server` 的 dev 配置，关闭调试信息和增量编译。构建后重新比对源码、运行 `--version` 并打印产物路径与 SHA-256。产物位于 `..\build\target\x86_64-pc-windows-msvc\debug\codex-app-server.exe`。编译环境可能影响二进制散列。此过程不安装程序，也不修改已发布安装包的校验清单。其他 Codex 版本需要重新核查上游接口、筛选条件和记忆流程。
