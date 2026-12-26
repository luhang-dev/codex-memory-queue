"""Codex Memory Queue. Explicit setup, single scheduled worker, no archive calls."""
import argparse
import msvcrt
import os
from pathlib import Path
import sys
import tomllib
import uuid

BUNDLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BUNDLE/'app'))
import lifecycle
import updates
import version_gate as v
import wait_archive as w
from local_server import HOME, CLI, Server, RpcFailure

NAME = "待归档"


def update_choice():
    print("使用前请阅读 THIRD_PARTY.md 和 runtime/LICENSE.txt 中 Microsoft 组件的附加条款。")
    print("输入 YES 或 LOCAL 表示同意遵守上述组件条款。回车取消。")
    print("默认每 6 小时从 GitHub 检查并安装签名稳定版。可通过 Updates.cmd 更改。")
    return input("输入 YES 启用，LOCAL 仅手动更新 > ").strip()


def preferences():
    path=HOME/'config.toml'
    return tomllib.loads(path.read_text('utf-8-sig')) if path.exists() else {}


def edits(config):
    values={"features.memories":True,"memories.version":"v2",
            "memories.generate_memories":True,"memories.use_memories":True}
    changes=[]
    for key,value in values.items():
        table,field=key.split(".")
        if config.get(table,{}).get(field)!=value:
            changes.append(dict(keyPath=key,value=value,mergeStrategy="replace"))
    return changes


def check_profile(cfg):
    v.require(cfg.get("model_provider","openai")=="openai" and not cfg.get("openai_base_url")
              and not os.environ.get("OPENAI_BASE_URL") and not cfg.get("profile"),
              "本版仅支持默认 OpenAI 账号环境，请先核对服务地址与配置方案。")
    idle=cfg.get("memories",{}).get("min_rollout_idle_hours",6)
    v.require(type(idle) is int and idle>0,"需要大于零的普通聊天空闲时间。")


def sections(server):
    out=[]
    cursor=None
    seen=set()
    while True:
        reply=server.call("threadSection/list",{"cursor":cursor} if cursor else {})
        out.extend(row["id"] for row in reply["data"] if row.get("name")==NAME)
        cursor=reply.get("nextCursor")
        if not cursor:
            return out
        v.require(cursor not in seen,"分组分页异常")
        seen.add(cursor)


def configure(data):
    v.require((HOME/'state_5.sqlite').is_file(),"请先登录 Windows 版 Codex 并完成一次普通聊天。")
    v.require(not (HOME/'tools/wait-archive-v2/enabled').exists(),
              "检测到旧待归档助手，不能同时启用两个执行器。")
    installed=v.installed()
    v.trusted([CLI,Path(installed["directory"])/"codex.exe"])
    cfg=preferences()
    changes=edits(cfg)
    check_profile(cfg)
    with Server() as client:
        matches=sections(client)
        v.require(len(matches)<2,"有多个同名分组，请保留一个名为待归档的分组后再安装。")
        print("Codex 数据目录",HOME)
        print("将绑定现有待归档分组。" if matches else "将创建待归档分组。")
        print("助手核对组内聊天能否归档。合格的用户主聊天可提前处理，AI 创建的独立聊天只等官方自然处理。")
        print("验证和提取消耗账号额度。原版记忆服务仍按自身规则处理其他聊天。")
        print("只标「可归档」或「需核查」，由你手动归档。卸载保留分组、记忆、设置和本地回执。")
        if changes:
            print("将通过 Codex 设置以下用户级选项，作用于此账号在本机的普通聊天。")
            for change in changes:
                print(" ",change["keyPath"],"=",change["value"])
        answer=update_choice()
        if answer not in ("YES","LOCAL"):
            raise ValueError("已取消，未启用计划任务。")
        v.require(preferences()==cfg and sections(client)==matches,"确认期间配置或分组变化，请重新安装。")
        if changes:
            client.call("config/batchWrite",dict(edits=changes))
            v.require(not edits(preferences()),"官方配置读回不一致，请检查配置。")
        section=matches[0] if matches else client.call("threadSection/create",{"name":NAME})["section"]["id"]
        v.require(sections(client)==[section] and str(uuid.UUID(section))==section,"分组读回异常")
    w.pending(HOME,section)
    for marker in ("enabled","fast-enabled"):
        (data/marker).touch(exist_ok=True)
    lifecycle._write(data/"updates.json",{"channel":"stable" if answer=="YES" else "off"})
    return dict(home=str(HOME),section=section)


def process(root, data):
    if v.load(data/"pause.json",{}).get("paused"):
        return 0
    state=lifecycle._state(root/"current.json")
    version=state["version"]
    v.require((root/"releases"/version).resolve()==BUNDLE,"当前任务和版本目录不匹配")
    digest=state["releases"][version]
    lifecycle._verify(BUNDLE,lifecycle._manifest(BUNDLE,digest),version)
    v.reap_probes(data)
    config=lifecycle._read(data/"settings.json")
    v.require(config["home"]==str(HOME),"Codex 目录与首次绑定不一致，请检查 CODEX_HOME。")
    v.require(not (HOME/'tools/wait-archive-v2/enabled').exists(),"检测到旧待归档助手，请勿同时启用。")
    cfg=preferences()
    check_profile(cfg)
    v.require(not edits(cfg),"V2 已关闭或配置不全，已暂停，请核对记忆设置。")
    for db in ("state_5","memories_v2_1","queue_1","goals_1","thread_history_1"):
        if not (HOME/(db+".sqlite")).is_file():
            w.publish(data,["等待 Codex 初始化 "+db+"。请重启桌面客户端，完成一次普通聊天后等待复查。"])
            return 0
    section=config["section"]
    v.require(str(uuid.UUID(section))==section,"分组 ID 无效")
    w.SECTION=section
    w.pending(HOME,section)
    if updates.handle(root,state):
        return 0
    gate=v.maintain(data,section,digest)
    if gate is None:
        updates.finish(root,state,False)
        return 2 if v.load(data/"pending-update.json",{}).get("blocked") else 0
    updates.finish(root,state,True)
    lines=w.run(HOME,section,data,execute=True,accelerate=True,gate=gate)
    return int(any(w.UNKNOWN in line or "核实失败" in line for line in lines))


def worker(root):
    data=lifecycle._safe(root/"data")
    with lifecycle._safe(data/"worker.lock").open("a+b") as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            return 0
        try:
            return process(root,data)
        except Exception as e:
            w.publish(data,["已暂停本轮，保留队列。"+v.diagnostic(e)])
            return 2


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("install","upgrade","status","rollback","uninstall","run","pause","resume","updates","preflight"))
    parser.add_argument("--root",type=Path,default=Path(os.environ["LOCALAPPDATA"])/"CodexMemoryQueue")
    args=parser.parse_args()
    args.root=Path(os.path.abspath(args.root))
    if args.action=="preflight":
        import validate_upgrade
        desktop=Path(v.installed()["directory"])/"codex.exe"
        v.trusted([desktop]+[p for p in (BUNDLE/"bin").glob("*.exe") if p.name!="codex-app-server.exe"])
        # Keep cleanup tickets in the persistent worker directory if a plugin retains a file.
        data=lifecycle._safe(args.root/"data")
        v.require(BUNDLE.parent.parent==args.root and BUNDLE.parent.name.startswith("download-")
                  and data.is_dir(),"仅允许在更新暂存区预检")
        with v.probe_workspace(data) as scratch:
            validate_upgrade.regression(BUNDLE,desktop,scratch)
        return 0
    if args.action=="updates":
        return updates.menu(args.root)
    if args.action=="run":
        return worker(args.root)
    if args.action in ("pause","resume"):
        v.require(lifecycle._state(args.root/"current.json") is not None,"请先安装。")
        data=lifecycle._safe(args.root/"data")
        v.write(data/"pause.json",{"paused":args.action=="pause"})
        print("暂停后续检查，已启动的任务将继续完成。" if args.action=="pause"
              else "已恢复后续检查。原有额度和验证条件继续生效。")
        return 0
    if args.action=="install" and not (args.root/"current.json").exists():
        print("正在检查安装包。请保持窗口打开，稍后会显示授权选项。",flush=True)
    if (args.action in ("install","upgrade") and (args.root/"data/settings.json").exists()
            and not (args.root/"data/updates.json").exists()):
        choice=update_choice()
        if choice not in ("YES","LOCAL"):
            print("已取消。")
            return 0
        lifecycle._write(lifecycle._safe(args.root/"data/updates.json"),
                         {"channel":"stable" if choice=="YES" else "off"})
    if args.action=="uninstall" and input("移除助手和计划任务？输入 YES 确认 > ").strip()!="YES":
        print("已取消。")
        return 0
    print(lifecycle.manage(args.action,BUNDLE,args.root,configure))
    if args.action in ("install","upgrade","rollback"):
        print("请重启 Codex 并完成一次普通聊天。首次复验需要几分钟。双击 Status.cmd 查看进度。")
    if args.action=="status" and (args.root/"current.json").exists():
        print(updates.summary(args.root/"data"))
        report=args.root/"data/归档状态.txt"
        if v.load(args.root/"data/pause.json",{}).get("paused"):
            print("已手动暂停。双击 Resume.cmd 恢复。以下为上一次的记录。")
        if report.exists():
            import time
            print("上次状态变更",time.strftime("%Y-%m-%d %H:%M:%S",time.localtime(report.stat().st_mtime)))
        text=report.read_text("utf-8-sig") if report.is_file() else "等待首次检查。"
        try:
            cfg=lifecycle._read(report.parent/"settings.json")
            if cfg and cfg["home"]==str(HOME):
                text=w.display_report(HOME,cfg["section"],text)
        except (KeyError, OSError, ValueError, w.sqlite3.Error):
            pass  # Keep the ID-only status available when the database is busy.
        print(text)
        if any(report.parent.glob("cleanup-*.json")):
            print("有隔离测试目录尚未清理，后续检查会单独重试。")
    return 0


if __name__=="__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("操作未完成。",v.diagnostic(exc) if isinstance(exc,RpcFailure) else str(exc))
        sys.exit(2)
