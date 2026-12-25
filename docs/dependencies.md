# Windows x64 第三方组件核查

安装包里的 `THIRD_PARTY_NOTICES.txt` 记录 Codex 依赖和 Rust 标准库的许可、声明及源码位置。配套阅读根目录的 `LICENSE`、`NOTICE`、`THIRD_PARTY.md` 和 Python 的 `runtime/LICENSE.txt`、`PYTHON_NOTICES.txt`。本页说明维护者怎样重做核查。

## 从配套构建环境生成

使用 [引擎构建说明](../engine/README.md) 中准备好的源码、Rust 1.99.1 Windows x64 MSVC 工具链、Rust 随附版权文档和 Cargo 缓存。在项目根目录运行，输出目录放在 Git 工作树之外。若有从头编译产生的完整 Cargo 日志，可追加 `--build-log <路径>`。

```powershell
python -I -B -X utf8 tools/notices.py --rs ..\work\src\codex-rs --out ..\release-notices --fetch
python -I -B -X utf8 tools/notices.py --rs ..\work\src\codex-rs --out ..\release-notices
Get-FileHash ..\release-notices\THIRD_PARTY_NOTICES.txt -Algorithm SHA256
```

第一次的 `--fetch` 只为缺少的补充正文请求脚本中固定的公开 GitHub 原文，逐份核对 SHA-256。默认缓存是输出目录下的 `license-cache`，可以用 `--cache` 指定已有目录。第二次完全离线，比较两次输出摘要。两个命令都用 `--frozen` 读取 Cargo 依赖，缺少源码或子模块时先回到构建步骤补齐。保留生成的 `notices-report.json` 和缓存供复核，打包时用 `package.py --notices` 指向生成的声明和报告所在目录。Python 补充声明从源码中的 `docs/PYTHON_NOTICES.txt` 复制。

## 怎样解读

- 在 Windows x64 上，分别从 `codex-app-server`、`codex-cli`、`codex-code-mode-host`、`codex-windows-sandbox`、`codex-exec-server-cli` 用默认功能解析普通依赖和构建依赖。沙箱包对应两个程序。包含过程宏、工具和可能未链接的代码。官方预编译文件的实际特性和链接对象仍须向发行方核对。
- 以包名和版本关联 Cargo 元数据。遇到相同包名版本却有不同来源会停止。文本中的编号指向去重后的原文，包来源列提供锁定的 Git 修订或可下载的 crate 地址。后者可用报告里的 `archive_sha256` 按锁文件核对。MPL-2.0 包包括 nucleo、option-ext 和 Symphonia 系列，分发前核实读者可以取得所用版本的源码和任何本地改动。
- 先收集包和所属 Git 仓库根目录下的许可文件，再检查常见原生依赖以及 V8 的部分内嵌库。报告中的 `native_review` 是核查线索。针对上游二进制还需比对官方构建特性、物料清单、原生静态库和另行提供的声明。核查范围没有覆盖所有源码文件内嵌的版权行。
- `log_comparison` 只比较日志中明确出现的 `Compiling` 包名和版本与 app-server 的源码依赖图。增量编译、被截断的日志都可能使记录不完整。

## Codex 0.180.0 的复核重点

1. 这次解析得到 1,134 个不同包。专用引擎图的 1,002 个包与保存的完整编译日志双向一致。只有 code-mode-host 图包含 `v8 152.2.0`。已收录该源码版本的 V8、ICU、libc++ 等声明。另核对 `deno_core_icudata 0.78.0` 内的 `icudtl.dat` 与该 V8 源码附带的同名数据相同。源码图无法确定官方 code-mode-host 实际包含的 V8 构建，需核官方版本的构建记录与随附声明。
2. 对缺少独立许可文件的包，64 个按上游补取，见 `upstream_texts`。大部分修订来自 crate 的 `.cargo_vcs_info.json`。`difflib 0.4.0` 缺少该记录，另核对[上游修订](https://github.com/DimaKudosh/difflib/tree/f035fb8e656f27119e23eca9d5b996df14f3885e)的六个 Rust 文件与发行 crate 逐字节相同。另有 11 个按声明提供 Apache-2.0 标准正文，见 `standard_apache_text`。
3. `missing_direct_text` 中的 [debugserver-types 0.5.0](https://github.com/Marwes/debugserver-types/tree/d444f163123af5b4fbce7375d1afead7e9b8a224) 与 [deno_core_icudata 0.78.0](https://github.com/denoland/deno_core_icudata/tree/9adfc1019ed4fce2e873c8bc7aebec09928010c8) 声明 MIT，未找到单独的许可文件。当前保留包清单作者和标明来源的 SPDX 通用模板，不能据此推定具体版权人。前者涉及专用引擎、CLI 和 exec-server，后者涉及 code-mode-host。发布前向对应上游核实完整声明，另核前者附带的调试协议定义及后者的 ICU 数据。取得已核的正文后按 `<补充目录>/<包名>-<版本>/LICENSE` 保存，生成时加 `--supplements <补充目录>`，保留原始来源与摘要。

生成完成只表明清单已生成。维护者须复核缺项、原生组件、实际发行文件和适用条款。
