"""Assemble the Windows release from a verified build and upstream packages."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import zipfile

PYTHON_SHA = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'
NPM_SHA = 'd2lvL89PG2IqUOoF66EeGOUP9swhXcXDrjcEUqf0oEwa6jUWbGGpi6pnZWugr4UsqsHNcPgMlA5JnHINRH6g0Q=='
EXEC_SHA = '967a30b8c39b06985e5b2526dc14f6b2f4c53570bfb7f2cda7e100798ff74734'
ROOT = Path(__file__).resolve().parent
APP = ('main', 'lifecycle', 'wait_archive', 'version_gate', 'validate_upgrade',
       'test_wait_archive', 'fast_intake', 'local_server')


def digest(f, algorithm='sha256'):
    with f.open('rb') as stream:
        return hashlib.file_digest(stream, algorithm)


def copy_runtime(dest, python, cli, executor):
    if (digest(python).hexdigest() != PYTHON_SHA or digest(executor).hexdigest() != EXEC_SHA
            or digest(cli,'sha512').digest() != base64.b64decode(NPM_SHA)):
        raise ValueError("Upstream package mismatch")
    with zipfile.ZipFile(python) as z:
        z.extractall(dest/'runtime')
    out=dest/'bin'
    out.mkdir()
    with tarfile.open(cli) as t:
        for stem in ('bin/codex','bin/codex-code-mode-host','codex-resources/codex-command-runner',
                     'codex-resources/codex-windows-sandbox-setup'):
            name=stem+'.exe'
            with t.extractfile('package/vendor/x86_64-pc-windows-msvc/'+name) as member:
                with (out/Path(name).name).open('xb') as target:
                    shutil.copyfileobj(member,target)
    shutil.copyfile(executor,out/'codex-exec-server.exe')


def assemble(dest, engine):
    shutil.copyfile(engine,dest/'bin/codex-app-server.exe')
    (dest/'app').mkdir()
    for name in APP:
        shutil.copyfile(ROOT/'app'/(name+'.py'),dest/'app'/(name+'.py'))
    for name in ('VERSION','README.md','LICENSE','NOTICE','THIRD_PARTY.md'):
        shutil.copyfile(ROOT/name,dest/name)
    for cmd in sorted(ROOT.glob('*.cmd')):
        (dest/cmd.name).write_bytes(cmd.read_text('ascii').replace('\n','\r\n').encode('ascii'))
    entries = sorted((p.relative_to(dest).as_posix(),digest(p).hexdigest())
                     for p in dest.rglob('*') if p.is_file())
    (dest/'SHA256SUMS').write_bytes(''.join(f'{h}  {name}\n' for name,h in entries).encode())
    zipname=dest.with_suffix('.zip') if '.' not in dest.name else dest.parent/(dest.name+'.zip')
    with zipfile.ZipFile(zipname,'x',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for name in ['SHA256SUMS']+[x for x,_ in entries]:
            z.write(dest/name,'CodexMemoryQueue/'+name)
    checksum=digest(zipname).hexdigest()+'  '+zipname.name+'\n'
    (zipname.parent/(zipname.name+'.sha256')).write_bytes(checksum.encode())
    print(checksum)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('python','cli','executor','engine','dest'):
        p.add_argument('--'+name,required=True,type=Path)
    args=p.parse_args()
    args.dest.mkdir()
    copy_runtime(args.dest,args.python,args.cli,args.executor)
    assemble(args.dest,args.engine)
