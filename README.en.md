# Codex Memory Queue

[简体中文](README.md) · [Releases](https://github.com/luhang-dev/codex-memory-queue/releases) · [How the selector works](engine/README.md)

**Finished a local Codex chat and want to archive it soon?** Move it to the **待归档** (“Waiting to archive”) section. This Windows helper lets Codex consider that chat for V2 memory extraction before the usual idle period ends. You decide when to archive it.

For example, move a chat named `Paper edits` into **待归档**. When you see `Paper edits（已提取）`, check `Status.cmd` for the current chat version, then archive it in Codex. **The helper never archives chats.**

![Move a chat to the queue, wait for Codex V2, verify the extraction marker, then archive manually](docs/demo.svg)

**What the marker means.** The helper adds **（已提取）** (“extracted”) after Codex reports successful first-stage processing for that version. Codex can find nothing worth saving. The marker gives no guarantee that a particular fact was saved or that the global memory summary has been updated. If you continue the chat, the old marker may linger. Wait for fresh confirmation before archiving.

## Before you install

This independent project uses your signed-in Codex account. Validation and extraction require internet access and consume account quota. Try a non-sensitive chat first. Follow your organization's data rules.

- Use **Windows x64**, the **Microsoft Store edition of Codex** and a signed-in ChatGPT account with V2 memory and quota checks available. An API key alone is insufficient.
- Your Windows account must be able to create a scheduled task. Allow about 6 GB of free space. The package includes Python, a matching CLI and a custom engine. Read the [component notices](THIRD_PARTY.md) and the Microsoft terms in `runtime/LICENSE.txt` before agreeing to install or redistribute it.
- The installer can enable V2 memory generation and use for **ordinary chats too**. Review the proposed changes before accepting. Move any chats you want to exclude out of an existing **待归档** section first.
- macOS, ARM64, custom service endpoints and multiple profiles are unsupported. Avoid running two queue helpers against the same Codex home.

**Release status.** Version 1.0.1 is an internal test build with manual upgrades. Moving from 1.0.1 to the planned stable release **1.1.0** requires one last manual upgrade using `Upgrade.cmd` from the new package. The 1.1 development branch checks for signed updates every six hours on the `stable` channel by default, with `Updates.cmd` to opt into `beta` or disable automatic updates. Check the [release notes and available downloads](https://github.com/luhang-dev/codex-memory-queue/releases) for the features and verification status of the build you choose.

## Set up the Windows package

1. Finish one ordinary chat in Codex. Under **Assets** on the release page, download the Windows x64 ZIP and its matching `.sha256` file. The “Source code” archives lack the bundled runtime and engine.
2. In PowerShell, calculate the hash of your ZIP. For example, for the test build run

   ```powershell
   Get-FileHash .\CodexMemoryQueue-1.0.1-windows-x64.zip -Algorithm SHA256
   ```

   Compare all digits with the checksum file. The custom engine is built independently and has no OpenAI signature. Stop if the source or checksum is in doubt. Keep Windows security protections enabled.
3. Extract the entire ZIP into a new local folder and keep it for later use. Open `CodexMemoryQueue` and double-click **Install.cmd** as your usual Windows user. No administrator privileges are required.
4. The prompts are in Chinese. Check the Codex directory, section and user settings. Type `YES` to proceed or press Enter to cancel. Builds in the 1.1 series also accept `LOCAL` to disable automatic updates. The installer creates **待归档** if needed and binds to its unique ID.
5. Restart Codex, complete another ordinary chat and open **Status.cmd**. Checks run about every five minutes while you are signed in. Initial compatibility checks can take several rounds. Leave the test chat **待归档版本兼容性测试** untouched until validation finishes.

## Queue a chat

Choose a titled, unpinned, local top-level chat with memory enabled. Wait for active work and queued messages to finish. Move it to **待归档** and leave it there. Both the last update and the move must be at least 90 seconds old. The helper can request early processing for at most one chat per check.

Move a chat out to withdraw it. A job already started may finish. The built-in Archive button still works immediately, so check **Status.cmd** before using it. Adding the marker yourself cannot establish that extraction succeeded.

| Control | Effect |
| --- | --- |
| `Status.cmd` | Check installation integrity, scheduled task and the time of the last queue report. |
| `Pause.cmd` / `Resume.cmd` | Stop or resume future checks. Work already underway can finish. |
| `Upgrade.cmd` | Run from a **newly extracted** release after test processing finishes. Retains settings, receipts and the previous version. |
| `Rollback.cmd` | Switch back to the previous intact helper and revalidate. Chats, memory and settings stay as they are. |
| `Uninstall.cmd` | Type `YES` to remove the helper task and unmodified release files. The section, titles, settings, memory and local receipts remain. Review memory preferences in Codex separately. |

## If the marker is missing

| Message in `Status.cmd` | What to do |
| --- | --- |
| 等待初始化 | Restart Codex and finish an ordinary chat so it can initialize its own databases. |
| 额度保护 | Wait for quota to recover. The helper reserves at least 25% and honors higher configured limits. |
| 登录或权限异常 | Check the ChatGPT sign-in under the same Windows account. |
| 写入占用 / 排队消息 | Wait for the chat and its child threads to finish. Leave lock files alone. |
| 同名分组 / 原分组丢失 | Check the original section. A newly created section with the same name has a different ID. |
| 复验失败 / 回执不明 / 版本冲突 | Keep the queue and validation records intact. Check release compatibility before retrying. |

## Updating from 1.1

Choose **1** in `Updates.cmd` for stable releases, **2** to include beta builds, **3** to disable automatic checks or **4** for an immediate check and install. With automatic checks disabled, option 4 checks stable releases once. A signed update statement binds the repository, channel, version, Windows x64 filename, size and SHA-256. The client verifies it before running any downloaded code. While this repository remains private, anonymous checks cannot fetch release assets. Do not supply GitHub credentials. The first manual download still requires an independent check of its origin.

## What runs and what stays on disk

The bundled app-server uses a [small change to the first-stage candidate query](engine/queue.patch) to select one queued chat early. Codex's V2 reading, prompts, extraction and consolidation stay unchanged. Other chats remain subject to ordinary Codex scheduling. The helper leaves the installed desktop app and system CLI in place.

The default installation is `%LOCALAPPDATA%\CodexMemoryQueue`. Its `data` folder keeps local records such as chat IDs, timestamps, file metadata and title hashes to avoid duplicate work. The helper uses `CODEX_HOME` or the current user's `.codex` folder by default. Keep these directories private.

[Contributing](CONTRIBUTING.md) · [Security reporting](SECURITY.md) · [Build and verification](MAINTAINING.md) · [Apache-2.0](LICENSE) · [Third-party notices](THIRD_PARTY.md)
