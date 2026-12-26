"""Launch one native Codex memory pass for a confirmed queue entry. No chat content here."""
from contextlib import closing
from pathlib import Path
import json
import os
import subprocess
import threading
import time
import tomllib
from local_server import HOME, Server, RpcFailure


def quota_wait(server, home=HOME):
    """Read the actual windows each time. A reset date alone never grants permission."""
    response = server.call("account/rateLimits/read", {})
    rate = response.get("rateLimits") if isinstance(response,dict) else None
    by_id = response.get("rateLimitsByLimitId") if isinstance(response,dict) else None
    if isinstance(by_id,dict) and "codex" in by_id:
        rate=by_id["codex"]
    windows = [rate[k] for k in ("primary","secondary")
               if isinstance(rate,dict) and rate.get(k) is not None]
    if not windows or any(not isinstance(w,dict) or type(w.get("usedPercent")) not in (int,float)
                          or not 0 <= w["usedPercent"] <= 100 for w in windows):
        return "额度数据缺失或异常，暂不启动。"
    mem = tomllib.loads((home/"config.toml").read_text("utf-8-sig"))["memories"]
    reserve = max(25,mem.get("min_rate_limit_remaining_percent",25))
    limited = [w for w in windows if w["usedPercent"] > 100-reserve]
    if not limited:
        return "官方仍报告限额，暂不启动。" if rate.get("rateLimitReachedType") is not None else None
    remaining = 100-max(w["usedPercent"] for w in limited)
    detail = f"额度保护，剩余 {remaining:g}%，需至少 {reserve:g}%。"
    now = time.time()
    resets = [w.get("resetsAt") for w in limited]
    if all(type(t) is int and now < t < now+366*86400 for t in resets):
        detail += time.strftime("预计 %Y-%m-%d %H:%M:%S 重置。",time.localtime(max(resets)))
    return detail


def event(root, request, result, **data):
    row = dict(time=int(time.time()), id=request[0], version=request[1], entered=request[2],
               result=result, **data)
    with (root / "intake.jsonl").open("a", encoding="utf8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def cooldown(root):
    limits = {}
    journal = root / "intake.jsonl"
    if journal.exists():
        for line in journal.read_text("utf8").splitlines():
            ev = json.loads(line)
            if ev["result"] == "trigger":
                key = (ev["id"], ev["version"])
                limits.setdefault(key, []).append(ev["time"])
    return limits


def rotation(root, candidates):
    """Prefer least recently attempted eligible chats, including pre-submit errors."""
    last = {}
    journal = root / "intake.jsonl"
    if journal.exists():
        for line in journal.read_text("utf8").splitlines():
            ev = json.loads(line)
            if ev["result"] in ("trigger", "error"):
                last[ev["id"], ev["version"]] = ev["time"]
    return sorted(candidates, key=lambda row: (last.get(row[1][:2], row[1][2] / 1000), row[1][2]))


def snapshot(home, tid, worker):
    import wait_archive as w
    with closing(w.connect(home, (("m", "memories_v2_1"),))) as d:
        rows = d.execute("""
            select kind, job_key, status, worker_id, lease_until, last_success_watermark
            from m.jobs where worker_id=? or (kind='memory_stage1' and job_key=?)
            """, (worker, tid)).fetchall()
        foreign = [r for r in rows if r["worker_id"] == worker and
                   r["kind"] == "memory_stage1" and r["job_key"] != tid]
        busy = any(r["worker_id"] == worker and r["status"] == "running"
                   and (r["lease_until"] or 0) > time.time() for r in rows)
        target = next((r for r in rows if r["kind"] == "memory_stage1" and r["job_key"] == tid), None)
        return busy, bool(foreign), target


class Intake(Server):
    def __init__(self, root, request, gate):
        super().__init__()
        self.gate=gate
        self.root, self.request = root, request
        self.worker = None
        self.started = False
        self.completed = threading.Event()

    def launch(self):
        self.gate.check()
        if len(self.request)!=4 or not self.gate.record["section"]:
            raise ValueError("定向请求参数无效")
        env = dict(os.environ, CODEX_HOME=str(HOME),
                   CODEX_WAIT_ARCHIVE_ONE=json.dumps([*self.request, self.gate.record["section"]], separators=(",", ":")))
        return ([str(self.gate.folder / "bin" / "codex-app-server.exe"), "--listen", "stdio://",
                 "--session-source", "exec", "--strict-config"], env, self.root)

    def receive(self):
        try:
            for line in self.proc.stdout:
                msg = json.loads(line)
                if "method" in msg:
                    if msg["method"] == "turn/completed" and msg["params"]["threadId"] == self.worker:
                        self.completed.set()
                    if "id" in msg:
                        self.send({"id": msg["id"], "error": {"code": -32601, "message": "No interactive actions"}})
                else:
                    self.events.put(msg)
        finally:
            self.events.put(None)

    def close(self):
        # The foreground acknowledgement does not mean extraction or consolidation has finished.
        if self.started and self.worker:
            while self.proc.poll() is None:
                try:
                    if not snapshot(HOME, self.request[0], self.worker)[0]:
                        break
                except Exception:
                    time.sleep(4)
                    continue
                time.sleep(3)
        if self.proc.poll() is None:
            self.proc.stdin.close()
            self.proc.wait(timeout=120)

    def begin(self):
        resp = self.call("thread/start", {"cwd": str(self.root), "sandbox": "read-only",
                         "approvalPolicy": "never", "ephemeral": False})
        self.worker = resp["thread"]["id"]
        if resp["thread"].get("source") != "exec" or self.worker == self.request[0]:
            raise ValueError("unexpected startup source")

    def submit(self):
        # This turn contains no transcript, instructions for extraction, or memory content.
        self.gate.check()
        event(self.root, self.request, "trigger", worker=self.worker)
        self.started = True
        self.call("turn/start", {"threadId": self.worker, "input": [
            {"type": "text", "text": "本机后台启动检查。仅回复 OK，不使用工具，不执行其他操作。"}]})

    def observe(self, finish):
        tid, version = self.request[:2]
        start = time.monotonic()
        quiet = None
        status = None
        while self.proc.poll() is None:
            busy, foreign, job = snapshot(HOME, tid, self.worker)
            if foreign:
                (self.root / "suspended").touch()
                raise RuntimeError("unexpected selection")
            owned = job is not None and job["worker_id"] == self.worker
            if status is None and job is not None and job["status"] == "done" and job["last_success_watermark"] == version // 1000:
                status = finish()
            if not busy and self.completed.is_set() and (owned or status is not None):
                quiet = quiet or time.monotonic()
                if time.monotonic() - quiet > 8:
                    break
            else:
                quiet = None
            if not busy and time.monotonic() - start > 160:
                break
            time.sleep(2)
        return status or finish()


def process(home, section, root, candidates, lines, gate):
    import wait_archive as w
    if home != HOME or section != w.SECTION or not (root / "fast-enabled").is_file():
        raise ValueError("wrong installation")
    gate.check()
    log = root / "receipt.jsonl"
    limits = cooldown(root)
    desktop = Path(gate.record["identity"]["directory"]) / "codex.exe"
    for pos, request in rotation(root, candidates):
        tid, version = request[:2]
        receipt = w.read_history(log).get(f"{tid}/{request[2]}", {})
        original = (receipt.get("content_ms", version)
                    if receipt.get("version") == version else version)
        prev = sorted(t for key in {version, original} for t in limits.get((tid, key), []))
        if len(prev) >= 3 or (prev and time.time() - prev[-1] < 3600):
            lines[pos] = tid + "  加速已尝试，等待官方处理或重试"
            continue

        def verify():
            if w.paused(root) or not all((root / marker).is_file() for marker in ("enabled", "fast-enabled")):
                return False
            state, check = w.assess(home, section, tid, time.time(), w.read_history(log),
                                    intake=True, desktop=desktop)
            return w.allow_request(state, check, home, tid, desktop) and request == check.request

        def finish():
            if not (root / "enabled").is_file():
                return "已暂停"
            return w.try_mark(home, section, tid, w.read_history(log), log, gate=gate, expected=request)

        try:
            if not verify():
                lines[pos] = tid + "  已变化，等待下轮复核"
                continue
            with Intake(root, request, gate) as host:
                waiting = quota_wait(host,home)
                if waiting:
                    lines[pos] = tid + "  "+waiting+" 留在分组等待。"
                    break
                if not verify():
                    lines[pos] = tid + "  状态变化，留待复核"
                    continue
                host.begin()
                if not verify():
                    lines[pos] = tid + "  取消本次触发"
                    continue
                lines[pos] = tid + "  正在请求官方 V2 处理"
                w.publish(root, lines)
                host.submit()
                result = host.observe(finish)
                event(root, request, result, worker=host.worker)
                lines[pos] = tid + "  " + result
        except Exception as exc:
            reason = exc.diagnostic() if isinstance(exc,RpcFailure) else type(exc).__name__
            event(root, request, "error", category=type(exc).__name__, detail=reason)
            lines[pos] = tid + "  加速核实失败，保留官方常规处理 " + reason
        break
