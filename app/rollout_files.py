"""Resolve the catalogued rollout and its exact compressed sibling, read-only."""
import json
import os
import stat
import uuid
from pathlib import Path

# Match the native memory reader's bound on the session metadata record.
_HEADER_LIMIT = 1024 * 1024
_CHUNK = 128 * 1024


def _entry(path):
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _select(home, plain):
    root = (home / "sessions").resolve(strict=True)
    folder = plain.parent.resolve(strict=True)
    # Windows can use different extended-length prefixes in SQLite and CODEX_HOME.
    if (root.name.casefold() != "sessions" or not root.parent.samefile(home) or
            not any(p.samefile(root) for p in (folder, *folder.parents))):
        raise ValueError("聊天路径不在 sessions 内")

    # Codex creates randomly named temporary files while publishing either form.
    # No thread ID is available until publication, so defer this directory briefly.
    with os.scandir(folder) as entries:
        for entry in entries:
            if (entry.name.startswith(".rollout-materialize-") or
                    (entry.name.startswith("rollout-compress-locked-") and entry.name.endswith(".tmp"))):
                raise ValueError("聊天目录正在压缩或恢复文件")

    found = []
    for path in (plain, plain.with_name(plain.name + ".zst")):
        if _entry(home / "archived_sessions" / path.name) is not None:
            raise ValueError("归档位置已有同名文件")
        if _entry(path.with_name(path.name + ".tmp")) is not None:
            raise ValueError("聊天临时文件尚未清除")
        info = _entry(path)
        if info is not None:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("聊天文件类型或链接异常")
            found.append((path, info))
    # The native reader prefers plain. A readiness signal needs a stable identity.
    if len(found) != 1:
        raise ValueError("聊天文件缺失或同时存在普通与压缩版本")
    return found[0]


def _identity(info):
    # On Windows, lstat and fstat may give different meanings to ctime.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, getattr(info, "st_birthtime_ns", None)


def _check_header(header, tid):
    try:
        item = json.loads(header.decode("utf-8"))
        if item["type"] == "session_meta" and item["payload"]["id"] == tid:
            return
    except (ValueError, KeyError, TypeError, RecursionError):
        pass
    raise ValueError("压缩聊天首条元数据无效或线程不符")


def _decoded_size(path, info, tid, expected_end):
    try:
        from compression import zstd
    except ImportError:
        raise ValueError("读取压缩聊天需要发行版 Python 3.14") from None

    # The native compressor writes one frame. Bound both the decoder window and
    # each output block, and require a complete frame with no trailing data.
    decoder = zstd.ZstdDecompressor(options={zstd.DecompressionParameter.window_log_max: 26})
    size = 0
    header = bytearray()
    try:
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if _identity(opened) != _identity(info):
                raise ValueError("压缩聊天文件已变化")
            while not decoder.eof:
                data = stream.read(_CHUNK) if decoder.needs_input else b""
                if not data and decoder.needs_input:
                    raise ValueError("压缩聊天文件不完整")
                block = decoder.decompress(data, max_length=_CHUNK)
                size += len(block)
                if expected_end is not None and size > expected_end:
                    raise ValueError("聊天文件超出投影长度")
                if header is not None:
                    line, newline, _ = block.partition(b"\n")
                    header.extend(line)
                    if len(header) > _HEADER_LIMIT:
                        raise ValueError("压缩聊天首条元数据过长")
                    if newline:
                        _check_header(header, tid)
                        header = None
            if decoder.unused_data or stream.read(1):
                raise ValueError("压缩聊天文件末尾有额外数据")
            if header is not None:
                _check_header(header, tid)
            final = os.fstat(stream.fileno())
            if _identity(final) != _identity(opened) or final.st_ctime_ns != opened.st_ctime_ns:
                raise ValueError("读取期间压缩聊天文件已变化")
    except (zstd.ZstdError, EOFError):
        raise ValueError("压缩聊天文件解码失败") from None
    return size


def resolve_rollout(home: Path, declared: Path, tid: str,
                    expected_end: int | None = None) -> tuple[Path, int]:
    """Return the physical path and uncompressed byte count. Keep declared for V2."""
    if (not declared.is_absolute() or ".." in declared.parts or ":" in declared.name
            or not isinstance(tid, str) or str(uuid.UUID(tid)) != tid):
        raise ValueError("聊天路径或线程标识无效")
    plain = declared.with_suffix("") if declared.name.endswith(".jsonl.zst") else declared
    if plain.name != tid + ".jsonl" and not (
            plain.name.startswith("rollout-") and plain.name.endswith("-" + tid + ".jsonl")):
        raise ValueError("聊天文件名与线程不符")
    if expected_end is not None and (type(expected_end) is not int or expected_end <= 0):
        raise ValueError("聊天投影长度无效")
    try:
        path, info = _select(home, plain)
        size = info.st_size
        if path != plain:
            size = _decoded_size(path, info, tid, expected_end)
            after, current = _select(home, plain)
            if path != after or _identity(info) != _identity(current):
                raise ValueError("读取期间聊天文件已变化")
    except RuntimeError:
        raise ValueError("聊天文件路径解析失败") from None
    if size <= 0 or (expected_end is not None and size != expected_end):
        raise ValueError("聊天文件为空或与投影长度不符")
    return path, size
