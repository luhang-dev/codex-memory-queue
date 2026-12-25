"""Create a signed updater record locally. The non-exportable key stays in Windows CNG."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import os
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"app"))
import updates

SIGN=r"""
$ErrorActionPreference='Stop'
$k=[Security.Cryptography.CngKey]::Open('CodexMemoryQueue-Release-v1')
$s=[Security.Cryptography.ECDsaCng]::new($k)
try {
  if ([Convert]::ToBase64String($k.Export([Security.Cryptography.CngKeyBlobFormat]::EccPublicBlob)) -cne $env:CMQ_PUBLIC){throw 'unrecognized signer'}
  $s.HashAlgorithm=[Security.Cryptography.CngAlgorithm]::Sha256
  [Convert]::ToBase64String($s.SignData([Convert]::FromBase64String($env:CMQ_PAYLOAD)))
} finally { $s.Dispose(); $k.Dispose() }
"""


def sign(message):
    ps=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    env=dict(os.environ,CMQ_PUBLIC=updates.PUBLIC,CMQ_PAYLOAD=base64.b64encode(message).decode())
    sig=subprocess.check_output([str(ps),"-NoProfile","-NonInteractive","-Command",SIGN],
                                env=env,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW).decode().strip()
    updates.verify_signature(message,sig)
    return sig


def main(path):
    version=(ROOT/"VERSION").read_text().strip()
    channel="stable" if updates.version(version)[3] else "beta"
    if path.name!=updates.package_name(version):
        raise ValueError("Unexpected file")
    with zipfile.ZipFile(path) as z:
        if z.read("CodexMemoryQueue/VERSION").decode().strip()!=version or z.testzip():
            raise ValueError("Archive does not match")
    with path.open("rb") as f:
        digest=hashlib.file_digest(f,"sha256").hexdigest()
    size=path.stat().st_size
    signature=sign(updates.payload(version,channel,size,digest))
    with path.with_name("update.json").open("x",encoding="utf8") as f:
        json.dump(dict(version=version,channel=channel,size=size,sha256=digest,signature=signature),f,indent=2)


if __name__=="__main__":
    main(Path(sys.argv[1]))
