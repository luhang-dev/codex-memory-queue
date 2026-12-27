"""Evaluate archive readiness separately from early V2 intake. Only the user archives."""
import hashlib
import json
from dataclasses import dataclass, replace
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
from rollout_files import resolve_rollout

SECTION = None  # Bound once by the worker after reading this installation.
NAME = "待归档"
OLD_SUFFIX = "（已提取）"
PREFIX = "（可归档）"
REVIEW_PREFIX = "（需核查）"
MARKS = (OLD_SUFFIX, PREFIX, REVIEW_PREFIX)
# A match requires the full recorded title, a known action and the correct end.
# Reverting to an earlier helper leaves the new actions unrecognized and safe.
PLACEMENTS = {"add": (OLD_SUFFIX, False), "mark-ready": (PREFIX, False),
              "mark-review": (REVIEW_PREFIX, False), "prefix-ready": (PREFIX, True),
              "prefix-review": (REVIEW_PREFIX, True)}
REMOVALS = ("clear", "remove-mark", "remove-prefix")
EXCLUDED = {"disabled": "该条关闭了记忆，不参加记忆处理",
            "polluted": "官方因外部上下文保护将该条排除，不参加记忆处理"}
NATURAL = "等待官方自然处理，不主动提取"
EXPIRED_AI = "AI 创建的独立聊天已过官方回看期，最新内容未提取，不再等待"
READY = "已核实可归档，待标记"
REVIEW = "等待标注需核查"
REVIEWED = "已标注需核查"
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


def has_marker(name):
    return name.startswith(MARKS) or name.endswith(MARKS)


def split_owned(name, item):
    """Only remove an exact helper-owned edge, never search/replace title text."""
    if item.get("target") != digest(name) or item.get("action") not in PLACEMENTS:
        return None
    mark, front = PLACEMENTS[item["action"]]
    if item.get("prefix" if front else "suffix", mark) != mark:
        return None
    base = name.removeprefix(mark) if front else name.removesuffix(mark)
    if (base == name or not base.strip() or has_marker(base)
            or ("base" in item and item["base"] != digest(base))):
        return None
    return mark, front


def checked_file(home, tid, declared, mode):
    """Keep the declared path for V2. A compressed file needs a logical size."""
    physical, size = resolve_rollout(home, declared, tid)
    if physical.suffix == ".zst" and mode == "paginated":
        with closing(connect(home, (("u", "thread_history_1"),))) as db:
            meta = db.execute("""select p.next_rollout_byte_offset, t.rollout_end_byte_offset
                    from u.thread_history_projection_state p
                    join u.thread_turns t on t.thread_id=p.thread_id
                    where p.thread_id=? order by t.rollout_ordinal desc limit 1""", (tid,)).fetchone()
        if not meta or meta[0] != size or not 0 < (meta[1] or 0) <= size:
            raise ValueError("压缩聊天投影不完整")
    return physical, size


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
    mode: str
    early: bool
    content_ms: int
    discarded: int
    owned: str | None
    reason: str = ""
    retry_early: bool = False
    preview: str = ""
    source: str | None = None
    child_files: tuple = ()
    deadline_ms: int | None = None
    expired: bool = False
    proof_lost: bool = False
    front: bool = False

    @property
    def base(self):
        if not self.owned:
            return self.name or self.preview
        return self.name.removeprefix(self.owned) if self.front else self.name.removesuffix(self.owned)

    @property
    def request(self):
        return self.key.split("/")[0], self.version, self.entered, self.path


def decision(home, section, tid, now, history, *, intake=False, desktop=None):
    status, check = assess(home, section, tid, now, history, intake=intake, desktop=desktop)
    if status == SUBMIT:
        return status, check.request
    return status, check if status in (READY, REVIEW, STALE, RECOVER) else None


@dataclass(frozen=True)
class NeedsReview:
    reason: str


def natural_deadline(row, check, mem, now):
    """Only a clean, explicitly agent-created standalone conversation can age out."""
    if (check.source != "agent_created_thread" or check.early or check.mode != "enabled"
            or check.proof_lost or check.discarded):
        return None
    status, water, success, output = check.proof
    if status is None:
        if any(v is not None for v in (water, success, output, check.finished)):
            return None
    elif status == "done":
        # An older valid result may exist, but must never attest to the latest content.
        if (type(water) is not int or water != success or not 0 < water < check.content_ms // 1000
                or output not in (None, water) or type(check.finished) is not int
                or not water <= check.finished <= now):
            return None
    else:
        return None
    if (row["lease_until"] or 0) > now or (row["retry_at"] or 0) > now:
        return None
    days = mem.get("max_rollout_age_days", 10)
    if type(days) is not int or not 0 <= days <= 90:
        return None
    # The V2 query still accepts the exact boundary. Use the official millisecond
    # timestamp, including its possible 1 ms advancement during a title update.
    return check.version + days * 86_400_000


def memory_result(row, check, mem, now, intake):
    """Classify memory evidence. Only the final branch may suggest an early request."""
    status, water, success, output = check.proof
    mode = check.mode
    updated = check.content_ms // 1000
    current = check.version // 1000
    if status == "running":
        if (row["lease_until"] or 0) > now:
            return "官方提取中"
        return NeedsReview("官方任务占用已过期，结果未确认")
    if mode in EXCLUDED:
        return READY
    if mode != "enabled":
        return NeedsReview("记忆模式未知，请检查此聊天的设置")
    if any(v is not None and (not isinstance(v, int) or v < 0 or v > now)
           for v in (water, success, output, check.finished)):
        return NeedsReview("官方时间异常")
    if status == "done" and water == success and water in (updated, current):
        if output not in (None, water):
            return NeedsReview("官方输出版本不一致")
        if not check.finished or check.finished < water or check.finished <= check.discarded:
            return NeedsReview("官方成功记录未覆盖当前内容")
        return READY
    if (success or 0) >= updated or (output or 0) >= updated:
        return NeedsReview("官方记录不一致")
    if check.proof_lost:
        return NeedsReview("原有的官方成功回执已失效，请核对记忆设置")
    if check.expired and check.deadline_ms is not None and check.deadline_ms == natural_deadline(row, check, mem, now):
        return READY
    if check.deadline_ms is not None:
        return NATURAL
    if int(now * 1000) > check.version + mem.get("max_rollout_age_days", 10) * 86_400_000:
        return NeedsReview("已超过官方回看期")
    if status == "failed":
        return "官方提取失败，等官方重试"
    if (water or 0) >= updated:
        if status == "error":
            if (row["retry_remaining"] or 0) <= 0:
                return NeedsReview("官方提取失败，重试已用完")
            return "官方提取失败，等官方重试"
        if (row["retry_at"] or 0) > now:
            return "官方任务处于退避期，等待复查"
        if (row["retry_remaining"] or 0) <= 0:
            return NeedsReview("官方重试已用完")
    if not check.early:
        return NATURAL
    if not intake:
        if now - updated < mem.get("min_rollout_idle_hours", 6) * 3600:
            return "等待聊天空闲"
        return "等待官方处理最新内容"
    return SUBMIT


def overdue(check, now, mem):
    # A late move or a follow-up restarts the wait. A metadata-only rename does not.
    return now >= max(check.entered / 1000 + 24 * 3600,
                      check.content_ms / 1000 + (mem.get("min_rollout_idle_hours", 6) + 12) * 3600)


def assess(home, section, tid, now, history, *, intake=False, desktop=None):
    cfg = tomllib.loads((home / "config.toml").read_text(encoding="utf-8-sig"))
    mem = cfg.get("memories", {})
    if (cfg.get("features", {}).get("memories") is not True or mem.get("version") != "v2"
            or mem.get("generate_memories",True) is not True):
        return "请检查官方 V2 开关", None
    if str(uuid.UUID(tid)) != tid:
        raise ValueError("聊天标识无效")
    with closing(connect(home, (("m", "memories_v2_1"), ("g", "goals_1"), ("q", "queue_1")))) as db:
        row = db.execute("""
            select t.updated_at, t.updated_at_ms, t.memory_mode, t.thread_source, t.source, t.history_mode,
                   t.attached_thread_parent_id, t.section_entered_at_ms, t.is_pinned,
                   t.rollout_path, t.preview as preview, length(trim(t.preview))>0 as visible,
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
        if last and last.get("action") not in PLACEMENTS and last.get("action") not in REMOVALS:
            return LEGACY, None
        if row["is_pinned"]:
            return "已置顶，取消置顶后自动复查", None
        if row["attached_thread_parent_id"] or row["thread_source"] == "subagent":
            return "附属线程，请在对应主聊天核查，不单独处置", None
        if row["source"] not in ("vscode", "cli") or not row["visible"]:
            return "无法确认是本机独立聊天，需核查来源", None
        if row["thread_source"] not in ("user", None, "agent_created_thread", "voice_chat", "chatgpt_handoff"):
            return "暂不支持此类会话，需核查来源", None
        updated = row["updated_at"]
        if not row["updated_at_ms"] or row["updated_at_ms"] // 1000 != updated or updated > now:
            return "最后更新时间不一致，保留", None
        if now * 1000 - stamp < 90000:
            return "刚移入，留出撤销时间", None
        declared = Path(row["rollout_path"])
        if (home / "archived_sessions" / declared.name).exists():
            return "归档位置已有同名文件，保留", None
        try:
            path, _ = checked_file(home, tid, declared, row["history_mode"])
        except (OSError, ValueError, sqlite3.Error):
            return "聊天路径异常", None
        stat = path.stat()
        if stat.st_mtime_ns // 1_000_000_000 > updated:
            return "文件比官方处理记录更新，等待核实", None
        family = db.execute("""
            with recursive tree(id) as (
                select ? union select e.child_thread_id from thread_spawn_edges e
                    join tree on tree.id=e.parent_thread_id)
            select tree.id,t.archived,t.thread_source,t.updated_at_ms,t.thread_section_id,t.is_pinned,t.rollout_path,t.history_mode,
                   exists(select 1 from q.queued_items where thread_id=tree.id) as queued,
                   exists(select 1 from g.thread_goals where thread_id=tree.id and status not in
                          ('complete','paused','blocked')) as active
            from tree left join threads t on tree.id=t.id order by tree.id""", (tid,)).fetchall()
        children, child_files = [], []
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
            try:
                child_path, child_size = checked_file(home, child["id"], Path(child["rollout_path"]),
                                                      child["history_mode"])
                child_stat = child_path.stat()
            except (OSError, ValueError, sqlite3.Error):
                return "子线程文件需核实", None
            child_files.append((str(child_path), child_stat.st_ino, child_stat.st_size,
                                child_stat.st_mtime_ns, child_size))
            children.append((child["id"], child["updated_at_ms"]))
        stat_key = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
        name = (row["name"] or "").strip()
        proof = (row["status"], row["input_watermark"], row["last_success_watermark"], row["output_version"])
        ms = row["updated_at_ms"]
        content_ms, discarded = ms, 0
        owned, front = None, False
        matches = last is not None and last.get("target") == digest(name)
        same_file = last is not None and tuple(last.get("file", ())) == stat_key
        if last and matches and last["state"] in (DONE, STALE, REVIEWED):
            placed = split_owned(name, last)
            if not placed:
                return UNKNOWN, None
            owned, front = placed
        if last and last["state"] != UNKNOWN:
            if last["state"] not in (DONE, STALE, CLEARED, REVIEWED):
                return UNKNOWN, None
            if matches and same_file and last["version"] == ms:
                content_ms = last.get("content_ms", ms)
                # The old add receipt recorded only the cursor *after* renaming.
                if (last["action"] == "add" and last["state"] == DONE
                        and tuple(last["proof"]) == proof and last["finished"] == row["finished_at"]
                        and proof[1] is not None and ms == (proof[1] + 1) * 1000):
                    content_ms = ms - 1
                if not 0 < content_ms <= ms:
                    return UNKNOWN, None
            # A same-second content change cannot inherit the previous success.
            # Never carry a bad timestamp or a failed result onto a newer watermark.
            old_water = last.get("content_ms", last["version"]) // 1000
            if old_water == content_ms // 1000:
                discarded = last.get("discarded", 0)
            prior = last["proof"]
            if (not same_file and prior[0] == "done" and prior[1] == prior[2] == content_ms // 1000
                    and 0 < (last.get("finished") or 0) <= now):
                discarded = max(discarded, last["finished"])
        early = row["thread_source"] in ("user", None)
        legacy = row["history_mode"] == "legacy"
        # The native legacy name operation re-indexes the rollout. A source
        # can go missing during that write. Never promote a known natural-only
        # chat to early intake merely because its source is now absent.
        if legacy and row["thread_source"] is None and last and (
                last.get("early") is False or
                ("early" not in last and last["action"] == "mark-review")):
            early = False
        preview = (row["preview"] or "") if not name and row["history_mode"] == "paginated" else ""
        lost = bool(last and same_file and row["thread_source"]=="agent_created_thread"
                    and (last.get("proof_lost") or (last.get("mode")=="enabled"
                    and last.get("state") == DONE and not last.get("expired")
                    and last.get("proof", [None])[0]=="done"))
                    and not (proof[0]=="done" and proof[1]==proof[2] and proof[1] in
                             (content_ms // 1000, ms // 1000)))
        check = Check(key, ms, stamp, row["rollout_path"], name, stat_key,
                      row["finished_at"], proof, tuple(children), row["memory_mode"],
                      early, content_ms, discarded, owned, preview=preview,
                      source=row["thread_source"], child_files=tuple(child_files), proof_lost=lost,
                      front=front)
        deadline = natural_deadline(row, check, mem, now)
        if deadline is not None:
            check = replace(check, deadline_ms=deadline, expired=int(now*1000) > deadline)
        # For legacy history the native rename reconciles memory_mode from
        # disk, potentially undoing a SQLite-only exclusion. This guard covers
        # adding, replacing, removing and recovering a marker alike.
        if legacy and check.mode != "enabled":
            if check.mode not in EXCLUDED:
                return "需核查 · 旧格式聊天的记忆模式未知，保留原标题", None
            if now * 1000 - content_ms < 90000:
                return "最近又有更新，等待聊天稳定", None
            if last and last["state"] == UNKNOWN:
                return UNKNOWN, None
            result = memory_result(row, check, mem, now, intake)
            if isinstance(result, NeedsReview):
                return "需核查 · " + result.reason, None
            if result != READY:
                return result, None
            waiting = wait_reason(home, tid, check, desktop)
            if waiting:
                return waiting, None
            return "可归档 · " + EXCLUDED[check.mode] + "。旧格式仅显示状态，保留原标题", None
        if (legacy and last and last.get("mode") in EXCLUDED and same_file
                and last["state"] in (STALE, UNKNOWN)):
            return "需核查 · 旧格式聊天改名时记忆模式变化，暂停此条提取，请核对设置", None
        if last and last["state"] == UNKNOWN:
            return (RECOVER, check) if matches else (UNKNOWN, None)
        manual = False
        if last and same_file and not matches and last["state"] in (DONE, REVIEWED):
            # A removed marker on the very same base is an intentional opt-out.
            # A different base belongs to the new author. Never restore our old title.
            prior, was_front = PLACEMENTS.get(last["action"], ("", False))
            former = prior + check.base if was_front else check.base + prior
            if has_marker(check.base) or (prior and last.get("target") == digest(former)):
                manual = True
        if now * 1000 - content_ms < 90000:
            if owned:
                return STALE, check
            return "最近又有更新，等待聊天稳定", None
        outcome = memory_result(row, check, mem, now, intake)
        if manual:
            if outcome == READY:
                waiting = wait_reason(home, tid, check, desktop)
                return (waiting, None) if waiting else (MANUAL, check)
            return MANUAL, None
        # A title we cannot edit is not a reason to suppress otherwise eligible
        # memory processing. Never interpret its text as official proof.
        if outcome != SUBMIT:
            if not check.base.strip():
                return "需核查，未取得正式标题，命名后复核", None
            if not owned and has_marker(check.base):
                return "需核查，保留已有标记，无法确认来自助手", None
        if outcome == READY:
            if (front and owned == PREFIX and last["state"] == DONE and last["version"] == ms and same_file
                    and last.get("mode") == check.mode and tuple(last.get("proof", ())) == check.proof
                    and last.get("finished") == check.finished and last.get("expired", False) == check.expired
                    and last.get("proof_lost", False) == check.proof_lost):
                return DONE, check
            return READY, check
        if owned in (PREFIX, OLD_SUFFIX):
            return STALE, check
        # A changed chat must not inherit the previous review or its deadline.
        if owned == REVIEW_PREFIX and not same_file:
            return STALE, check
        if outcome == "官方提取中":
            return outcome, check
        if isinstance(outcome, NeedsReview) or (check.deadline_ms is None and overdue(check, now, mem)
                                                and check.base and (owned or not has_marker(check.base))):
            reason = outcome.reason if isinstance(outcome, NeedsReview) else "等待时间较长，仍未取得最新官方回执"
            # A long quota wait must not strand a still-eligible ordinary chat.
            # This flag is never set for agent-created or unsupported sources.
            check = replace(check, reason=reason, retry_early=(outcome == SUBMIT))
            return (REVIEWED if front and owned == REVIEW_PREFIX else REVIEW), check
        if owned == REVIEW_PREFIX:
            return STALE, check
        if outcome == SUBMIT:
            waiting = wait_reason(home, tid, check, desktop)
            if waiting:
                return waiting, None
        return outcome, check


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
            else:
                if row[6] != "subagent" or row[7]:
                    return False
            path, size = resolve_rollout(home, Path(row[4]), tid, expected_end=row[3])
            stat = path.stat()
            if stat.st_mtime_ns // 1_000_000_000 > version // 1000:
                return False
            if main and (stat.st_ino, stat.st_size, stat.st_mtime_ns) != before.file:
                return False
            return 0 < (row[2] or 0) <= row[3] == size
    except (sqlite3.Error, TypeError, OSError, ValueError):
        return False


def wait_reason(home, tid, before, desktop=None):
    # A recorder can be between writes. A known live turn also blocks a
    # title change when Windows isn't currently reporting a file owner.
    ids = [tid] + [child for child, _ in before.children]
    if (home / "thread_history_1.sqlite").is_file():
        with closing(connect(home, (("h", "thread_history_1"),))) as db:
            for ident in ids:
                row = db.execute("""select status from h.thread_turns where thread_id=?
                    order by rollout_ordinal desc limit 1""", (ident,)).fetchone()
                if row and row[0] not in ("completed", "failed", "interrupted", "cancelled"):
                    who = "主聊天" if ident == tid else "子线程 " + ident
                    return who + "仍在运行或状态未核清，按" + OPEN + "处理。"
    for ident in ids:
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
            and (row.get("name") or "") == check.name
            and (bool(check.name) or (bool(check.preview) and row.get("preview") == check.preview)))


def confirm(client, home, section, tid, log, receipt, clock):
    # Never replay a request whose transport failed. Only a read-back can resolve it.
    def current():
        return decision(home, section, tid, clock(), {receipt["key"]: receipt})
    status, after = current()
    if status != RECOVER or not listed(client, tid, section, after) or current() != (status, after):
        return UNKNOWN
    if receipt["action"] in REMOVALS:
        state = CLEARED
    elif not split_owned(after.name, receipt):
        return UNKNOWN
    elif receipt["action"] in ("mark-review", "prefix-review"):
        state = REVIEWED
    else:
        state = DONE
    # Legacy metadata writes can normalize the cursor to a whole second.
    # The paginated store can also move the cursor forward by one millisecond.
    before_ms = receipt["version"]
    cursor_ok = after.version // 1000 == before_ms // 1000 or after.version == before_ms + 1
    if (tuple(receipt["file"]) != after.file or not cursor_ok or
            (state == DONE and receipt.get("expired") and
             (after.source != "agent_created_thread" or not after.expired)) or
            (state != CLEARED and (receipt["finished"] != after.finished
             or tuple(receipt["proof"]) != after.proof
             or receipt.get("mode", "enabled") != after.mode))):
        # Contents or the official job moved during the write. Keep the old
        # fingerprint. A title-only clear never establishes a new success.
        state = CLEARED if state == CLEARED else STALE
        append(log, receipt, state)
        return state
    append(log, receipt, state, version=after.version,
           content_ms=min(receipt.get("content_ms", before_ms), after.version))
    return state


def try_mark(home, section, tid, history, log, server=Server, clock=time.time, gate=None, expected=None,
             clear_only=False):
    if home == HOME and gate is None:
        raise RuntimeError("版本未核准")
    if gate:
        gate.check()
    status, before = decision(home, section, tid, clock(), history)
    if clear_only and status != STALE:
        return CANCEL
    if status not in (READY, REVIEW, STALE, RECOVER):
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
        base = before.base
        if not base or has_marker(base):
            return MANUAL
        if status == STALE:
            if not before.owned:
                return MANUAL
            action, prefix = "remove-prefix", ""
        elif status == REVIEW:
            action, prefix = "prefix-review", REVIEW_PREFIX
        else:
            action, prefix = "prefix-ready", PREFIX
        target = prefix + base
        if wait_reason(home, tid, before, desktop):
            return BUSY
        if decision(home, section, tid, clock(), history) != (status, before):
            return CANCEL
        if gate:
            gate.check()
        if (home == HOME and (not (log.parent / "enabled").is_file() or paused(log.parent))):
            return CANCEL
        if target == before.name:
            # Same owned title, fresh proof. No additional metadata mutation.
            append(log, history[before.key], DONE if status == READY else REVIEWED,
                   version=before.version, content_ms=before.content_ms, file=before.file,
                   discarded=before.discarded, mode=before.mode, early=before.early,
                   expired=before.expired, proof_lost=before.proof_lost,
                   finished=before.finished, proof=before.proof)
            return DONE if status == READY else REVIEWED
        # Distinct actions make pre-1.2.3 readers defer instead of stacking markers.
        from_preview = bool(before.preview or (before.owned and history[before.key].get("from_preview")))
        receipt = dict(key=before.key, version=before.version, action=action, file=before.file,
                       content_ms=before.content_ms, discarded=before.discarded, mode=before.mode,
                       early=before.early, expired=before.expired, proof_lost=before.proof_lost,
                       base=digest(base), from_preview=from_preview,
                       prefix=prefix, finished=before.finished, proof=before.proof,
                       target=digest(target), state=UNKNOWN)
        append(log, receipt, UNKNOWN)
        try:
            # The native rename has no compare-and-set. Finish the expensive
            # writer inspection first, then compare the live title and snapshot.
            safe = (not wait_reason(home, tid, before, desktop)
                    and listed(client, tid, section, before)
                    and not (home == HOME and (not (log.parent / "enabled").is_file() or paused(log.parent)))
                    and decision(home, section, tid, clock(), history) == (status, before))
        except Exception:
            append(log, receipt, CANCEL)
            raise
        if not safe:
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


def paused(root):
    path = root / "pause.json"
    return path.exists() and json.loads(path.read_text(encoding="utf8")).get("paused")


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


def explain(status, check):
    if status == MANUAL and check:
        return explain(DONE, check) + "。保留手改标题"
    if status == DONE and check and check.expired:
        return "可归档 · " + EXPIRED_AI
    if status == NATURAL and check and check.deadline_ms is not None:
        limit = time.strftime("%Y-%m-%d %H:%M",time.localtime(check.deadline_ms/1000))
        return NATURAL + "。回看期截至 " + limit + "，到期后自动复核"
    if status == DONE and check:
        return "可归档 · " + EXCLUDED.get(check.mode,
            "官方已处理最新内容" if check.proof[3] is not None else "官方已处理最新内容，当前无单条输出")
    if status in (REVIEW, REVIEWED) and check:
        return "需核查 · " + check.reason + "。继续自动复核，不必重发"
    return status


def allow_request(status, check, home, tid, desktop):
    if not check or not check.early or check.mode != "enabled" or check.expired:
        return False
    if status == SUBMIT:
        return True
    return (status == REVIEWED and check.retry_early
            and not wait_reason(home, tid, check, desktop))


def run(home, section, root, execute=False, accelerate=False, gate=None):
    if execute and home == HOME and not gate:
        raise RuntimeError("版本未核准")
    log = root / "receipt.jsonl"
    history = read_history(log)
    desktop = Path(gate.record["identity"]["directory"]) / "codex.exe" if gate else None
    lines, candidates = [], []
    for tid in pending(home, section):
        try:
            if execute and paused(root):
                return lines
            def inspect_item():
                return assess(home, section, tid, time.time(), history,
                              intake=accelerate, desktop=desktop)
            result, check = inspect_item()
            if result in (READY, REVIEW, STALE, RECOVER):
                if execute:
                    result = try_mark(home, section, tid, history, log, gate=gate)
                    if result == STALE:
                        # The native legacy rename can change metadata. If this
                        # invalidated our new marker, only undo our own write.
                        history = read_history(log)
                        result, check = inspect_item()
                        if result == STALE and check and check.owned:
                            result = try_mark(home, section, tid, history, log, gate=gate, clear_only=True)
                    if result in (CLEARED, DONE, REVIEWED, MANUAL, NATURAL):
                        history = read_history(log)
                        result, check = inspect_item()
                else:
                    result = wait_reason(home, tid, check, desktop) or result
            if result == DONE and check:
                result = wait_reason(home, tid, check, desktop) or result
            if execute and accelerate and allow_request(result, check, home, tid, desktop):
                candidates.append((len(lines), check.request))
            result = explain(result, check)
        except Exception as exc:
            result = "核实失败，暂停此条 " + type(exc).__name__
        lines.append(f"{tid}  {result}")
    if candidates and not paused(root):
        from fast_intake import process
        process(home, section, root, candidates, lines, gate)
    lines = lines or ["待归档分组当前为空。"]
    if execute:
        publish(root, lines)
    return lines


def display_report(home, section, text):
    """Resolve titles only for an interactive status request. Never store them in the report."""
    with closing(connect(home)) as db:
        names = {r[0]: r[1] for r in db.execute("""
            select id,coalesce(nullif(case when history_mode='paginated' then name
              when history_mode='legacy' and trim(title) != trim(preview) then title end,''),preview)
            from threads where thread_section_id=? and archived=0""", (section,))}
    lines = []
    for line in text.splitlines():
        if line == "最近标题操作记录":
            break
        tid, sep, info = line.partition("  ")
        if sep and tid in names:
            name = "".join(c if c.isprintable() else " " for c in (names[tid] or "")).strip()
            line = f"{name or tid}  ·  {info}"
        lines.append(line)
    return "\n".join(lines)
