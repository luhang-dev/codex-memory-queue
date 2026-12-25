# 维护与发布

本仓是独立的 Windows x64 工具。应用安装包固定配套的 Codex CLI 和专用 app-server。用户安装时无需编译、配置 Git 或提供 GitHub 令牌。

## 入口

| 需要调整的内容 | 主要文件 |
| --- | --- |
| 初装确认、分组发现、定时执行 | [app/main.py](app/main.py) |
| 清单检查、版本切换、当前用户任务和卸载 | [app/lifecycle.py](app/lifecycle.py) |
| 分组资格、占用、第一阶段回执和标题防重 | [app/wait_archive.py](app/wait_archive.py) |
| 单条启动、额度保护、进程和官方任务观察 | [app/fast_intake.py](app/fast_intake.py) |
| 验证、恢复与安全暂停 | [app/version_gate.py](app/version_gate.py)、[app/validate_upgrade.py](app/validate_upgrade.py) |
| 筛选补丁、源码校验和本地构建 | [engine/README.md](engine/README.md) |
| 发行包组装 | [package.py](package.py) |

## 制作发行包

从干净的 Git 取回目录运行。为每次变化分配唯一的 `VERSION`，更新使用说明和链接，不覆盖已发布同版的文件。官方包与构建目录放在源码树外。不要从个人已安装的助手目录、聊天库或系统配置目录制作发行包。

1. 按引擎说明准备固定版本的源码，核对发布提交、压缩包哈希、启动查询、两个记忆目录和 Cargo.lock。引擎需要自行构建。请在独立的中性路径下放置 Cargo 缓存，检查最终程序中是否包含私人路径。
2. 取 [Python 3.14.11 x64 嵌入包](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip)、[Codex Windows x64 npm 平台包](https://registry.npmjs.org/@openai/codex/-/codex-0.180.0-win32-x64.tgz) 和 [rust-v0.180.0](https://github.com/openai/codex/releases/tag/rust-v0.180.0) 同版 Windows x64 执行器 `codex-exec-server.exe`。对照 `package.py` 的固定摘要。核对 Python、官方 CLI 及配套工具的 Authenticode 签名。自编译引擎须能独立返回预期版本。
3. 在 Windows 上执行以下命令。将路径换成实际的输入与全新输出目录。不要在已经安装的程序目录内运行打包脚本。

```powershell
python -B -X utf8 -m unittest discover -s tests -v
python -I -B -X utf8 package.py --python ..\inputs\python-3.14.11-embed-amd64.zip --cli ..\inputs\codex-0.180.0-win32-x64.tgz --executor ..\inputs\codex-exec-server.exe --engine ..\inputs\codex-app-server.exe --dest ..\dist\CodexMemoryQueue-1.0.1-windows-x64
```

打包器只包含明确选定的应用代码、启动文件、说明、运行时和引擎。ZIP 内的 `SHA256SUMS` 列出所有内容文件。ZIP 外的同名 `.sha256` 用于验证下载。分发前核对清单、版本和路径，逐个检查新增文件，不要仅检查扩展名。

## 发布前验收

- 从 Git 提交重新取回并复跑单元测试。覆盖重名分组、当前聊天版本、入组时间、路径、来源、置顶、额度、防重、安装清单和任务冲突。
- 在当前版本未接管的测试环境，使用独立的空 Codex 目录和测试账号。不要拷贝其他账号的令牌。分组可测试首次创建、沿用、同名冲突与删后重建。验证拒绝安装后没有新计划任务。
- 解压最终 ZIP。按 README 完成首次安装、状态、暂停、恢复、换版、回退和卸载。确认任务以普通用户运行，参数指向当前版，旧版文件或任务被改动时不强行覆盖。确认卸载后保留测试分组和回执。
- 无模型验证使用隔离的模拟聊天和真实签名客户端，覆盖分页及旧聊天、人工改名、占用、消息变更、未知回执及分组移出。首次验证期间不会向用户队列发起定向提取。
- 有额度后，用专用测试聊天核验唯一目标的官方任务和时间水位。只有在普通空闲期前启动且官方成功覆盖该版才算提前提取。若有结果，还需等待官方自然整合。再人工检查一条普通测试聊天和一条组外对照。不要用前台 OK、标题后缀或任务退出码代替提取证明。
- 在私有仓库的 Release 中上传 ZIP 和校验文件，核对远端大小和摘要。发布说明需区分已完成的隔离测试和仍待实际账号核验的行为。不得附加个人运行日志。

## 隔离环境的回收

1.0.1 起，所有临时测试配置在首次启动前写入 `features.plugins=false`，避免未登录的测试环境拉取插件仓库。真实账号配置和生产启动参数沿用原值。使用发行包配套的 Python 3.14 运行 Windows 测试。测试用真实文件句柄复现共享冲突，分别核对已通过的验证不重跑、原始错误不被替换、释放后可回收以及同名异目录保留。

清理记录只对应本机新建的独立目录。持有工作锁时比对目录身份，避开链接、未登记目录和正在写入的 Git 包。短时占用先有限重试，持续占用留待下次检查，不影响验证结论。旧版本没有对应清理记录的目录不会批量删除。

## 障碍处理

临时读取异常从五分钟逐步退避到一小时。已发出的提取只查原回执。创建结果不明时不得盲目再建聊天。排查时先看 `data/归档状态.txt` 和 `pending-update.json` 中的步骤、分类与重试时间，不传播完整内容。核实已有任务、标题回执与安装身份后再决定修复方式。不得清空状态来强行放行。

更换上游版本时先查是否已有官方定向提取接口。若缩短空闲门槛、限定目标或验证成功的原条件失效，暂停该版本。保留官方读取、提示词、提取及整合原样，不另写模型调用替代流程。
