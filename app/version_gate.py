"""Bounded update gate. One lock is shared with the existing queue worker."""
import json
import os
import queue
import sqlite3
import shutil
import stat
from contextlib import contextmanager
from pathlib import Path
import re
import subprocess as sp
import time
import tomllib
import uuid
import hashlib
from local_server import CLI, HOME, RpcFailure, BUNDLE

FLAGS = sp.CREATE_NO_WINDOW


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


PS = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
SCRIPT = r"""
$ErrorActionPreference="Stop"
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$p=@(Get-AppxPackage -Name OpenAI.Codex)
if($p.Count -ne 1 -or $p[0].Status -ne 'Ok' -or $p[0].SignatureKind -ne 'Store' -or
   $p[0].PackageFamilyName -ne 'OpenAI.Codex_2p2nqsd0c76g0'){ throw 'package' }
$d=Join-Path $p[0].InstallLocation 'app\resources'
$e=Join-Path $d 'codex.exe'
$old=@(Get-Process -Name codex -ErrorAction SilentlyContinue | Where-Object {
  $_.Path -like '*\WindowsApps\OpenAI.Codex_*\app\resources\codex.exe' -and $_.Path -ne $e
})
if($old.Count -gt 0){throw 'previous desktop still running'}
@{package=$p[0].Version.ToString();directory=$d}|ConvertTo-Json -Compress
"""
def shell(cmd):
    env=dict(os.environ,PSModulePath=str(PS.parent/"Modules")+";"+str(Path(os.environ["ProgramFiles"])/"WindowsPowerShell/Modules"))
    return sp.check_output([str(PS),"-NoProfile","-NonInteractive","-Command",cmd],
                           timeout=75,creationflags=FLAGS,stderr=sp.DEVNULL,env=env).decode("utf-8-sig").strip()


def load(path, default=None):
    if not path.is_file():
        return default
    return json.loads(path.read_text("utf8"))


def write(path, obj):
    tmp=path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
    with tmp.open("x",encoding="utf8") as f:
        json.dump(obj,f,ensure_ascii=False,indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,path)


def stamp(p):
    s=p.stat()
    return [s.st_size,s.st_mtime_ns,s.st_ino]


def installed():
    p=json.loads(shell(SCRIPT))
    p["cliStamp"]=stamp(CLI)
    p["appStamp"]=stamp(Path(p["directory"])/"codex.exe")
    return p


def trusted(paths):
    names=",".join("'"+str(p).replace("'","''")+"'" for p in paths)
    result=shell("$ErrorActionPreference='Stop';foreach($f in @("+names+")){"
                 "$s=Get-AuthenticodeSignature -LiteralPath $f;"
                 "if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'CN=\"?OpenAI OpCo, LLC\"?,'){throw 'unsigned'}};'OK'")
    require(result=="OK","官方签名验证失败")


def diagnostic(e):
    if isinstance(e,RpcFailure):
        return e.diagnostic()
    if type(e) is ValueError and re.fullmatch(r"[\u4e00-\u9fff，。、：0-9 A-Za-z_-]{1,125}",str(e)):
        return str(e)
    if isinstance(e,OSError):
        return f"{type(e).__name__} ({getattr(e,'winerror',None) or e.errno})"
    return type(e).__name__


def resume_later(item, message, delay):
    when=int(time.time())+delay
    item["retry_after"]=when
    item["notice"]=message+time.strftime(" %Y-%m-%d %H:%M:%S 起自动复查。",time.localtime(when))


def failed(item,e):
    stage=item.get("stage","核对版本")
    step=item.get("pilot",{}).get("step")
    reason=diagnostic(e)
    transient=isinstance(e,(OSError,sp.TimeoutExpired,queue.Empty)) or (
        isinstance(e,sqlite3.OperationalError) and getattr(e,"sqlite_errorcode",None) in
        (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED))
    if isinstance(e,RpcFailure):
        transient=e.code not in (-32601,-32602) and e.reason not in ("接口参数异常","服务请求交互")
    if type(e) is ValueError and ("内核不同" in reason or "版本变化" in reason):
        transient=True
    # A submitted turn can only resume at proof(). Never repeat a write of unknown outcome.
    if step in ("creating","starting") or stage=="启用新版本":
        transient=False
    if step=="submitted" and stage=="提交定向提取":
        stage="提交结果待核，仅查原回执"
    detail=f"{stage}失败（{reason}）。"
    count=item.get("failures",0)+1
    item.update(last_error=dict(at=int(time.time()),stage=stage,reason=reason),failures=count)
    if transient:
        resume_later(item,detail+"已保留队列。",min(300*2**min(count-1,4),3600))
    else:
        item["blocked"]=detail+"已暂停，需复核。保留队列，不自动重发。"


def clear_wait(item):
    for k in ("retry_after","notice","quota_wait","failures"):
        item.pop(k,None)


def memory_settings():
    cfg=tomllib.loads((HOME/"config.toml").read_text("utf-8-sig"))
    return (cfg.get("memories"),cfg.get("features",{}).get("memories"),
            cfg.get("model_provider"),cfg.get("openai_base_url"),cfg.get("profile"))


class Guard:
    def __init__(self,data,record):
        self.data=data
        self.record=record
        self.folder=BUNDLE
        self.files=[BUNDLE/"bin"/name for name in ("codex.exe","codex-app-server.exe",
            "codex-windows-sandbox-setup.exe","codex-code-mode-host.exe",
            "codex-command-runner.exe","codex-exec-server.exe")]
        self.stamps=[stamp(f) for f in self.files]

    def check(self):
        require(not (self.data/"suspended").exists(),"已暂停，需要人工核对")
        require(all((self.data/name).is_file() for name in ("enabled","fast-enabled")),"已停用")
        require(self.record["identity"]==installed(),"运行期间检测到版本变化")
        require(self.stamps==[stamp(f) for f in self.files],"引擎文件变化")
        settings=load(self.data/"settings.json")
        require(settings["home"]==str(HOME) and self.record["section"]==settings["section"],
                "本地目录或分组已更改")
        require(sha(self.data.parent/"current.json")==self.record["pointer"],"安装记录变化")
        require(memory_settings()==self.memory_config,"本轮记忆设置发生变化")
        return True


def _identity(path):
    s=path.lstat()
    require(stat.S_ISDIR(s.st_mode) and s.st_ino and
            not s.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "隔离目录身份异常")
    return [s.st_dev,s.st_ino,s.st_ctime_ns if not hasattr(s,"st_birthtime_ns") else s.st_birthtime_ns]


def _remove_readonly(func,path,error):
    # Only a private, read-only regular file can have its attributes reset.
    if getattr(error,"winerror",None)==5 and func in (os.unlink,os.remove):
        s=os.lstat(path)
        if (stat.S_ISREG(s.st_mode) and s.st_nlink==1 and
                not s.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT and
                s.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY):
            os.chmod(path,stat.S_IWRITE)
            func(path)
            return
    raise error


def _discard(ticket):
    # Derive the direct child from our ticket, never from a path in a JSON field.
    match=re.fullmatch(r"cleanup-([0-9a-f]{12})\.json",ticket.name)
    if not match:
        return
    folder=ticket.parent/("v-"+match[1])
    for delay in (0,0.15,0.5,1):
        try:
            if delay:
                time.sleep(delay)
            if ticket.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return
            identity=load(ticket)
            try:
                if _identity(folder)!=identity:
                    return
            except FileNotFoundError:
                ticket.unlink()
                return
            if not all(re.fullmatch(r"probe-[0-9a-f]{24}|smoke-[0-9a-f]{32}",p.name)
                       for p in folder.iterdir()):
                return
            # Do not traverse junctions or touch a live clone's Git pack.
            def fail(error):
                raise error
            for base,dirs,files in os.walk(folder,onerror=fail):
                for name in dirs+files:
                    if (Path(base)/name).lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        return
                if any(n.startswith("tmp_pack_") for n in files):
                    return
            if _identity(folder)!=identity:
                return
            shutil.rmtree(folder,onexc=_remove_readonly)
            ticket.unlink()
            return
        except OSError as exc:
            if getattr(exc,"winerror",None) not in (5,32,33,145):
                return
        except ValueError:
            return


def reap_probes(data):
    # Called under worker.lock even when the next quota check is not yet due.
    for ticket in data.glob("cleanup-*.json"):
        _discard(ticket)


@contextmanager
def probe_workspace(data):
    key=uuid.uuid4().hex[:12]
    folder=data/("v-"+key)
    ticket=data/("cleanup-"+key+".json")
    folder.mkdir()
    write(ticket,_identity(folder))
    try:
        yield folder
    finally:
        # Failed housekeeping must neither mask a test failure nor invalidate a pass.
        _discard(ticket)


def _original_trial_marker(log, key, current):
    """Recognize just the logged 1.1.0 add -> 1.2.x title migration."""
    from wait_archive import DONE, UNKNOWN, digest
    if (current.get("action") != "mark-ready" or current.get("state") != DONE
            or current.get("target") != digest("待归档版本兼容性测试（可归档）")):
        return None
    entries = [row for line in log.read_text("utf8").splitlines()
               if (row := json.loads(line)).get("key") == key]
    if len(entries) < 3 or entries[-1] != current:
        return None
    original, intent = entries[-3:-1]
    if (original.get("action") != "add" or original.get("state") != DONE
            or intent.get("state") != UNKNOWN or intent.get("action") != current["action"]
            or intent.get("target") != current["target"] or not original.get("file")
            or any(original.get(k) != intent.get(k) or original.get(k) != current.get(k)
                   for k in ("file", "finished", "proof"))):
        return None
    before, after = original.get("version"), current.get("version")
    if (type(before) is not int or type(after) is not int or before != intent.get("version")
            or (after // 1000 != before // 1000 and after != before + 1)):
        return None
    return original


def same_engine_proof(data, active, binding):
    """Carry forward a verified trial only from a pinned, identical engine.

    Still run signature/version checks and isolate the new title/queue code. A copied
    identifier, an old success alone or a different installation doesn't qualify.
    """
    import lifecycle as lc
    import validate_upgrade as trial
    from wait_archive import read_history, digest, DONE
    known = {"1.1.0":"4a69bee7f62ed4eb6276789257cb623813e04ab4eec65751652ca496fe5664a4",
             "1.2.0":"ca92bd261c6bc5cfee8fc08067a5aeecc2ab98b9f0cc9c605854fc49703e337d",
             "1.2.1":"67fd4a187a63ba065f1842cf28cb97a950197523ed172f3ad75cb1f0cd5edbbd",
             "1.2.2":"1c701d5476b25b36bebd8e57b3a839717e6bc38d639c8388db09fa5bcce68ab3"}
    state = lc._state(data.parent / "current.json")
    if not state or state["version"] != "1.2.3" or state["previous"] not in known:
        return None
    previous = state["previous"]
    old_manifest = known[previous]
    if (state["releases"].get(previous) != old_manifest
            or state["releases"].get(state["version"]) != binding["manifest"]):
        return None
    old = active.get("binding", {})
    if (not active.get("verified") or not active.get("tests")
            or old.get("manifest") != old_manifest or old.get("section") != binding["section"]
            or old.get("home") != binding["home"]):
        return None
    ident = old.get("identity", {})
    if any(ident.get(k) != binding["identity"][k] for k in ("package", "directory", "appStamp")):
        return None
    origin, verified = previous, active["verified"]
    history = read_history(data/"receipt.jsonl")
    idle = memory_settings()[0].get("min_rollout_idle_hours", 6)*3600
    p = active.get("pilot") or {}
    prior = active.get("prior_engine_trial")
    if prior is not None:
        # The earlier 1.2.x releases retained the identity of the original pilot.
        # Require its unique completed receipt and recheck the original V2
        # job against the current idle limit. Never trust a chain of flags.
        if not isinstance(prior, dict) or p:
            return None
        origin = prior.get("version")
        verified = prior.get("verified")
        origins = {"1.2.0": ("1.1.0",), "1.2.1": ("1.1.0", "1.2.0"),
                   "1.2.2": ("1.1.0", "1.2.0", "1.2.1")}
        if (origin not in origins.get(previous, ())
                or type(verified) is not int or not 0 < verified <= active["verified"]
                or prior.get("manifest") != known[origin]
                or state["releases"].get(origin) != known[origin]):
            return None
        matches = [(key, rec) for key, rec in history.items()
                   if key.startswith(prior["id"] + "/") and rec.get("finished") == prior["finished"]
                   and rec.get("state") == DONE]
        if len(matches) != 1:
            return None
        key, rec = matches[0]
        if origin == "1.1.0" and rec.get("action") == "mark-ready":
            rec = _original_trial_marker(data/"receipt.jsonl", key, rec)
            if not rec:
                return None
        evidence = rec.get("proof")
        if (not isinstance(evidence, list) or len(evidence) != 4
                or type(evidence[1]) is not int or evidence[1] <= 0):
            return None
        content_ms = rec.get("content_ms", evidence[1]*1000)
        if type(content_ms) is not int or content_ms // 1000 != evidence[1]:
            return None
        entry = key.split("/", 1)[1]
        if not re.fullmatch(r"[1-9][0-9]*", entry):
            return None
        p = dict(id=prior["id"], worker=prior["worker"], entered=int(entry),
                 version=content_ms, idle=idle, step="marked", finished=prior["finished"],
                 output=evidence[3] is not None, integration=prior["integration"])
    if (p.get("step") != "marked" or type(p.get("output")) is not bool
            or p.get("integration") != ("official-pass" if p["output"] else "no-output")
            or p.get("idle") != idle):
        return None
    prev = data.parent / "releases" / previous
    prev_files = lc._manifest(prev, old_manifest)
    now_files = lc._manifest(BUNDLE, binding["manifest"])
    def engine_files(files):
        return {n: v for n, v in files.items() if n.startswith(("bin/", "runtime/"))
                or n in ("app/local_server.py", "app/validate_upgrade.py")}
    if engine_files(prev_files) != engine_files(now_files):
        return None
    if origin != previous:
        original = lc._manifest(prev.parent / origin, known[origin])
        if engine_files(original) != engine_files(now_files):
            return None
    # The old status is only useful together with the target-bound official job
    # and the verified title operation. The user may already have archived it.
    if stamp(prev/"bin/codex.exe") != ident.get("cliStamp"):
        return None
    if trial.proof(p) != (p["finished"], p["output"]):
        return None
    if prior is None:
        rec = history.get(f"{p['id']}/{p['entered']}", {})
    sec = p["version"] // 1000
    # All eligible releases wrote suffixes. A new prefix is not historical evidence.
    action, suffix = ("add","（已提取）") if origin == "1.1.0" else ("mark-ready","（可归档）")
    if (rec.get("state") != DONE or rec.get("action") != action
            or rec.get("target") != digest("待归档版本兼容性测试"+suffix)
            or rec.get("finished") != p["finished"]
            or rec.get("proof") != ["done", sec, sec, sec if p["output"] else None]
            or (rec.get("version", -1) // 1000 != sec and rec.get("version") != p["version"]+1)):
        return None
    return dict(version=origin, manifest=known[origin], verified=verified,
                worker=p["worker"], id=p["id"], finished=p["finished"],
                integration=p["integration"])


def maintain(data, section, manifest):
    import validate_upgrade as trial
    from wait_archive import publish
    ident=installed()
    desktop=Path(ident["directory"])/"codex.exe"
    binding=dict(identity=ident,home=str(HOME),section=section,manifest=manifest)
    record=dict(**binding,pointer=sha(data.parent/"current.json"))
    gate=Guard(data,record)
    gate.memory_config=memory_settings()
    active=load(data/"active.json",{})
    pending=data/"pending-update.json"
    item=load(pending,{})
    if item.get("binding")!=binding:
        require(not item.get("pilot") or item.get("verified"),
                "有未核清的旧验证，请恢复对应版核对，禁止重复创建")
        item=dict(binding=binding)
    if active.get("binding")==binding and active.get("verified"):
        gate.check()
        return gate
    if item.get("blocked"):
        publish(data,[item["blocked"]])
        return None
    if item.get("retry_after",0)>time.time():
        publish(data,[item["notice"]])
        return None
    for key in ("retry_after","notice","quota_wait"):
        item.pop(key,None)
    def save():
        write(pending,item)
    try:
        item["stage"]="校验两端与组件"
        gate.check()
        if not item.get("tests"):
            publish(data,["正在隔离验证新版本，用户队列保持原状。"])
            trusted([desktop]+[f for f in gate.files if f.name!="codex-app-server.exe"])
            for cmd,expected in (([str(CLI),"--version"],"codex-cli 0.180.0"),
                    ([str(BUNDLE/"bin/codex-app-server.exe"),"--version"],"codex-app-server 0.180.0")):
                require(sp.check_output(cmd,creationflags=FLAGS,timeout=20).decode().strip()==expected,
                        "内核与定向程序不匹配")
            item["stage"]="隔离复验"
            with probe_workspace(data) as scratch:
                trial.regression(BUNDLE,desktop,scratch)
            gate.check()
            item["tests"]=int(time.time())
            save()
        if not item.get("verified"):
            item["stage"]="验证提前提取"
            prior=None
            if not item.get("pilot"):
                try:
                    prior=same_engine_proof(data,active,binding)
                except (ValueError, KeyError, FileNotFoundError):
                    # Missing historical evidence requires the normal fresh trial.
                    prior=None
            if prior:
                gate.check()
                item["prior_engine_trial"]=prior
                result=None
            else:
                result=trial.pilot(data,item,gate,save)
            if result:
                waiting=item.get("quota_wait")
                clear_wait(item)
                text="验证中，保留用户队列。"+result
                if waiting:
                    resume_later(item,text,900)
                    text=item["notice"]
                save()
                publish(data,[text])
                return None
            item["verified"]=int(time.time())
            save()
        gate.check()
        item["stage"]="启用新版本"
        clear_wait(item)
        write(data/"active.json",item)
        require(load(data/"active.json")==item,"启用记录读回失败")
        write(pending,{})
        return gate
    except Exception as exc:
        failed(item,exc)
        save()
        publish(data,[item.get("blocked") or item["notice"]])
        return None
