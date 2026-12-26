"""Windows dependency inventory and third-party text collection. Python 3.11+."""
import argparse
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tomllib
import urllib.request

BUILD = runpy.run_path(str(Path(__file__).resolve().parents[1] / "engine/build.py"))
TARGET = BUILD["TARGET"]
ROOTS = {
    "app-server": "codex-app-server",
    "cli": "codex-cli",
    "code-mode-host": "codex-code-mode-host",
    "sandbox": "codex-windows-sandbox",
    "exec-server": "codex-exec-server-cli",
}
DOC = re.compile(r"^(?:licen[sc]es?|copying|copyright|notice[s]?|third[-_]party[-_]notices)(?:$|[-._ ])", re.I)
BINARY = "THIRD_PARTY_NOTICES.txt"


# SHA-256 and exact upstream paths. Most revision IDs come from .cargo_vcs_info.json.
PINS = {
    "open-telemetry/opentelemetry-rust/00f97c948e95beb7b2c966fcdb5f946c2a89baeb/LICENSE":
        "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
    "facebook/starlark-rust/0c8d107ab963362ba47ee3ab9e0173bc39bd101d/LICENSE":
        "50e6751797c50dedd75ef1b8a0d9e42f5f8472e9fbce91f34718e9f97b0c780a",
    "Aleph-Alpha/ts-rs/1dce5297090804082e9639d2b7d851ba815aa359/LICENSE":
        "db7f7f8e7236a2d0b41b855b2501b7b913caebbcda6ce498637a304ad1706ce1",
    "open-telemetry/opentelemetry-rust/285dc925f98403ff426acc70968f104dc820d4f2/LICENSE":
        "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
    "plabayo/rama/4733273a10a791762e2b7727850032b0c9b8536d/LICENSE-MIT":
        "1fa7e078de3f9165a1c6742359307711e91652f035dc37a32376ca0023483e63",
    "microsoft/tracelogging/4d3c8b02da568d34daf977db7052a819ab4b18ec/LICENSE":
        "7dc541691bf807a74bf7c1090662712af131571f9be8fb8a6f6c1e6dbfbe2fbb",
    "Marwes/schemafy/5f835025d16d691f168315dda93efc52ae1e4e5e/LICENSE":
        "a11232911aa0d746688b560af367728021184084eeb6328a1922d60925c5eda0",
    "facebookexperimental/rust-shed/756ae7daba100d194aa0260131937b7d96672549/LICENSE-MIT":
        "52412d7bc7ce4157ea628bbaacb8829e0a9cb3c58f57f99176126bc8cf2bfc85",
    "str4d/rage/7a854c9c8c02dab2ebea19e02e6693a5730a8b2a/LICENSE-MIT":
        "fe56c030c2d8c3404a37fe711cebb27ebea13d0aacf7e3524db4198335ad8cd1",
    "google/flatbuffers/7e163021e59cca4f8e1e35a7c828b5c6b7915953/LICENSE":
        "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
    "projectfluent/fluent-langneg-rs/7fdc590466ea63ca2367ac10fb1b881fe561f1a8/LICENSE-MIT":
        "016fcc02048817d628b04b140c54db290fd9d29a5e8a55b77871194e810716ac",
    "stepancheg/rust-protoc-bin-vendored/895c0433c3727a552970ce961e398e20e52d6353/LICENSE.txt":
        "97647e63047ef75a82ee2928b335df94f45c87e08777dc033393c73294f3a57a",
    "facebook/starlark-rust/8978f3cd91b2908e1e61f6b58f84293097abf8f1/LICENSE":
        "50e6751797c50dedd75ef1b8a0d9e42f5f8472e9fbce91f34718e9f97b0c780a",
    "rustaudio/sample/97c3bb9b2363c0b46ac1633858bf1054fd02a980/LICENSE-MIT":
        "b1d6df41ed3aa96806e74c729444d7c121d90e6660a6aed01d298e03fde475a0",
    "rusticata/asn1-rs/a20e5f7319c896737ad0f2557037817b91ad854f/LICENSE-MIT":
        "a5c61b93b6ee1d104af9920cf020ff3c7efe818e31fe562c72261847a728f513",
    "whatisinternet/inflector/a4a95eac75043f4bffb127c7c8ec886b5b106053/LICENSE.md":
        "03d1bd5bfbee8d44651e7f57faf9e5b4eda4233f0d4eda36a716f2f0533d230b",
    "maxlambrecht/rust-spiffe/c955befd609a31d8d87bc2d8778969b56e31502d/LICENSE":
        "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
    "zbraniecki/pluralrules/d0715d5b7cca72e228d6e6c4de154bd30dfdd06a/intl_pluralrules/LICENSE-MIT":
        "23f18e03dc49df91622fe2a76176497404e46ced8a715d9d2b67a7446571cca3",
    "rust-bakery/cookie-factory/d36b805dbd7dd65f2df947235c5bcc573afe2c76/LICENSES/MIT.txt":
        "d09216dc1ea5f273997667935a8d6514d80f00b89fb6954ecc3a43e0a6e360de",
    "Michael-F-Bryan/include_dir/d742c6fffce99ee89da91b934e7ce6fb2a82680c/LICENSE":
        "9369f62987b3a116111f2edfdc4cc72633e44ddc94d5d0c68659cf537b76a31f",
    "Nugine/simd/d74c030d9dc4f3cae02146d1f497ff62726ef09a/LICENSE":
        "71674605ec4c087fe9eb534e3e4f9e26eb2e4aabcd76a29fd156c6a844d44b3d",
    "tree-sitter/tree-sitter/da6fe9beb4f7f67beb75914ca8e0d48ae48d6406/LICENSE":
        "5f9cf9fb6acb1972b35ae29119ce563bb60ec097656bc4b69b9bac2d04c7a147",
    "DoumanAsh/clipboard-win/ed27008ae5d1f10cfbb266de039f0fb35fd05a56/LICENSE":
        "c9bff75738922193e67fa726fa225535870d2aa1059f91452c411736284ad566",
    "hyperium/tonic/ed4bafc35af7a284357cf4e77e26b9c3eb0266ca/LICENSE":
        "e24a56698aa6feaf3a02272b3624f9dc255d982970c5ed97ac4525a95056a5b3",
    "wez/wezterm/edeae72b5fc55c7fa4aa1d08bbefd08c5493f757/LICENSE.md":
        "37db33bbbd7348969eda397b89a16f252d56c1ca7481b6ccaf56ccdcbab5dcca",
    "str4d/rage/f6383f367e9aa514a3b5fbce7feede08a425d647/LICENSE-MIT":
        "fe56c030c2d8c3404a37fe711cebb27ebea13d0aacf7e3524db4198335ad8cd1",
    "DimaKudosh/difflib/f035fb8e656f27119e23eca9d5b996df14f3885e/LICENSE":
        "6725d1437fc6c77301f2ff0e7d52914cf4f9509213e1078dc77d9356dbe6eac5",
    "spdx/license-list-data/v3.26.0/text/MIT.txt":
        "6d7c9e9d7d12c8d3753bdb24417b84819ba4d6c2f025c37948113d86dc81eef9",
    "microsoft/debug-adapter-protocol/331d48971b70b3e5c825760b43e389ca5671d347/License.txt":
        "e55d617bc6a67d3d224ace6bc227f19067597ad7e2da809c340fd5b404565b52",
}

# Both exact source trees and the published archives declare MIT in Cargo.toml
# without separate copyright lines. Preserve the author credits as supplied.
MANIFEST_MIT = {
    "debugserver-types-0.5.0": ("d444f163123af5b4fbce7375d1afead7e9b8a224",
                               "2bf6834a70ed14e8e4e41882df27190bea150f1f6ecf461f1033f8739cd8af4a"),
    "deno_core_icudata-0.78.0": ("9adfc1019ed4fce2e873c8bc7aebec09928010c8",
                                "b963d2d79672b4c379e4511acccd27bb35b4c1b32a93f596d52ff14a064293bc"),
}


def upstream(cache, fetch, revision):
    path = next(key for key in PINS if "/" + revision + "/" in key)
    url = "https://raw.githubusercontent.com/" + path
    local = cache / revision / path.rsplit("/", 1)[1]
    if local.is_file():
        data = local.read_bytes()
    elif fetch:
        with urllib.request.urlopen(url, timeout=30) as response:
            data = response.read(200000)
    else:
        raise ValueError("Missing public license in cache. Run with --fetch once.")
    if digest(data) != PINS[path]:
        raise ValueError(f"Upstream text digest mismatch at {url}")
    if not local.exists():
        local.parent.mkdir(exist_ok=True, parents=True)
        local.write_bytes(data)
    return local, url


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_graph(rs):
    def cargo(*args):
        return subprocess.check_output(["cargo", *args, "--frozen"], cwd=rs).decode("utf-8")

    metadata = json.loads(cargo("metadata", "--format-version", "1", "--filter-platform", TARGET))
    packages = {}
    for pkg in metadata["packages"]:
        packages.setdefault((pkg["name"], pkg["version"]), []).append(pkg)
    usage = {}
    counts = {}
    for tag, name in ROOTS.items():
        lines = cargo("tree", "-p", name, "--target", TARGET, "-e", "normal,build",
                      "--prefix", "none", "--format", "{p}").splitlines()
        keys = set()
        for line in lines:
            found = re.match(r"^([\w-]+) v(\S+)", line)
            if not found or len(packages.get(found.groups(), [])) != 1:
                raise ValueError(f"Unresolved or ambiguous entry in {tag} tree")
            keys.add(found.groups())
        if (name, BUILD["VERSION"]) not in keys:
            raise ValueError(f"Unexpected {name} version")
        counts[tag] = len(keys)
        for key in keys:
            usage.setdefault(key, []).append(tag)
    return [(packages[key][0], usage[key]) for key in sorted(usage)], counts


def documents(folder, deep=False):
    # Limit collection to notice files. Do not copy sources, binaries or data.
    excluded = {".git", "tests", "test", "testdata", "examples", "benches", "target"}
    def fail(exc):
        raise exc

    if not folder.exists():
        return
    for root, dirs, names in os.walk(folder, onerror=fail):
        dirs[:] = sorted(d for d in dirs if d not in excluded and
                         (deep or d.lower() == "licenses") and not (Path(root) / d).is_symlink())
        for name in sorted(names):
            if DOC.match(name) or Path(root).name.lower() == "licenses":
                p = Path(root) / name
                if p.suffix.lower() not in {".py", ".rs", ".c", ".h", ".sh", ".in", ".json"}:
                    yield p


def native_documents(base, name):
    if name == "v8":
        # Also collect nested native components, not the unrelated Chromium Rust vendor tree.
        yield from documents(base / "v8")
        yield from documents(base / "v8/third_party", True)
        for d in sorted((base / "third_party").iterdir()):
            if d.is_dir() and d.name != "rust":
                yield from documents(d, True)
    elif name.endswith(("-sys", "_sys")) or name in {"ring", "tree-sitter", "aws-lc-rs"}:
        for d in sorted(base.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                yield from documents(d, True)


class RustText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rs", type=Path, required=True, help="Prepared codex-rs directory")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--build-log", type=Path, help="Optional clean app-server Cargo build log")
    parser.add_argument("--cache", type=Path, help="Pinned license cache, defaults to OUT/license-cache")
    parser.add_argument("--fetch", action="store_true", help="Download missing pinned texts only")
    parser.add_argument("--supplements", type=Path, help="Reviewed extra texts under NAME-VERSION/")
    args = parser.parse_args()
    rs = args.rs.resolve()
    lock = digest((rs / "Cargo.lock").read_bytes())
    if lock != BUILD["CHANGES"]["codex-rs/Cargo.lock"]:
        raise ValueError("Unexpected prepared Cargo.lock")
    sysroot = subprocess.check_output(["rustc", "--print", "sysroot"], cwd=rs).decode().strip()
    rust = Path(sysroot) / "share/doc/rust"
    toolchain = subprocess.check_output(["rustc", "--version"], cwd=rs).decode().split()[1]
    cache = args.cache or args.out / "license-cache"
    checksums = {(i["name"], i["version"]): i["checksum"]
                 for i in tomllib.loads((rs / "Cargo.lock").read_text("utf-8"))["package"]
                 if "checksum" in i}
    packages, counts = read_graph(rs)
    v8 = next(Path(pkg["manifest_path"]).parent for pkg, _ in packages if pkg["name"] == "v8")
    references, generic, icu = {}, [], None
    texts, inventory, missing, native = {}, [], [], {}

    def collect(path, label, content=None):
        if path.is_symlink():
            raise ValueError(f"Review symlink {label}")
        if content is None:
            content = path.read_text("utf-8-sig")
        if "\x00" in content or not content.strip():
            raise ValueError(f"Review non-text or empty notice {label}")
        key = digest(content.encode())
        entry = texts.setdefault(key, {"labels": set(), "text": content})
        entry["labels"].add(label)
        return key

    for pkg, tags in packages:
        name = pkg["name"]
        key = f"{name}-{pkg['version']}"
        base = Path(pkg["manifest_path"]).parent
        source = pkg["source"]
        if not source:
            source = "Codex " + BUILD["COMMIT"]
            parent = rs.parent
        elif source.startswith("git+https://"):
            parent = next(p for p in (base, *base.parents) if (p / ".git").exists())
        elif source == "registry+https://github.com/rust-lang/crates.io-index":
            parent = base
            source = f"https://static.crates.io/crates/{name}/{key}.crate"
        else:
            raise ValueError(f"Review package origin for {key}")
        files = set(documents(base))
        if parent != base:
            files.update(documents(parent))
        if pkg["license_file"]:
            files.add(base / pkg["license_file"])
        direct = {collect(f, f"{key}/{f.relative_to(parent).as_posix()}") for f in sorted(files)}
        extra = set()
        if args.supplements:
            for f in documents(args.supplements / key):
                extra.add(collect(f, f"{key}/supplement/{f.name}"))
        if not (direct or extra):
            vcs = base / ".cargo_vcs_info.json"
            rev = json.loads(vcs.read_text("utf-8"))["git"]["sha1"] if vcs.exists() else None
            if key == "difflib-0.4.0":
                # This exact release lacks VCS metadata. All six published Rust files
                # match this revision, including its tests and example.
                rev = "f035fb8e656f27119e23eca9d5b996df14f3885e"
            if rev and any("/" + rev + "/" in path for path in PINS):
                f, url = upstream(cache, args.fetch, rev)
                extra.add(collect(f, key + " " + url))
                references[key] = url
            elif key in MANIFEST_MIT:
                if (rev, checksums.get((name, pkg["version"]))) != MANIFEST_MIT[key] or pkg["license"] != "MIT":
                    raise ValueError("Recheck MIT declaration and archive for " + key)
                f, url = upstream(cache, args.fetch, "v3.26.0")
                grant = f.read_text("utf-8").split("Permission is hereby granted", 1)[1]
                credits = ", ".join(a.split("<")[0].strip() for a in pkg["authors"])
                ref = pkg["repository"].removesuffix(".git") + "/tree/" + rev
                text = (f"{key} — MIT License\nAuthors as credited by the package: {credits}\n"
                        f"Source declaration: {ref}/Cargo.toml\n"
                        f"No separate copyright line in this release. MIT terms from {url}\n\n"
                        "Permission is hereby granted" + grant)
                extra.add(collect(f, key + " (manifest attribution and MIT terms)", text))
                references[key] = ref
            elif "Apache-2.0" in (pkg["license"] or ""):
                generic.append(key)
                f = rust / "licenses/Apache-2.0.txt"
                extra.add(collect(f, key + " (declared Apache-2.0 option, standard text)"))
                lib = base / ("lib.rs" if name == "fxhash" else "src/lib.rs")
                body = lib.read_text("utf-8")
                if "Copyright" in body[:200]:
                    header = body.split("*/", 1)[0] + "*/" if body.startswith("/*") else body.split("\n\n", 1)[0]
                    extra.add(collect(lib, key + " (source header)", header))
            else:
                missing.append(key)
                if pkg["license"] == "MIT":
                    f, url = upstream(cache, args.fetch, "v3.26.0")
                    authors = ", ".join(a.split("<")[0].strip() for a in pkg["authors"])
                    extra.add(collect(f, f"{key} (manifest authors: {authors}. MIT template only) {url}"))
        nested = {collect(f, f"{key}/{f.relative_to(base).as_posix()}")
                  for f in native_documents(base, name)}
        if name == "debugserver-types":
            f, url = upstream(cache, args.fetch, "331d48971b70b3e5c825760b43e389ca5671d347")
            nested.add(collect(f, key + " generated protocol types, Microsoft Debug Adapter Protocol " + url))
        if name == "deno_core_icudata":
            icu = digest((base / "src/icudtl.dat").read_bytes())
            if icu != digest((v8 / "third_party/icu/common/icudtl.dat").read_bytes()):
                raise ValueError("ICU data mismatch")
            nested.add(collect(v8 / "third_party/icu/LICENSE", f"{key} ICU data SHA-256 {icu}"))
        if nested or pkg.get("links") or name == "v8":
            native[key] = {"links": pkg.get("links"), "nested_texts": len(nested)}
        inventory.append({"package": key, "source": source, "license": pkg["license"],
                          "archive_sha256": checksums.get((name, pkg["version"])),
                          "roots": tags, "direct": sorted(direct), "nested": sorted(nested),
                          "supplement": sorted(extra)})
    doc = rust / "COPYRIGHT-library.html"
    std = RustText()
    std.feed(doc.read_text("utf-8"))
    std.close()
    collect(doc, f"Rust {toolchain}/COPYRIGHT-library.html (plain text)",
            re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", "".join(std.parts)))
    for f in sorted((rust / "licenses").glob("*.txt")):
        collect(f, f"Rust {toolchain}/licenses/{f.name}")
    numbers = {key: str(i) for i, key in enumerate(sorted(texts), 1)}
    output = [
        "Codex Memory Queue | Windows x64 | Third-party notices",
        f"Codex {BUILD['VERSION']} | {BUILD['COMMIT']} | {TARGET}",
        f"Prepared Cargo.lock SHA-256: {lock}",
        "Source inventory, including build dependencies. It may include unused components.",
        "The official executables may use different build options or native libraries.",
        "See LICENSE, NOTICE, THIRD_PARTY.md and runtime/LICENSE.txt in this distribution.",
        "sandbox covers codex-command-runner and codex-windows-sandbox-setup.",
        "V8 source notices do not establish the exact contents of a prebuilt library.",
        "Numbers refer to shared texts below. Missing texts require review.",
        "",
        "Package | Origin | Declared license | Roots | Text references",
    ]
    for row in inventory:
        refs = row["direct"] + row["supplement"]
        ref = ",".join(numbers[h] for h in refs) or "REVIEW"
        if row["package"] in missing:
            ref += " (template only, REVIEW)"
        if row["package"] in generic:
            ref += " (standard text)"
        if row["nested"]:
            ref += " + nested " + ",".join(numbers[h] for h in row["nested"])
        output.append(" | ".join([row["package"], row["source"], row["license"] or "REVIEW",
                                  ",".join(row["roots"]), ref]))
    for h, n in numbers.items():
        output.extend(["", f"===== {n} =====", *sorted(texts[h]["labels"]), "", texts[h]["text"]])
    body = "\n".join(output) + "\n"
    report = {"target": TARGET, "codex": BUILD["COMMIT"], "lock_sha256": lock,
              "rust": toolchain, "roots": counts, "unique_packages": len(inventory),
              "unique_texts": len(texts), "missing_direct_text": missing,
              "upstream_texts": references, "standard_apache_text": generic, "icu_data_sha256": icu,
              "native_review": native, "text_numbers": numbers, "packages": inventory,
              "notices_sha256": digest(body.encode())}
    if args.build_log:
        log = args.build_log.read_text("utf-8", errors="replace")
        compiled = {f"{n}-{v}" for n, v in re.findall(r"^\s*Compiling ([\w-]+) v(\S+)", log, re.M)}
        expected = {r["package"] for r in inventory if "app-server" in r["roots"]}
        report["log_comparison"] = {"compiling": len(compiled),
                                    "log_only": sorted(compiled - expected),
                                    "tree_only": sorted(expected - compiled)}
    data = json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    scan = (body + data).replace("https://static.crates.io/crates/home/home-", "home-")
    if re.search(r"(?i)(?:\b[a-z]:[\\/]|https?://[^\s/]+@|/Users/|/home/|gh[pousr]_|sk-proj-)", scan):
        raise ValueError("Review possible local path or credential before exporting")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / BINARY).write_bytes(body.encode())
    (args.out / "notices-report.json").write_bytes(data.encode())
    print(f"{len(inventory)} packages; {len(texts)} texts; {len(missing)} require direct texts")
    print(report["notices_sha256"])


if __name__ == "__main__":
    main()
