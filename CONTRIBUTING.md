# 参与贡献 · Contributing

## 反馈问题

先看 [使用说明](README.md) 和 [发行记录](https://github.com/luhang-dev/codex-memory-queue/releases)。普通问题可以在 Issues 开放时提交。请用虚构聊天复现，写明助手与桌面版版本、出错阶段、操作步骤、预期结果和实际现象。只摘录脱敏后的错误类别。

请勿上传聊天、回执、数据库、个人路径、账号配置、完整截图或安装目录。涉及漏洞或隐私泄露时，请按 [安全报告说明](SECURITY.md) 处理。

## 提交修改

1. 用独立的源码目录和虚构聊天复现问题。先读[项目维护规则](https://github.com/luhang-dev/codex-memory-queue/blob/main/AGENTS.md)和[设计决策](https://github.com/luhang-dev/codex-memory-queue/blob/main/docs/decisions.md)。修复时保留一个应当正常工作的相近情形做对照。
2. 用户手动入组和归档。保留单条提前提取，保持官方 V2 记忆处理逻辑。**可归档与提取成功有不同的判据。** 普通聊天需要覆盖最新内容的成功回执，第一阶段无输出也可成功。明确排除记忆的聊天和符合严格超期条件的 AI 独立聊天可依各自理由放行，不得记为提取成功。依据不明时保留队列并复核。涉及引擎请先读[筛选补丁与构建](engine/README.md)。
3. 在 Windows x64 安装 Python 3.14，从源码仓库根目录执行下方检查。全套测试使用合成数据，不需要登录 Codex。不要在个人聊天目录或已安装的助手里运行。提交前排除本机构建产物、凭据和运行记录。
4. 在拉取请求里说明用户会看到的变化、测试结果和未验证部分。区分自动测试、安装演练和真实账号验证。改变使用步骤时同步更新中英文说明。设计取舍发生变化时在原决策条目写明原因。

```powershell
python -I -B -X utf8 tools/check.py
```

[GitHub 测试](https://github.com/luhang-dev/codex-memory-queue/blob/main/.github/workflows/tests.yml)还会用固定版本的官方源码校验筛选补丁。测试不会发布安装包。完整验收步骤见[维护说明](https://github.com/luhang-dev/codex-memory-queue/blob/main/MAINTAINING.md)。

## Report a problem

Check the [English guide](README.en.md) and [release notes](https://github.com/luhang-dev/codex-memory-queue/releases) first. For ordinary bugs, use Issues if available. Reproduce with a fictional chat. Include the helper and desktop versions, the failing step, what you did, what you expected and what happened. Share only a sanitized error category.

Keep chats, receipts, databases, personal paths, account settings, full screenshots and installed folders private. For vulnerabilities or privacy incidents, follow [SECURITY.md](SECURITY.md).

## Submit a change

1. Start with a separate source checkout, the [project instructions](https://github.com/luhang-dev/codex-memory-queue/blob/main/AGENTS.md) and the [design decisions](https://github.com/luhang-dev/codex-memory-queue/blob/main/docs/decisions.md). Use fictional chats to reproduce the bug and check a similar case that should still work.
2. Users choose what to queue and archive. Preserve single-chat early processing and the official V2 memory pipeline. **Readiness to archive and successful extraction have different criteria.** Ordinary chats need first-stage success for the latest content, even if that stage produces no output. Explicitly excluded chats and qualifying independent AI chats past the strict lookback boundary may qualify for other documented reasons. Neither exception counts as extraction success. Keep uncertain entries for rechecking. Read the [engine notes](engine/README.md) before changing selection.
3. Run the PowerShell command above from the source checkout on Windows x64 with Python 3.14. No Codex login is needed. Keep the live installation and personal profiles out of tests. Exclude credentials, local builds and runtime data from your diff.
4. In your pull request, describe user-visible changes, test results and remaining gaps. Report automated tests, installation checks and live account validation separately. Update both user guides when steps change. Record the reasons for any revised design decision in its existing entry.

[GitHub tests](https://github.com/luhang-dev/codex-memory-queue/blob/main/.github/workflows/tests.yml) also check the selector patch against the pinned upstream source. Publishing a release requires [separate verification](https://github.com/luhang-dev/codex-memory-queue/blob/main/MAINTAINING.md).
