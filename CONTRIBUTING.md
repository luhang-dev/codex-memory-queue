# 参与贡献 · Contributing

## 反馈问题

先看 [使用说明](README.md) 和 [发行记录](https://github.com/luhang-dev/codex-memory-queue/releases)。普通问题可以在 Issues 开放时提交。请用虚构聊天复现，写明助手与桌面版版本、出错阶段、操作步骤、预期结果和实际现象。只摘录脱敏后的错误类别。

请勿上传聊天、回执、数据库、个人路径、账号配置、完整截图或安装目录。涉及漏洞或隐私泄露时，请按 [安全报告说明](SECURITY.md) 处理。

## 提交修改

1. 在独立的源码目录开发，避免使用个人 Codex 目录或已安装的助手做测试。使用合成数据，给修复加一条能重现原问题的测试，再核对一个应当正常工作的相近情形。
2. 保留用户手动入组、官方 V2 处理、当前版本成功回执和用户手动归档这四个条件。无法确认回执时保留队列。涉及引擎时请先读 [筛选补丁与构建](engine/README.md)。
3. 在 Windows x64 的仓库根目录运行下方单元测试。需要验证安装包时参考 [维护说明](MAINTAINING.md)。提交前检查差异，排除本机构建产物、凭据和运行记录。
4. 在拉取请求中说明影响、测试结果和未验证的部分。请区分模拟测试、实际安装和账号提取验证。修改使用步骤时同步更新中英文说明。

```powershell
python -B -X utf8 -m unittest discover -s tests -v
```

## Report a problem

Check the [English guide](README.en.md) and [release notes](https://github.com/luhang-dev/codex-memory-queue/releases) first. For ordinary bugs, use Issues if available. Reproduce with a fictional chat. Include the helper and desktop versions, the failing step, what you did, what you expected and what happened. Share only a sanitized error category.

Keep chats, receipts, databases, personal paths, account settings, full screenshots and installed folders private. For vulnerabilities or privacy incidents, follow [SECURITY.md](SECURITY.md).

## Submit a change

1. Work in a separate source checkout with synthetic data. Keep your personal Codex home and live installation out of tests. Cover the original failure and a similar case that should still work.
2. Preserve manual selection, Codex V2 processing, verification of success for the current chat version and manual archiving. Leave the queue intact when the result is uncertain. See the [engine notes](engine/README.md) before changing selection.
3. Run the PowerShell test command above from the repository root on Windows x64. See [maintenance notes](MAINTAINING.md) for package checks. Review the diff for local builds, credentials and runtime data.
4. In your pull request, describe the impact, checks performed and remaining gaps. Distinguish simulated tests, installation checks and live account validation. Update both guides when user steps change.
