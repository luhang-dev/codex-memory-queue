"""Build only the single-chat Windows app server from a pinned Codex archive."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tomllib


HERE = Path(__file__).resolve().parent
VERSION = "0.180.0"
COMMIT = "cc8ab2ea5654c15673ca3095fee461c88429a0c3"
ARCHIVE = "fe7c2c5b7f594c902a23098c88529020372ad0f48227b2a01c16a15c7a6d115d"
MEMORY = "836ff21fbcfbac0f59d86701892612b08aac7886cee70c5d21cbd427a1906f74"
CHANGES = {
    "codex-rs/state/src/runtime/memories.rs": "4a76443f270ca821c70836488149da14125e56901121169bbd2918531581a749",
    "codex-rs/Cargo.lock": "7c5ca6be121cd2e6001b89aa8dcdd4d49ff589f340ac97823bbf0f8e33a8eb60",
}
TARGET = "x86_64-pc-windows-msvc"
V8_FILES = {
    "RUSTY_V8_ARCHIVE": ("rusty_v8_ptrcomp_sandbox_release_" + TARGET + ".lib.gz",
                           "cd829415695b30ad61b306b23a381e11276f14bb0b46815ac5ed8b96711d002d"),
    "RUSTY_V8_SRC_BINDING_PATH": ("src_binding_ptrcomp_sandbox_release_" + TARGET + ".rs",
                                    "572ed16ff09bb7944f4b35c659ff62dcd3faf43a0351e3f94f011e01b2f92a62"),
}


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def apply_entry(src):
    patch = (HERE/"queue.patch").read_text(encoding="utf8").splitlines()[3:]
    old = "".join(s[1:]+"\n" for s in patch if s.startswith((" ", "-")))
    new = "".join(s[1:]+"\n" for s in patch if s.startswith((" ", "+")))
    require(src.count(old)==1 and "CODEX_WAIT_ARCHIVE_ONE" in new and
            "threads.thread_section_id" in new, "候选筛选位置变化，需重新适配")
    start = src.index("pub async fn claim_stage1_jobs_for_startup")
    require(start < src.index(old) < src.index("let items = builder", start)
            and "archived_only: false" in src[start:src.index(old)]
            and "threads.memory_mode = 'enabled'" in src[start:src.index(old)], "候选资格已变化")
    return src.replace(old, new)


def lock_versions(raw, version):
    parts = raw.split("[[package]]")
    updated = 0
    for i in range(1, len(parts)):
        entry = tomllib.loads(parts[i])
        if "source" not in entry and entry["version"]=="0.0.0":
            parts[i] = parts[i].replace('version = "0.0.0"', f'version = "{version}"', 1)
            updated += 1
        elif entry["name"]=="v8":
            require(entry["version"]=="152.2.0" and entry["source"].endswith("#90a65f887a0c0f048f3784afbcb320b373c8a2e0"), "V8 工具链变化")
    out = "[[package]]".join(parts)
    for a,b in zip(tomllib.loads(raw)["package"],tomllib.loads(out)["package"],strict=True):
        require(a == b or ("source" not in a and a["version"]=="0.0.0" and dict(a,version=version)==b),
                "依赖发生意外修改")
    return out, updated


def protocol(rs):
    text=(rs/"app-server-protocol/src/protocol/common.rs").read_text("utf8")
    methods=set(re.findall(r'=>\s*"([^"]+)"', text))
    require({"thread/name/set","thread/list","thread/section/move","threadSection/list","thread/start","turn/start"} <= methods,
            "原生标题或队列接口变化")
    return sorted(m for m in methods if "memor" in m.lower() and m not in
                  {"thread/memoryMode/set","thread/memory/read","memory/status","memory/reset"})


def prepare(tar, work):
    commit, version = COMMIT, VERSION
    require(sha(tar) == ARCHIVE, "官方源码包 SHA-256 不匹配")
    work.mkdir(parents=True, exist_ok=False)
    top="codex-rust-v"+version
    original = {}
    size = 0
    with tarfile.open(tar) as tf:
        require(tf.pax_headers.get("comment")==commit, "发布提交与源码包不符")
        for member in tf:
            path=PurePosixPath(member.name)
            require(path.parts and path.parts[0]==top and ".." not in path.parts and
                    not any(c in member.name for c in "\\:\0"), "源码路径异常")
            if member.isdir():
                continue
            if member.issym() and member.name==top+"/codex-rs/vendor/bubblewrap/LICENSE" and member.linkname=="COPYING":
                continue
            size+=member.size
            require(member.isfile() and size < 750_000_000 and len(original)<60000, "源码包格式变化")
            rel=path.relative_to(top).as_posix()
            dest=work/"src"/rel
            require(dest.resolve().is_relative_to((work/"src").resolve()),"源码路径越界")
            dest.parent.mkdir(exist_ok=True,parents=True)
            data=tf.extractfile(member).read()
            with dest.open("xb") as f:
                f.write(data)
            original[rel]=hashlib.sha256(data).hexdigest()
    rs=work/"src/codex-rs"
    require(tomllib.loads((rs/"Cargo.toml").read_text("utf8"))["workspace"]["package"]["version"]==version,
            "工作区版本不一致")
    extra=protocol(rs)
    if extra:
        (work/"native-api.json").write_text(json.dumps(extra))
        raise ValueError("发现新记忆接口，先核实原生定向提取能力")
    require(tomllib.loads((rs/"rust-toolchain.toml").read_text("utf8"))["toolchain"]["channel"]=="1.99.1",
            "Rust 工具链变化，需验证新工具链")
    selector=rs/"state/src/runtime/memories.rs"
    selector.write_bytes(apply_entry(selector.read_text("utf8")).encode())
    lock=rs/"Cargo.lock"
    payload, count = lock_versions(lock.read_text("utf8"),version)
    lock.write_bytes(payload.encode())
    changes={n:sha(work/"src"/n) for n in ("codex-rs/state/src/runtime/memories.rs","codex-rs/Cargo.lock")}
    memory={n:v for n,v in original.items() if n.startswith(("codex-rs/memories/","codex-rs/ext/memories/"))}
    require(all("codex-rs/memories/write/src/"+n in memory for n in
                ["phase1.rs","phase2.rs","start.rs","rollout_input.rs"]), "原生记忆模块布局变化")
    report=dict(version=version,commit=commit,archive=sha(tar),files=len(original),changes=changes,
                memory_unchanged=len(memory),version_adjustments=count,
                memory_tree=hashlib.sha256(json.dumps(memory,sort_keys=True).encode()).hexdigest())
    require(len(original) == 11357 and count == 182 and len(memory) == 69 and
            report["memory_tree"] == MEMORY and changes == CHANGES, "源码或补丁结果与固定版不匹配")
    (work/"inputs.json").write_text(json.dumps(original|changes,sort_keys=True))
    (work/"source.json").write_text(json.dumps(report,indent=2))
    return report


def check_sources(work):
    expected=json.loads((work/"inputs.json").read_text())
    src=work/"src"
    actual={f.relative_to(src).as_posix():sha(f) for f in src.rglob("*") if f.is_file()}
    require(actual==expected, "构建工作区偏离预期源码")


def compile_core(work, v8_dir):
    require(os.name == "nt" and os.environ.get("INCLUDE"), "需要 Windows x64 MSVC 开发环境")
    rs = work / "src/codex-rs"
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CODEX_", "RUSTY_V8_", "OPENAI_"))
           and k not in {"GH_TOKEN", "GITHUB_TOKEN", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS"}}
    env.update(CARGO_TARGET_DIR=str(work / "target"), CARGO_PROFILE_DEV_DEBUG="0",
               CARGO_INCREMENTAL="0", RUSTUP_TOOLCHAIN="1.99.1-" + TARGET)
    for key, (filename, digest) in V8_FILES.items():
        file = v8_dir / filename
        require(sha(file) == digest, f"V8 文件校验失败 {filename}")
        env[key] = str(file)
    rust = subprocess.check_output(["rustc", "-vV"], cwd=rs, env=env, text=True).splitlines()
    require("host: " + TARGET in rust and "release: 1.99.1" in rust, "Rust 版本或架构不符")
    subprocess.run(["cargo", "fetch", "--locked", "--target", TARGET], check=True, cwd=rs, env=env)
    # Some aws-lc-sys builds expect the vendored jitterentropy headers on INCLUDE.
    cargo_home = Path(env.get("CARGO_HOME", Path.home() / ".cargo"))
    headers = []
    for base in (cargo_home / "registry/src").glob(
            "*/aws-lc-sys-*/aws-lc/third_party/jitterentropy/jitterentropy-library"):
        headers.extend([str(base), str(base / "src")])
    env["INCLUDE"] = os.pathsep.join([env["INCLUDE"], *headers])
    subprocess.run(["cargo", "build", "--offline", "--locked", "--target", TARGET,
                    "-p", "codex-app-server", "--bin", "codex-app-server"],
                   check=True, cwd=rs, env=env)
    check_sources(work)
    binary = work / "target" / TARGET / "debug/codex-app-server.exe"
    version = subprocess.check_output([str(binary), "--version"], cwd=work, env=env,
                                      timeout=20, text=True).strip()
    require(version == "codex-app-server " + VERSION, "产物版本不一致")
    print(binary, sha(binary))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Official rust-v0.180.0 tar.gz")
    parser.add_argument("work", type=Path, help="New directory, preferably a short path")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare-only", action="store_true", help="Verify and patch offline")
    mode.add_argument("--v8-dir", type=Path, help="Build with pinned V8 library and bindings")
    args = parser.parse_args()
    work = args.work.resolve()
    report = prepare(args.archive.resolve(), work)
    check_sources(work)
    print(json.dumps(report, indent=2), flush=True)
    if not args.prepare_only:
        compile_core(work, args.v8_dir.resolve())


if __name__ == "__main__":
    main()
