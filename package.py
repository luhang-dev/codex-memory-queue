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
APP = ('main', 'lifecycle', 'wait_archive', 'rollout_files', 'version_gate', 'validate_upgrade',
       'test_wait_archive', 'fast_intake', 'local_server', 'updates')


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


def assemble(dest, engine, notices):
    shutil.copyfile(engine,dest/'bin/codex-app-server.exe')
    (dest/'app').mkdir()
    for name in APP:
        shutil.copyfile(ROOT/'app'/(name+'.py'),dest/'app'/(name+'.py'))
    for name in ('VERSION','README.md','README.en.md','LICENSE','NOTICE','THIRD_PARTY.md',
                 'CONTRIBUTING.md','SECURITY.md','docs/demo.svg','engine/README.md'):
        (dest/name).parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT/name,dest/name)
    shutil.copyfile(ROOT/'docs/PYTHON_NOTICES.txt',dest/'PYTHON_NOTICES.txt')
    notice=notices/'THIRD_PARTY_NOTICES.txt'
    report=json.loads((notices/'notices-report.json').read_text('utf8'))
    if report['missing_direct_text']:
        raise ValueError('Review missing third-party license texts')
    comparison=report.get('log_comparison',{})
    if comparison.get('log_only') or comparison.get('tree_only'):
        raise ValueError('Dependency graph differs from the supplied build log')
    if not notice.stat().st_size or digest(notice).hexdigest()!=report['notices_sha256']:
        raise ValueError('Check third-party notices and generation report')
    shutil.copyfile(notice,dest/notice.name)
    for action in ('Install','Pause','Resume','Rollback','Status','Uninstall','Updates','Upgrade'):
        cmd=ROOT/(action+'.cmd')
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
    for name in ('python','cli','executor','engine','notices','dest'):
        p.add_argument('--'+name,required=True,type=Path)
    args=p.parse_args()
    args.dest.mkdir()
    copy_runtime(args.dest,args.python,args.cli,args.executor)
    assemble(args.dest,args.engine,args.notices)
