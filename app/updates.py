"""Signed, per-user GitHub releases. No GitHub credentials or profile data are sent."""
import base64
import io
import json
import os
from pathlib import Path
import msvcrt
import re
import shutil
import stat
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

import lifecycle as lc

REPO = "luhang-dev/codex-memory-queue"
API = f"https://api.github.com/repos/{REPO}/releases?per_page=30"
PUBLIC = "RUNTMSAAAABHLRR/A0IiAx3gSaB5j3LznYiLdfBfyKuUjPBBVT9GGq4aVb7u2DW8Z3qK4AJCbnCqdxP0VdvxA8s6juadeUtV"
LIMIT = 750 * 1024**2
CHECK_INTERVAL = 6 * 3600
VERIFY = r"""
$ErrorActionPreference='Stop'
$k=[Security.Cryptography.CngKey]::Import([Convert]::FromBase64String($env:CMQ_PUBLIC),[Security.Cryptography.CngKeyBlobFormat]::EccPublicBlob)
$s=[Security.Cryptography.ECDsaCng]::new($k)
try {
  $s.HashAlgorithm=[Security.Cryptography.CngAlgorithm]::Sha256
  if (!$s.VerifyData([Convert]::FromBase64String($env:CMQ_PAYLOAD),[Convert]::FromBase64String($env:CMQ_SIGNATURE))) { exit 2 }
} finally { $s.Dispose(); $k.Dispose() }
"""


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def version(text):
    m = re.fullmatch(r"(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})(?:-beta\.([1-9]\d{0,5}))?",text,re.ASCII)
    require(m, "版本格式不符")
    return tuple(int(n) for n in m.groups()[:3]) + (m[4] is None, int(m[4] or 0))


def package_name(ver):
    version(ver)
    return f"CodexMemoryQueue-{ver}-windows-x64.zip"


def payload(ver,channel,size,sha):
    version(ver)
    require(channel in ("stable","beta") and (channel=="stable")==version(ver)[3],"发布通道不符")
    require(type(size) is int and 0<size<=LIMIT and re.fullmatch("[0-9a-f]{64}",sha),"包信息无效")
    return f"cmq-1\n{REPO}\n{channel}\n{ver}\n{package_name(ver)}\n{size}\n{sha}\n".encode("ascii")


def verify_signature(message,signature):
    require(len(base64.b64decode(signature,validate=True))==64,"签名格式无效")
    ps=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    env=dict(os.environ,CMQ_PUBLIC=PUBLIC,CMQ_PAYLOAD=base64.b64encode(message).decode(),
             CMQ_SIGNATURE=signature)
    result=subprocess.run([str(ps),"-NoProfile","-NonInteractive","-Command",VERIFY],
                          env=env,creationflags=subprocess.CREATE_NO_WINDOW,
                          capture_output=True,timeout=20)
    require(result.returncode==0,"未通过发布签名验证")


def allowed_url(url):
    parsed=urllib.parse.urlsplit(url)
    require(parsed.scheme=="https" and parsed.netloc in {
        "api.github.com","github.com","release-assets.githubusercontent.com",
        "objects.githubusercontent.com"},"下载地址不受信任")


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        allowed_url(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def fetch(url,limit,out):
    allowed_url(url)
    request=urllib.request.Request(url,headers={"User-Agent":"CodexMemoryQueue-Windows"})
    deadline=time.monotonic()+300
    with urllib.request.build_opener(Redirect()).open(request,timeout=25) as response:
        require(response.status==200,"下载响应异常")
        while True:
            block=response.read(512*1024)
            if not block:
                break
            limit-=len(block)
            require(limit>=0 and time.monotonic()<deadline,"下载超过限制")
            out.write(block)


def read_json(url,limit):
    dest=io.BytesIO()
    fetch(url,limit,dest)
    return json.loads(dest.getvalue())


def choose(releases,channel,current,skip=None):
    require(channel in ("stable","beta"),"未知通道")
    found=[]
    for release in releases:
        tag=release.get("tag_name","")
        if release.get("draft") is not False or not tag.startswith("v"):
            continue
        ver=tag[1:]
        try:
            key=version(ver)
        except ValueError:
            continue
        if release.get("prerelease") is not (not key[3]) or (not key[3] and channel!="beta"):
            continue
        if key<=version(current) or skip and key<=version(skip):
            continue
        names={a.get("name") for a in release.get("assets",[]) if a.get("state")=="uploaded"}
        if {package_name(ver),"update.json"}<=names:
            found.append((key,ver))
    return max(found)[1] if found else None


def unpack(archive,dest,ver):
    with zipfile.ZipFile(archive) as z:
        require(len(z.infolist())<=1024 and sum(x.file_size for x in z.infolist())<=2500*1024**2,
                "包展开后超出限制")
        seen=set()
        for member in z.infolist():
            n=member.orig_filename
            parts=n.split("/")
            require(n==member.filename and parts[0]=="CodexMemoryQueue" and len(parts)>1
                    and re.fullmatch(r"[A-Za-z0-9_/.+-]+",n) and n.lower() not in seen
                    and all(p not in ("",".","..") and not p.endswith(".")
                            and not lc._reserved(p) for p in parts)
                    and not stat.S_ISLNK(member.external_attr>>16),"压缩包路径不安全")
            seen.add(n.lower())
            target=dest.joinpath(*parts[1:])
            target.parent.mkdir(parents=True,exist_ok=True)
            with z.open(member) as src,target.open("xb") as out:
                shutil.copyfileobj(src,out)
    lc._verify(dest,lc._manifest(dest),ver)


class IncompatibleRelease(ValueError):
    pass


def obtain(folder,ver):
    url=f"https://github.com/{REPO}/releases/download/v{ver}/"
    meta=read_json(url+"update.json",8192)
    require(meta["version"]==ver,"签名版本不符")
    verify_signature(payload(ver,meta["channel"],meta["size"],meta["sha256"]),meta["signature"])
    archive=folder/"release.zip"
    with archive.open("xb") as out:
        fetch(url+package_name(ver),meta["size"],out)
    require(archive.stat().st_size==meta["size"] and lc._digest(archive)==meta["sha256"],"包校验失败")
    candidate=folder/"candidate"
    unpack(archive,candidate,ver)
    result=subprocess.run([str(candidate/"runtime/python.exe"),"-B","-X","utf8",
                           str(candidate/"app/main.py"),"preflight","--root",str(folder.parent)],
                          cwd=candidate,timeout=480,capture_output=True,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise IncompatibleRelease("新版本隔离验证失败")
    return candidate


def preferences(data):
    return lc._read(data/"updates.json") or {"channel":"stable"}


def busy(data):
    item=lc._read(data/"pending-update.json") or {}
    return bool((item.get("pilot") and not item.get("verified")) or
                (data/"suspended").exists() or (lc._read(data/"pause.json") or {}).get("paused"))


def handle(root,installed,force=False):
    """Caller owns worker.lock. Never fail normal queue processing on network errors."""
    data=root/"data"
    path=data/"updates.json"
    options=preferences(data)
    channel=options["channel"]
    now=int(time.time())
    if options.get("trial")==installed["version"] or (not force and (
            channel=="off" or options.get("next",0)>now)) or busy(data):
        return False
    current=installed["version"]
    options.update(checked=now,next=now+CHECK_INTERVAL)
    if channel=="off":
        channel="stable"
    try:
        ver=choose(read_json(API,3*1024**2),channel,current,
                   options.get("skip") if force else options.get("preflight_failed",options.get("skip")))
        if ver is None:
            options["message"]="未发现可用的更高签名版本"
            lc._write(path,options)
            return False
        with tempfile.TemporaryDirectory(dir=root,prefix="download-",ignore_cleanup_errors=True) as tmp:
            package=obtain(Path(tmp),ver)
            options.pop("preflight_failed",None)
            require(not busy(data) and lc._state(root/"current.json")==installed,"环境变化，延后升级")
            options.update(trial=ver,previous=current,message=f"{ver} 等待本机验证")
            lc._write(path,options)
            lc._manage("upgrade",package,root,None)
            return True
    except Exception as exc:
        # Registration may have succeeded before a status read failed.
        if lc._state(root/"current.json")!=installed:
            return True
        options.pop("trial",None)
        if isinstance(exc,IncompatibleRelease):
            options["preflight_failed"]=ver
            options.update(message="新版本隔离验证失败，保留当前版。修复环境后可立即检查重试。")
            lc._write(path,options)
            return False
        reason=str(exc) if type(exc) is ValueError and re.fullmatch(r"[\u4e00-\u9fff，]+",str(exc)) else type(exc).__name__
        options.update(message=f"更新未完成，保留当前版（{reason}）",next=now+3600)
        lc._write(path,options)
        return False


def finish(root,state,passed):
    """Rollback is allowed only before any pilot side effect, to an intact prior release."""
    data=root/"data"
    opts=preferences(data)
    if opts.get("trial")!=state["version"]:
        return
    if passed:
        opts["message"]="新版本验证通过 "+state["version"]
    else:
        item=lc._read(data/"pending-update.json") or {}
        if (busy(data) or not item.get("blocked") or item.get("pilot")
                or state["previous"]!=opts.get("previous")):
            return
        previous=state["previous"]
        active=lc._read(data/"active.json") or {}
        if not active.get("verified") or active.get("binding",{}).get("manifest")!=state["releases"].get(previous):
            return
        lc._write(data/"last-upgrade-failure.json",item)
        lc._manage("rollback",root,root,None)
        opts.update(skip=state["version"],message=f"复验失败，已回退到 {previous}")
    opts.pop("trial",None)
    lc._write(data/"updates.json",opts)


def summary(data):
    opts=preferences(data)
    checked=opts.get("checked")
    when=time.strftime("%Y-%m-%d %H:%M",time.localtime(checked)) if checked else "尚未检查"
    return f"更新通道 {opts['channel']}，上次检查 {when}。"+opts.get("message","")


def menu(root):
    data=lc._safe(root/"data")
    require(lc._state(root/"current.json"),"请先安装")
    print(summary(data))
    choice=input("1 稳定版 / 2 含内测版 / 3 关闭自动更新 / 4 立即检查并安装 / 回车退出 > ").strip()
    if not choice:
        return 0
    require(choice in ("1","2","3","4"),"无效选项")
    with lc._safe(data/"worker.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        if choice=="4":
            require(not busy(data),"正在验证或已暂停，不能切换版本")
            handle(root,lc._state(root/"current.json"),force=True)
        else:
            opts=preferences(data)
            opts.update(channel={"1":"stable","2":"beta","3":"off"}[choice],next=0)
            lc._write(data/"updates.json",opts)
        print(summary(data))
    return 0
