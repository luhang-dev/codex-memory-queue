"""Per-user Windows release management. The worker shares the first-byte lock."""
import base64
import hashlib
import json
import msvcrt
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import tempfile
from typing import Callable
import uuid


def _reserved(name):
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(name)
    return PureWindowsPath(name).is_reserved()


def _safe(path: Path):
    # Reject junctions and other reparse points, including broken links.
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"拒绝链接或重解析点 {part}")
    return path


def _digest(path):
    with _safe(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"v?\d{1,6}(?:\.\d{1,6}){1,3}(?:[-+][A-Za-z0-9.-]{1,40})?", value
    ) or value.endswith("."):
        raise ValueError("版本号无效")
    return value


def _manifest(folder, expected=None):
    path = folder / "SHA256SUMS"
    digest = _digest(path)
    if expected is not None and expected != digest:
        raise ValueError(f"清单已变更 {folder}")
    files = {}
    seen = {"sha256sums"}
    for line in path.read_text("utf-8-sig").splitlines():
        sha, _, rel = line.partition("  ")
        if (not re.fullmatch("[a-fA-F0-9]{64}", sha) or rel.casefold() in seen
                or any(c in rel for c in '\\:*?"<>|')
                or any(p in ("", ".", "..") or p.endswith((" ", "."))
                       or _reserved(p) for p in rel.split("/"))):
            raise ValueError(f"不安全或重复的清单项 {rel!r}")
        seen.add(rel.casefold())
        files[rel] = sha.lower()
    required = {"VERSION", "app/main.py", "app/lifecycle.py", "runtime/python.exe",
                "runtime/pythonw.exe", "bin/codex-app-server.exe"}
    if not required.issubset(files):
        raise ValueError(f"发行包缺少 {sorted(required - files.keys())}")
    files["SHA256SUMS"] = digest
    return files


def _verify(folder, files, version):
    for rel, sha in files.items():
        if _digest(folder / rel) != sha:
            raise ValueError(f"校验失败 {folder / rel}")
    if (folder / "VERSION").read_text("utf-8-sig").strip() != version:
        raise ValueError("版本目录与清单不符")
    # An unlisted executable, module or DLL could change the installed program.
    def fail(exc):
        raise exc
    for base, dirs, names in os.walk(folder, onerror=fail):
        for name in dirs:
            _safe(Path(base) / name)
        for name in names:
            if (Path(base) / name).relative_to(folder).as_posix() not in files:
                raise ValueError(f"版本目录有清单外文件 {Path(base) / name}")


def _write(path, obj):
    _safe(path)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     delete=False) as f:
        temp = Path(f.name)
        json.dump(obj, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _state(path):
    obj = _read(path)
    if obj is None:
        return None
    if not re.fullmatch("[a-f0-9]{32}", obj["owner"]):
        raise ValueError("安装标识无效")
    for version, sha in obj["releases"].items():
        _version(version)
        if not re.fullmatch("[a-f0-9]{64}", sha):
            raise ValueError("清单指纹无效")
    for version in [obj["version"], obj["previous"] or obj["version"]]:
        if _version(version) not in obj["releases"]:
            raise ValueError("找不到版本记录")
    return obj


def _read(path):
    try:
        obj = json.loads(_safe(path).read_text("utf-8-sig"))
    except FileNotFoundError:
        return None
    if not isinstance(obj, dict):
        raise ValueError(f"配置文件格式错误 {path}")
    return obj


# Task Scheduler COM. No credentials, no elevation and no shell interpolation.
# A repeating time trigger works for an existing session and subsequent logins.
_TASK = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$op = $env:CMQ_OP
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$name = "CodexMemoryQueue-$sid"
$service = New-Object -ComObject Schedule.Service
$service.Connect()
$folder = $service.GetFolder('\')
$oldTask = $null
try { $oldTask = $folder.GetTask($name) }
catch { if ($_.Exception.GetBaseException().HResult -ne -2147024894) { throw } }
if ($oldTask) {
    $d = $oldTask.Definition
    $a = $d.Actions.Item(1)
    $principal = $d.Principal.UserId
    if ($principal -ne $sid) {
        $principal = [Security.Principal.NTAccount]::new($principal).Translate(
            [Security.Principal.SecurityIdentifier]).Value
    }
    if (!$env:CMQ_PREV -or $d.RegistrationInfo.Description -cne $env:CMQ_MARK -or
        $d.Actions.Count -ne 1 -or $a.Type -ne 0 -or
        $a.Path -ne $env:CMQ_PREV -or $a.Arguments -cne $env:CMQ_PREVARGS -or
        $a.WorkingDirectory -ne $env:CMQ_BASE -or $principal -ne $sid -or
        $d.Triggers.Count -ne 1 -or $d.Triggers.Item(1).Type -ne 1 -or
        $d.Triggers.Item(1).Repetition.Interval -ne 'PT5M' -or
        $d.Principal.LogonType -ne 3 -or $d.Principal.RunLevel -ne 0) {
        throw 'Scheduled task name conflict or modified task'
    }
}
if ($op -eq 'check') {
    if (!$oldTask) { 'missing' }
    elseif (!$oldTask.Enabled) { 'disabled' }
    else { 'enabled' }
    exit 0
}
if ($op -eq 'remove') {
    if ($oldTask) { $folder.DeleteTask($name, 0) }
    exit 0
}
$d = $service.NewTask(0)
$d.RegistrationInfo.Description = $env:CMQ_MARK
$d.Principal.UserId = $sid
$d.Principal.LogonType = 3
$d.Principal.RunLevel = 0
$d.Settings.MultipleInstances = 2
$d.Settings.DisallowStartIfOnBatteries = $false
$d.Settings.StopIfGoingOnBatteries = $false
$d.Settings.StartWhenAvailable = $true
$d.Settings.ExecutionTimeLimit = 'PT0S'
$t = $d.Triggers.Create(1)
$t.StartBoundary = (Get-Date).AddMinutes(1).ToString('yyyy-MM-ddTHH:mm:ss')
$t.Repetition.Interval = 'PT5M'
$a = $d.Actions.Create(0)
$a.Path = $env:CMQ_EXE
$a.Arguments = $env:CMQ_ARGS
$a.WorkingDirectory = $env:CMQ_BASE
$flag = if ($oldTask) { 4 } else { 2 }
$null = $folder.RegisterTaskDefinition($name, $d, $flag, $sid, $null, 3)
"""


def _task(op, root, owner, previous, target=None):
    def command(version):
        if not version:
            return "", ""
        folder = root / "releases" / version
        return (str(folder / "runtime/pythonw.exe"), subprocess.list2cmdline([
            "-B", "-X", "utf8", str(folder / "app/main.py"), "run", "--root", str(root)]))
    old, oldargs = command(previous)
    exe, args = command(target)
    env = dict(os.environ, CMQ_OP=op, CMQ_BASE=str(root), CMQ_PREV=old,
               CMQ_PREVARGS=oldargs, CMQ_MARK="CodexMemoryQueue/" + owner,
               CMQ_EXE=exe, CMQ_ARGS=args)
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-EncodedCommand",
                             base64.b64encode(_TASK.encode("utf-16le")).decode("ascii")],
                            env=env, capture_output=True, encoding="utf-8", errors="replace",
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError("计划任务操作失败 " + result.stderr.strip()[:1500])
    return result.stdout.strip()


def _stage(bundle, folder, version, files):
    _safe(folder)
    if folder.exists():
        _verify(folder, files, version)
        return
    folder.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as staging:
        temp = Path(staging)
        for rel in files:
            dest = temp / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(_safe(bundle / rel), dest)
        _verify(temp, files, version)
        temp.rename(folder)


def _retire(root, releases):
    # A modified manifest no longer proves ownership of any file in that release.
    retained = []
    for version, sha in releases.items():
        folder = root / "releases" / version
        try:
            files = _manifest(folder, sha)
        except (OSError, ValueError):
            retained.append(str(folder))
            continue
        parents = {folder}
        for rel, digest in files.items():
            path = folder / rel
            try:
                if _digest(path) != digest:
                    retained.append(str(path))
                    continue
                path.unlink()
                parent = path.parent
                while parent != folder:
                    parents.add(parent)
                    parent = parent.parent
            except FileNotFoundError:
                continue
            except (ValueError, OSError):
                retained.append(str(path))
        for parent in sorted(parents, key=lambda item: len(item.parts), reverse=True):
            try:
                _safe(parent).rmdir()
            except (OSError, ValueError):
                pass
        if folder.exists():
            retained.append(str(folder))
    return retained


def _remove(root, state):
    retained = _retire(root, state["releases"])
    _safe(root / "current.json").unlink()
    return ("已卸载。已保留数据 " + str(root / "data")
            + ("\n已保留改动、额外或占用中的文件 " + "、".join(retained) if retained else ""))


def _manage(action, bundle, root, configure):
    pointer = root / "current.json"
    settings = root / "data/settings.json"
    state = _state(pointer)
    if not state and action != "install":
        if action in ("status", "uninstall"):
            return "未安装。"
        raise ValueError("请先安装。")
    owner = state["owner"] if state else uuid.uuid4().hex
    current = state["version"] if state else None
    if current and action in ("install","upgrade","rollback"):
        pending=_read(root/"data/pending-update.json") or {}
        if pending.get("pilot") and not pending.get("verified"):
            raise ValueError("正在验证专用聊天，请等原任务核清后再换版。")
    releases = dict(state["releases"]) if state else {}
    task_status = _task("check", root, owner, current)
    if action == "uninstall":
        if Path(__file__).resolve().is_relative_to(root / "releases"):
            raise ValueError("请从独立解压的发行包运行卸载，避免占用安装文件。")
        _task("remove", root, owner, current)
        return _remove(root, state)
    if action in ("rollback", "status"):
        version = current if action == "status" else state["previous"]
        if not version:
            raise ValueError("没有可回退版本。")
        folder = root / "releases" / version
        _verify(folder, _manifest(folder, releases[version]), version)
        if action == "status":
            config = "存在" if _read(settings) is not None else "缺失"
            return (f"当前版本 {current}，上个版本 {state['previous'] or '无'}，"
                    f"计划任务 {task_status}，配置{config}，数据目录 {root / 'data'}")
    else:
        version = _version(_safe(bundle / "VERSION").read_text("utf-8-sig").strip())
        files = _manifest(bundle, releases.get(version))
        folder = root / "releases" / version
        releases[version] = files["SHA256SUMS"]
    need_config = _read(settings) is None
    if need_config:
        if state:
            raise ValueError(f"请先恢复配置文件 {settings}")
    new = dict(version=version, owner=owner, releases=releases,
               previous=state["previous"] if version == current else current)
    staged = False
    if action in ("install", "upgrade"):
        staged = not folder.exists()
        _stage(bundle, folder, version, files)
    try:
        if need_config:
            config = configure(settings.parent)
            if not isinstance(config, dict):
                raise ValueError("配置无效")
            _write(settings, config)
        _write(pointer, new)
    except Exception:
        if staged:
            _retire(root, {version: releases[version]})
        raise
    try:
        _task("set", root, owner, current, version)
    except Exception:
        # RegisterTaskDefinition is atomic. If registration succeeded despite
        # a transport error, keep the matching pointer for safe recovery.
        try:
            installed = _task("check", root, owner, version) == "enabled"
        except Exception:
            installed = False
        if not installed:
            if state:
                _write(pointer, state)
            else:
                pointer.unlink()
            if staged:
                _retire(root, {version: releases[version]})
            raise
    if _task("check", root, owner, version) != "enabled":
        raise RuntimeError("计划任务没有启用，请重新运行安装。")
    if action=="rollback":
        path=root/"data/updates.json"
        opts=_read(path) or {"channel":"stable"}
        opts.update(skip=current,message="已回退，不再自动安装刚才的版本")
        opts.pop("trial",None)
        _write(path,opts)
    return f"已启用版本 {version}。登录期间每 5 分钟检查一次，数据目录 {settings.parent}"


def manage(action: str, bundle: Path, root: Path, configure: Callable) -> str:
    """Manage an installation, serializing mutations with the queue worker."""
    if action not in {"install", "upgrade", "rollback", "status", "uninstall"}:
        raise ValueError("操作无效")
    root = _safe(Path(os.path.abspath(root)))
    if root.parent == root or "%" in str(root):
        raise ValueError("无效安装路径")
    bundle = Path(os.path.abspath(bundle))
    data = _safe(root / "data")
    if action == "status" or (action != "install" and not _safe(root / "current.json").exists()):
        return _manage(action, bundle, root, configure)
    data.mkdir(parents=True, exist_ok=True)
    with _safe(data / "worker.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("程序正在处理队列或安装，请稍后再试。") from exc
        try:
            return _manage(action, bundle, root, configure)
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
