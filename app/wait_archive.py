"""Mark a verified V2 result using only official title metadata. The user archives."""
import hashlib
import json
from dataclasses import dataclass
import msvcrt
import os
import sqlite3
import sys
import time
import tomllib
import uuid
from contextlib import closing
from pathlib import Path
from local_server import HOME, Server

SECTION = None  # Bound once by the worker after reading this installation.
NAME = "待归档"
SUFFIX = "（已提取）"
READY = "官方已提取，待标记"
DONE = "已标记，等待手动归档"
STALE = "有新内容，待撤销原标记"
CLEARED = "已撤销旧标记，等待新版提取"
RECOVER = "待核对上次标题操作"
UNKNOWN = "标题操作结果不确定，不重复提交，请核查"
MANUAL = "保留手改标题"
LEGACY = "旧归档回执未结或已恢复，保留，需重新排队请移出再移入"
BUSY = "官方仍占用聊天，等待释放"
OPEN = "写入锁仍被打开"
CANCEL = "已移出或状态已变化"
SUBMIT = "可交给官方 V2 提取"


def connect(home, files=()):
    def uri(name):
        return (home / (name + ".sqlite")).as_uri() + "?mode=ro"
    db = sqlite3.connect(uri("state_5"), uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    try:
        for alias, name in files:
            db.execute(f"ATTACH DATABASE ? AS {alias}", (uri(name),))
        db.execute("pragma query_only=1")
        db.execute("begin")
        return db
    except Exception:
        db.close()
        raise


def pending(home, section):
    with closing(connect(home)) as db:
        if not db.execute("select 1 from thread_sections where id=? and name=?",
                          (section, NAME)).fetchone():
            raise ValueError("分组缺失或已改名，自动处理暂停")
        return [r[0] for r in db.execute(
            "select id from threads where thread_section_id=? and archived=0 order by section_entered_at_ms",
            (section,))]


def rollout_in(path, directory, tid):
    """Check the actual file and its directory ancestry, preserving the DB path for V2."""
    if not path.is_absolute() or ".." in path.parts or tid not in path.name:
        return False
    try:
        # Windows may keep the extended prefix on just one side of resolve().
        # Directory identity handles both spellings without trusting a string prefix.
        resolved = path.resolve(strict=True)
        root = directory.resolve(strict=True)
        if (not root.is_dir() or not resolved.is_file() or resolved.name != path.name
                or not resolved.samefile(path)):
            return False
        return any(parent.samefile(root) for parent in resolved.parents)
    except (OSError, ValueError, RuntimeError):
        return False


def digest(name):
    return hashlib.sha256(name.encode("utf8")).hexdigest()


@dataclass(frozen=True)
class Check:
    key: str
    version: int
    entered: int
    path: str
    name: str
    file: tuple
    finished: int | None
    proof: tuple
    children: tuple

    @property
    def request(self):
        return self.key.split("/")[0], self.version, self.entered, self.path


def decision(home, section, tid, now, history, *, intake=False):
    cfg = tomllib.loads((home / "config.toml").read_text(encoding="utf-8-sig"))
    mem = cfg.get("memories", {})
    if (cfg.get("features", {}).get("memories") is not True or mem.get("version") != "v2"
            or mem.get("generate_memories",True) is not True):
        return "请检查官方 V2 开关", None
    if str(uuid.UUID(tid)) != tid:
        raise ValueError("聊天标识无效")
    with closing(connect(home, (("m", "memories_v2_1"), ("g", "goals_1"), ("q", "queue_1")))) as db:
        row = db.execute("""
            select t.updated_at, t.updated_at_ms, t.memory_mode, t.thread_source, t.source,
                   t.attached_thread_parent_id, t.section_entered_at_ms, t.is_pinned,
                   t.rollout_path, length(trim(t.preview))>0 as visible,
                   case when t.history_mode='paginated' then t.name
                        when t.history_mode='legacy' and trim(t.title) != trim(t.preview) then t.title end as name,
                   j.status, j.input_watermark, j.last_success_watermark, j.finished_at,
                   j.retry_at, j.retry_remaining, j.lease_until,
                   (select source_updated_at from m.stage1_outputs where thread_id=t.id) as output_version
            from threads t join thread_sections s on t.thread_section_id=s.id
            left join m.jobs j on j.job_key=t.id and j.kind='memory_stage1'
            where t.id=? and s.id=? and s.name=? and t.archived=0""", (tid, section, NAME)).fetchone()
        if row is None:
            return CANCEL, None
        stamp = row["section_entered_at_ms"]
        if not stamp or stamp > now * 1000:
            return "移入时间异常", None
        key = f"{tid}/{stamp}"
        last = history.get(key)
        if last and last.get("action") not in ("add", "clear"):
            return LEGACY, None
        if (row["source"] not in ("vscode", "cli") or row["thread_source"] not in ("user", None)
                or row["attached_thread_parent_id"] or row["is_pinned"] or not row["visible"]):
            return "非普通本机主聊天或已置顶，保留", None
        if row["memory_mode"] != "enabled":
            return "本聊天未允许记忆提取，保留", None
        updated = row["updated_at"]
        if not row["updated_at_ms"] or row["updated_at_ms"] // 1000 != updated or updated > now:
            return "最后更新时间不一致，保留", None
        if now * 1000 - stamp < 90000:
            return "刚移入，留出撤销时间", None
        path = Path(row["rollout_path"])
        if not rollout_in(path, home / "sessions", tid):
            return "聊天路径异常", None
        if (home / "archived_sessions" / path.name).exists():
            return "归档位置已有同名文件，保留", None
        stat = path.stat()
        if stat.st_mtime_ns // 1_000_000_000 > updated:
            return "文件比官方处理记录更新，等待核实", None
        family = db.execute("""
            with recursive tree(id) as (
                select ? union select e.child_thread_id from thread_spawn_edges e
                    join tree on tree.id=e.parent_thread_id)
            select tree.id,t.archived,t.thread_source,t.updated_at_ms,t.thread_section_id,t.is_pinned,t.rollout_path,
                   exists(select 1 from q.queued_items where thread_id=tree.id) as queued,
                   exists(select 1 from g.thread_goals where thread_id=tree.id and status not in
                          ('complete','paused','blocked')) as active
            from tree left join threads t on tree.id=t.id order by tree.id""", (tid,)).fetchall()
        children = []
        for child in family:
            if child["queued"] or child["active"]:
                return "仍有排队消息或进行中的目标", None
            if child["archived"] is None:
                return "关联线程状态不明", None
            if child["id"] == tid or child["archived"]:
                continue
            if (child["thread_source"] != "subagent" or child["thread_section_id"] or child["is_pinned"]
                    or not child["updated_at_ms"] or child["updated_at_ms"] > row["updated_at_ms"]):
                return "有关联聊天需要单独核实", None
            child_path = Path(child["rollout_path"])
            if (not rollout_in(child_path, home / "sessions", child["id"])
                    or (home / "archived_sessions" / child_path.name).exists()):
                return "子线程文件需核实", None
            children.append((child["id"], child["updated_at_ms"]))
        check = Check(key, row["updated_at_ms"], stamp, row["rollout_path"],
                      (row["name"] or "").strip(), (stat.st_ino, stat.st_size, stat.st_mtime_ns),
                      row["finished_at"], (row["status"], row["input_watermark"],
                      row["last_success_watermark"], row["output_version"]), tuple(children))
        # A title write can advance the millisecond cursor. Only a verified receipt
        # for this entry and this exact file can explain the post-write cursor.
        stable = now * 1000 - check.version >= 90000
        owned = False
        if last:
            matches = last["target"] == digest(check.name)
            same_file = tuple(last["file"]) == check.file
            if last["state"] == UNKNOWN:
                return (RECOVER, check) if matches else (UNKNOWN, None)
            if last["state"] not in (DONE, STALE, CLEARED):
                return UNKNOWN, None
            if same_file and not matches and last["state"] == DONE:
                return MANUAL, None
            owned = last["state"] in (DONE, STALE) and matches
            if owned and last["state"] == DONE and same_file and last["version"] == check.version:
                return DONE, None
        covered = (row["status"] == "done" and row["input_watermark"] == updated
                   and row["last_success_watermark"] == updated and (row["finished_at"] or 0) >= updated)
        # A later write within the same second cannot reuse a witnessed old result.
        if last and (not same_file or last["state"] == CLEARED) and last["finished"] == check.finished:
            covered = False
        if owned and not covered:
            if stable:
                return STALE, check
            return "有新内容，等待聊天稳定后撤销标记", None
        if row["status"] == "running" and (row["lease_until"] or 0) > now:
            return "官方提取中", None
        if row["status"] == "failed":
            return "官方提取失败，等官方重试", None
        if not covered:
            if now - updated > mem.get("max_rollout_age_days", 10) * 86400:
                return "已超过官方回看期，未取得最新成功记录，保留", None
            if (row["last_success_watermark"] or 0) >= updated or (row["output_version"] or 0) >= updated:
                return "官方记录不一致，暂停并保留", None
            if (row["input_watermark"] or 0) >= updated:
                if (row["retry_at"] or 0) > now or (row["retry_remaining"] or 0) <= 0:
                    return "官方任务处于退避期或重试已用完，保留", None
            if not intake:
                if now - updated < mem.get("min_rollout_idle_hours", 6) * 3600:
                    return "等待聊天空闲", None
                return "等待官方处理最新内容", None
            if not stable:
                return "最近又有更新，等待聊天稳定", None
            return SUBMIT, check.request
        if row["output_version"] not in (None, updated):
            return "官方输出版本不一致，保留", None
        if not check.name:
            return "未取得正式标题，保留，命名后复核", None
        if not stable:
            return "最近又有更新，等待聊天稳定", None
        return READY, check


def append(log, receipt, state, **changes):
    item = dict(receipt, state=state, at=int(time.time()), **changes)
    with log.open("a", encoding="utf8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def writer_owners(home, tid):
    """Restart Manager observation only. None means uncertain, () means clear."""
    import ctypes as c
    from ctypes import wintypes as wt

    class Process(c.Structure):
        _fields_ = [("pid", wt.DWORD), ("started", wt.FILETIME)]

    class Info(c.Structure):
        _fields_ = [("process", Process), ("name", wt.WCHAR*256), ("service", wt.WCHAR*64),
                    ("type", wt.DWORD), ("flags", wt.DWORD), ("session", wt.DWORD), ("restart", wt.BOOL)]

    path = home / "thread-writer-locks" / (str(uuid.UUID(tid)) + ".lock")
    try:
        path.stat()
    except FileNotFoundError:
        return ()
    except OSError:
        return None
    try:
        rm = c.WinDLL("rstrtmgr", winmode=0x800)
        session = wt.DWORD()
        if rm.RmStartSession(c.byref(session), 0, c.create_unicode_buffer(33)):
            return None
        try:
            files = (wt.LPCWSTR * 1)(str(path))
            if rm.RmRegisterResources(session, 1, files, 0, None, 0, None):
                return None
            needed, count, reason = wt.UINT(), wt.UINT(1), wt.DWORD()
            info = Info()
            if rm.RmGetList(session, c.byref(needed), c.byref(count), c.byref(info), c.byref(reason)):
                return None
            if count.value == 0:
                return ()
            if count.value != 1 or needed.value > 1:
                return None
            kernel = c.WinDLL("kernel32", winmode=0x800)
            kernel.OpenProcess.restype = wt.HANDLE
            handle = wt.HANDLE(kernel.OpenProcess(0x1000, False, info.process.pid))  # query only
            if not handle:
                return None
            try:
                times = [wt.FILETIME() for _ in range(4)]
                size = wt.DWORD(32768)
                buf = c.create_unicode_buffer(size.value)
                if (not kernel.GetProcessTimes(handle, *map(c.byref, times))
                        or bytes(times[0]) != bytes(info.process.started)
                        or not kernel.QueryFullProcessImageNameW(handle, 0, buf, c.byref(size))):
                    return None
                return (Path(buf.value),)
            finally:
                kernel.CloseHandle(handle)
        finally:
            rm.RmEndSession(session)
    except (OSError, AttributeError):
        return None


def writer_open(home, tid):
    return writer_owners(home, tid) != ()


def desktop_owner(owners, desktop):
    # AppX can register under C: while Windows reports the same executable on D:.
    try:
        return bool(desktop and owners and len(owners)==1 and owners[0].samefile(desktop))
    except OSError:
        return False


def completed_turn(home, tid, before):
    # A separate app-server sees "notLoaded" even if the desktop is generating.
    # Use only shared turn metadata. The newest turn and projection must be durable.
    main = tid == before.request[0]
    version = before.version if main else dict(before.children).get(tid)
    try:
        with closing(connect(home, (("h", "thread_history_1"),))) as db:
            row = db.execute("""
                select u.status, u.completed_at, u.rollout_end_byte_offset, p.next_rollout_byte_offset,
                       t.rollout_path, t.section_entered_at_ms, t.thread_source, t.thread_section_id
                from threads t join h.thread_turns u on t.id=u.thread_id
                join h.thread_history_projection_state p on t.id=p.thread_id
                where t.id=? and t.history_mode='paginated' and t.archived=0 and t.updated_at_ms=?
                order by u.rollout_ordinal desc limit 1""",
                (tid, version)).fetchone()
            if not row or row[0] != "completed" or not 0 < (row[1] or 0) <= version // 1000:
                return False
            if main:
                if row[4] != before.path or row[5] != before.entered:
                    return False
                size = before.file[1]
            else:
                path = Path(row[4])
                if row[6] != "subagent" or row[7] or not rollout_in(path, home / "sessions", tid):
                    return False
                stat = path.stat()
                if stat.st_mtime_ns // 1_000_000_000 > version // 1000:
                    return False
                size = stat.st_size
            return 0 < (row[2] or 0) <= row[3] == size
    except (sqlite3.Error, TypeError, OSError):
        return False


def wait_reason(home, tid, before, desktop=None):
    for ident in [tid] + [child for child, _ in before.children]:
        owners = writer_owners(home, ident)
        if owners == ():
            continue
        # The qualified desktop may keep an idle recorder. The native paginated
        # name-only patch does not take or modify its writer lock or rollout.
        if desktop_owner(owners, desktop) and completed_turn(home, ident, before):
            continue
        who = "主聊天" if ident == tid else "子线程 " + ident
        return who + "的" + OPEN + "，暂不能确认可安全标记，后续自动复核。"
    return None


def listed(client, tid, section, check):
    # The native listing applies the unarchived and section filters before paging.
    rows = client.call("thread/list", dict(includedThreadIds=[tid], sectionId=section,
                       archived=False, useStateDbOnly=True, modelProviders=[]))["data"]
    if len(rows) != 1:
        return False
    row = rows[0]
    group = row.get("section") or {}
    return (row["id"] == tid and group.get("id") == section and group.get("name") == NAME
            and row.get("sectionEnteredAt") == check.entered // 1000
            and row.get("updatedAt") == check.version // 1000
            and row.get("status", {}).get("type") in ("notLoaded", "idle")
            and row.get("name") == check.name)


def confirm(client, home, section, tid, log, receipt, clock):
    # An exception/timeout may follow a committed rename. Resolve by reading,
    # never by replaying an ambiguous request. Never record the title itself.
    def current():
        return decision(home, section, tid, clock(), {receipt["key"]: receipt})
    status, after = current()
    if status != RECOVER or not listed(client, tid, section, after) or current() != (status, after):
        return UNKNOWN
    if receipt["action"] == "add" and (tuple(receipt["file"]) != after.file
            or receipt["finished"] != after.finished or tuple(receipt["proof"]) != after.proof):
        # The name did land, but new content preempted confirmation. Retain the
        # original fingerprint so the next safe check can revoke just our suffix.
        append(log, receipt, STALE)
        return STALE
    state = DONE if receipt["action"] == "add" else CLEARED
    append(log, receipt, state, version=after.version, file=after.file)
    return state


def try_mark(home, section, tid, history, log, server=Server, clock=time.time, gate=None, expected=None):
    if home == HOME and gate is None:
        raise RuntimeError("版本未核准")
    if gate:
        gate.check()
    status, before = decision(home, section, tid, clock(), history)
    if status not in (READY, STALE, RECOVER):
        return status
    if expected is not None and (status != READY or before.request != expected):
        return CANCEL
    desktop = Path(gate.record["identity"]["directory"]) / "codex.exe" if gate else None
    waiting = wait_reason(home, tid, before, desktop)
    if waiting:
        return waiting
    with server(home) as client:
        if gate:
            gate.check()
        if not listed(client, tid, section, before):
            return CANCEL
        if status == RECOVER:
            return confirm(client, home, section, tid, log, history[before.key], clock)
        if status == STALE:
            target = before.name.removesuffix(SUFFIX)
            if not target or target == before.name:
                return MANUAL
            action = "clear"
        else:
            if before.name.endswith(SUFFIX):
                # User-supplied suffixes never establish ownership.
                previous = history.get(before.key)
                if previous and previous["state"] in (DONE, STALE) and previous["target"] == digest(before.name):
                    if decision(home, section, tid, clock(), history) != (status, before):
                        return CANCEL
                    append(log, previous, DONE, version=before.version, file=before.file,
                           finished=before.finished, proof=before.proof)
                    return DONE
                return "官方已提取，保留已有后缀"
            target = before.name + SUFFIX
            action = "add"
        if wait_reason(home, tid, before, desktop):
            return BUSY
        if decision(home, section, tid, clock(), history) != (status, before):
            return CANCEL
        receipt = dict(key=before.key, version=before.version, action=action, file=before.file,
                       finished=before.finished, proof=before.proof, target=digest(target), state=UNKNOWN)
        append(log, receipt, UNKNOWN)
        # name/set has no conditional-write parameter. Minimize the gap after fsync.
        if ((home == HOME and not (log.parent / "enabled").is_file()) or
                decision(home, section, tid, clock(), history) != (status, before)):
            append(log, receipt, CANCEL)
            return CANCEL
        try:
            client.call("thread/name/set", {"threadId": tid, "name": target})
        except Exception as exc:
            if "already has an active writer" in str(exc):
                append(log, receipt, BUSY)
                return BUSY
            return UNKNOWN
        return confirm(client, home, section, tid, log, receipt, clock)


def read_history(log):
    history = {}
    prior = {}
    if log.exists():
        for line in log.read_text(encoding="utf8").splitlines():
            item = json.loads(line)
            key = item["key"]
            if item["state"] in (BUSY, CANCEL):
                history.pop(key, None)
                if key in prior:
                    history[key] = prior.pop(key)
                continue
            if item["state"] == UNKNOWN and key in history:
                prior[key] = history[key]
            else:
                prior.pop(key, None)
            history[key] = item
    return history


def publish(root, lines):
    report = root / "归档状态.txt"
    text = "\n".join(lines) + "\n"
    if report.exists() and report.read_text(encoding="utf-8-sig") == text:
        return
    tmp = report.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8-sig")
    os.replace(tmp, report)


def run(home, section, root, execute=False, accelerate=False, gate=None):
    if execute and home==HOME and not gate:
        raise RuntimeError("版本未核准")
    log = root / "receipt.jsonl"
    history = read_history(log)
    lines = []
    candidates = []
    for tid in pending(home, section):
        try:
            result, request = decision(home, section, tid, time.time(), history, intake=accelerate)
            if result in (READY, STALE, RECOVER):
                if execute:
                    result = try_mark(home, section, tid, history, log, gate=gate)
                else:
                    desktop = None
                    if gate:
                        desktop = Path(gate.record["identity"]["directory"]) / "codex.exe"
                    result = wait_reason(home, tid, request, desktop) or result
                if execute and result == CLEARED:
                    # Revoking our stale suffix must not cost a queue cycle. A rename can
                    # change the version, so re-evaluate rather than reuse the old request.
                    result, request = decision(home, section, tid, time.time(), read_history(log), intake=accelerate)
            if execute and result == SUBMIT:
                candidates.append((len(lines), request))
        except Exception as exc:
            result = "核实失败，暂停此条 " + type(exc).__name__
        lines.append(f"{tid}  {result}")
    if candidates:
        from fast_intake import process
        process(home, section, root, candidates, lines, gate)
    lines = lines or ["待归档分组当前为空。"]
    if execute:
        records = [k.split("/")[0] + "  " + v["state"]
                   for k, v in read_history(log).items() if v.get("action")]
        if records:
            lines += ["", "最近标题操作记录"] + records[-15:]
        publish(root, lines)
    return lines
