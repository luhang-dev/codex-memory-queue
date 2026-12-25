"""Local Codex stdio transport. Only queue metadata, titles and the existing V2 startup and pilot operations."""
import json
import os
import queue
import re
import subprocess
import threading
from pathlib import Path

BUNDLE = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("CODEX_HOME") or (Path.home()/".codex")).expanduser().resolve()
CLI = BUNDLE/"bin"/"codex.exe"


class RpcFailure(RuntimeError):
    """Only bounded diagnostics may be persisted. Keep the original text in memory."""
    def __init__(self, method, message, code=None):
        super().__init__(method+" "+message[:300])
        self.method = method
        self.code = code if type(code) is int else None
        self.reason = next((tag for tag, pattern in (
            ("服务进程退出", "server stopped"),
            ("服务请求交互", "unexpected server request"),
            ("响应超时", "timed out|timeout"),
            ("连接中断", "connection|disconnect|transport|broken pipe|network"),
            ("登录或权限异常", "401|403|unauthorized|forbidden|authentication|login"),
            ("服务限流", "429|rate limit|too many requests"),
            ("服务暂不可用", "50[0234]|unavailable|overloaded"),
            ("接口参数异常", "invalid param|unknown field|method not found"),
            ("写入占用", "active writer"),
        ) if re.search(pattern,message,re.I)), "服务返回错误")

    def diagnostic(self):
        code = "" if self.code is None else f" RPC {self.code}"
        return f"{self.method} {self.reason}{code}"


class Server:
    probe_methods = frozenset()

    def __init__(self, home=HOME, cli=CLI):
        self.home = home
        self.cli = cli
        self.events = queue.Queue()
        self.seq = 0

    def launch(self):
        return ([str(self.cli), "app-server", "--strict-config"],
                dict(os.environ, CODEX_HOME=str(self.home)), self.home)

    def __enter__(self):
        cmd, env, cwd = self.launch()
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=cwd, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=self.receive, daemon=True).start()
        try:
            self.call("initialize", {"clientInfo": {"name": "archive_wait", "title": "Archive Wait", "version": "1.0"},
                                     "capabilities": {"experimentalApi": True}})
            self.send({"method": "initialized"})
            return self
        except BaseException:
            self.close()
            raise

    def receive(self):
        try:
            for line in self.proc.stdout:
                self.events.put(json.loads(line))
        finally:
            self.events.put(None)

    def send(self, message):
        self.proc.stdin.write(json.dumps(message).encode() + b"\n")
        self.proc.stdin.flush()

    def call(self, method, params):
        import time
        isolated_probe = (method in self.probe_methods and self.home.resolve() != HOME.resolve())
        if not isolated_probe and method not in {"initialize", "threadSection/list", "thread/list", "thread/name/set",
                          "thread/start", "turn/start", "account/rateLimits/read",
                          "threadSection/create", "thread/section/move", "config/batchWrite"}:
            raise ValueError("unsupported queue operation")
        self.seq += 1
        self.send({"method": method, "params": params, "id": self.seq})
        limit = time.monotonic() + 40
        while True:
            try:
                if time.monotonic() >= limit:
                    raise queue.Empty
                reply = self.events.get(timeout=max(0.01, limit-time.monotonic()))
            except queue.Empty:
                raise RpcFailure(method, "timeout") from None
            if reply is None:
                raise RpcFailure(method, "server stopped")
            if "method" in reply:
                if "id" in reply:
                    raise RpcFailure(method, "unexpected server request")
                continue
            if reply.get("id") == self.seq:
                if "error" in reply:
                    error = reply["error"]
                    raise RpcFailure(method, str(error.get("message","")),error.get("code"))
                return reply["result"]

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=8)
        except (BrokenPipeError, subprocess.TimeoutExpired):
            if self.proc.poll() is None:
                self.proc.terminate()
                self.proc.wait(timeout=5)

    def __exit__(self, *_):
        self.close()
