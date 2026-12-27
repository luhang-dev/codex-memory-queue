# Codex Memory Queue

[简体中文](README.md) · [Releases](https://github.com/luhang-dev/codex-memory-queue/releases) · [How the selector works](engine/README.md)

**When you finish a chat, move it to 待归档 (“Waiting to archive”). Wait for the helper to add （可归档） at the start of the title, then click Archive in Codex yourself.** The helper never archives or deletes chats and sends no notifications.

![Move 周末菜单 to the queue, wait for （可归档）周末菜单, then archive it manually](docs/demo.svg)

| Title in 待归档 | What to do |
| --- | --- |
| 周末菜单 | Wait. The helper leaves the title unmarked while processing is pending. |
| **（可归档）周末菜单** | Ready to archive. If you haven't continued the chat, you can archive it without opening the status window. |
| **（需核查）周末菜单** | Hold off. Check for problems such as failed processing or conflicting records. Open `Status.cmd` to see why. The helper keeps checking automatically. |

**An old marker can linger after you send another message.** Wait for the helper to verify the latest version. Titles can also go stale if you move the chat out of the section, pause the helper or local changes take time to appear. The Archive button in Codex always acts immediately.

**A ready marker does not guarantee that Codex saved a memory.** Normally, Codex V2 must confirm first-stage success for the latest content, even if there was no output. You need not wait for global consolidation. Two exceptions can qualify without a current success record if all other checks pass. These are chats explicitly excluded from memory processing (`disabled` or `polluted`) and [qualifying AI chats beyond the lookback window](#queue-a-chat). `Status.cmd` explains the exclusion or reports 未提取 (“not extracted”).

**Legacy chats excluded from memory processing** keep their original title. Renaming one can cause Codex to reload an earlier memory setting from disk. Once the chat is idle, check `Status.cmd` for 可归档 and the reason for the exclusion. If you used 1.2.0 on these chats, check the original memory setting.

**（需核查）** means “check the status.” You don't have to decide whether a chat is worth remembering. The helper makes no extra model calls to judge that. Avoid forcing another extraction just to get a marker.

## Before you install

This independent project uses your signed-in Codex account. Validation and extraction require internet access and consume account quota. Try a non-sensitive chat first. Follow your organization's data rules.

- Use **Windows x64**, the **Microsoft Store edition of Codex** and a signed-in ChatGPT account with V2 memory and quota checks available. An API key alone is insufficient.
- Your Windows account must be able to create a scheduled task. Allow about 6 GB of free space. The package includes Python, a matching CLI and a custom engine. Read the [component notices](THIRD_PARTY.md) and the Microsoft terms in `runtime/LICENSE.txt` before agreeing to install or redistribute it.
- The installer can enable V2 memory generation and use for **ordinary chats too**. Review the proposed changes before accepting. Move any chats you want to exclude out of an existing **待归档** section first.
- macOS, ARM64, custom service endpoints and multiple profiles are unsupported. Avoid running two queue helpers against the same Codex home.

**Windows x64 stable release 1.2.3** · [Download ZIP](https://github.com/luhang-dev/codex-memory-queue/releases/download/v1.2.3/CodexMemoryQueue-1.2.3-windows-x64.zip) · [Checksum](https://github.com/luhang-dev/codex-memory-queue/releases/download/v1.2.3/CodexMemoryQueue-1.2.3-windows-x64.zip.sha256)

**You can upgrade directly from 1.1.0, 1.2.0, 1.2.1 or 1.2.2 to 1.2.3.** Release 1.2.0 has been withdrawn. With default settings, signed automatic updates will install the new release. To check now, open `Updates.cmd` and choose **4**.

After upgrading, the helper checks its records and automatically moves its own old suffixes to the start of the title, updating the marker as needed. It also rechecks old **（已提取）** markers. Archived chats and chats outside **待归档** stay untouched.

Moving from 1.0.x requires one manual upgrade using `Upgrade.cmd` from the new package. Choose `YES` for signed stable updates every six hours or `LOCAL` for manual updates.

## Set up the Windows package

1. Finish one ordinary chat in Codex. Under **Assets** on the release page, download the Windows x64 ZIP and its matching `.sha256` file. The “Source code” archives lack the bundled runtime and engine.
2. In PowerShell, calculate the hash of your ZIP. For version 1.2.3 run

   ```powershell
   Get-FileHash .\CodexMemoryQueue-1.2.3-windows-x64.zip -Algorithm SHA256
   ```

   Compare all digits with the checksum file. The custom engine is built independently and has no OpenAI signature. Stop if the source or checksum is in doubt. Keep Windows security protections enabled.
3. Extract the entire ZIP into a new local folder and keep it for later use. Open `CodexMemoryQueue` and double-click **Install.cmd** as your usual Windows user. No administrator privileges are required.
4. The prompts are in Chinese. Check the Codex directory, section and user settings. Type `YES` to proceed or press Enter to cancel. You can also type `LOCAL` to disable automatic updates. The installer creates **待归档** if needed and binds to its unique ID.
5. Restart Codex, complete another ordinary chat and open **Status.cmd**. Checks run about every five minutes while you are signed in. Initial compatibility checks can take several rounds. Upgrades from 1.1.0, 1.2.0, 1.2.1 or 1.2.2 to 1.2.3 can reuse a verifiable real engine trial on the same desktop, section and engine after fresh isolated tests. Leave the test chat **待归档版本兼容性测试** untouched until validation finishes.

## Queue a chat

Move an unpinned local top-level chat to **待归档**. Let active work and queued messages finish. Both the last update and the move must be at least 90 seconds old. Move a chat out to withdraw it. A job already started may finish. The helper also recognizes a chat when Codex compresses its `.jsonl` file to a matching `.jsonl.zst` file.

- The helper may request early processing for one eligible local main chat with memory enabled per check. For compatibility, an ordinary chat with an empty source field can also qualify. Subagents and attached tasks are excluded.
- **The following deadline applies only to independent local chats created by an agent and explicitly identified as `agent_created_thread`.** The helper checks Codex records without requesting early extraction or spending extra quota. The official lookback window usually lasts 10 days from the latest chat update. `Status.cmd` shows the deadline. Normal waiting leaves the title unmarked, even after 24 hours.
- Once that window closes, a chat of this type with no record of processing for the latest version can be marked ready if it is idle and has no errors. The details show **未提取** (“not extracted”). Failures and conflicting records still need review. No other chat qualifies on elapsed time alone.

### Titles and renaming

The helper places **（可归档）** or **（需核查）** before the full current name. If the chat has no formal title, it uses the complete preview text shown by Codex. It supports UTF-8 and never shortens, numbers or summarizes the text. If the sidebar cuts off the title, open `Status.cmd` for the marker and details.

- If you or another tool rename a chat, the latest name takes precedence. The helper may add a missing marker at the start of the new name if the result still holds.
- If you remove only the marker and keep the same name, the helper leaves it off. It leaves manually added markers untouched. Manual or duplicate markers cannot confirm readiness. Check `Status.cmd` if they conflict.

| Control | Effect |
| --- | --- |
| `Status.cmd` | See markers, details and the last report time. Check installation integrity and the scheduled task. |
| `Pause.cmd` / `Resume.cmd` | Stop or resume future checks. Work already underway can finish. |
| `Upgrade.cmd` | Run from a **newly extracted** release after test processing finishes. Retains settings, receipts and the previous version. |
| `Rollback.cmd` | Switch back to the previous intact helper and revalidate. Chats, memory and settings stay as they are. After reverting to 1.1.0, avoid moving marked chats out and back in. The old helper may append another suffix. Upgrade and verify again before archiving. |
| `Uninstall.cmd` | Type `YES` to remove the helper task and unmodified release files. The section, titles, settings, memory and local receipts remain. Review memory preferences in Codex separately. |

## If you see （需核查） or no marker appears

| Message in `Status.cmd` | What to do |
| --- | --- |
| 等待初始化 | Restart Codex and finish an ordinary chat so it can initialize its own databases. |
| 额度保护 | Wait for quota to recover. The helper reserves at least 25% and honors higher configured limits. |
| 登录或权限异常 | Check the ChatGPT sign-in under the same Windows account. |
| 写入占用 / 排队消息 | Wait for the chat and its child threads to finish. Leave lock files alone. |
| 同名分组 / 原分组丢失 | Check the original section. A newly created section with the same name has a different ID. |
| 复验失败 / 回执不明 / 版本冲突 | Keep the queue and validation records intact. Check release compatibility before retrying. |

## Signed updates since 1.1.0

Choose **1** in `Updates.cmd` for stable releases, **2** to include beta builds, **3** to disable automatic checks or **4** for an immediate check and install. With automatic checks disabled, option 4 checks stable releases once. A signed update statement binds the repository, channel, version, Windows x64 filename, size and SHA-256. The client verifies it before running any downloaded code. Do not supply GitHub credentials. The first manual download still requires an independent check of its origin.

## What runs and what stays on disk

The bundled app-server uses a [small change to the first-stage candidate query](https://github.com/luhang-dev/codex-memory-queue/blob/main/engine/queue.patch) to select one queued chat early. Codex's V2 reading, prompts, extraction and consolidation stay unchanged. Other chats remain subject to ordinary Codex scheduling. The helper leaves the installed desktop app and system CLI in place.

The default installation is `%LOCALAPPDATA%\CodexMemoryQueue`. Its `data` folder keeps local records such as chat IDs, timestamps, file metadata and title hashes to avoid duplicate work. The helper uses `CODEX_HOME` or the current user's `.codex` folder by default. The helper does not upload chats, credentials or local records to GitHub. Update checks contact GitHub. The status window resolves titles locally for display. Keep these directories and screenshots private.

[Contributing](CONTRIBUTING.md) · [Project instructions](https://github.com/luhang-dev/codex-memory-queue/blob/main/AGENTS.md) · [Design decisions](https://github.com/luhang-dev/codex-memory-queue/blob/main/docs/decisions.md) · [Security reporting](SECURITY.md) · [Build and verification](https://github.com/luhang-dev/codex-memory-queue/blob/main/MAINTAINING.md) · [Apache-2.0](LICENSE) · [Third-party notices](THIRD_PARTY.md)
