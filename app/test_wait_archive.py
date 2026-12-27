"""Real signed CLI and an isolated artificial chat. No credentials or model requests."""
import json
import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
import msvcrt
import wait_archive as w
from local_server import Server, HOME, CLI

def extended(path):
    normal = str(path.absolute())
    return Path(normal if normal.startswith("\\\\?\\") else "\\\\?\\" + normal)


def contract(home, *, history=False):
    from contextlib import closing
    result={}
    schema={"state_5":["threads","thread_sections","thread_spawn_edges"],
                      "goals_1":["thread_goals"],"queue_1":["queued_items"],
                      "memories_v2_1":["jobs","stage1_outputs"]}
    if history:
        schema["thread_history_1"]=["thread_turns","thread_history_projection_state"]
    for db,tables in schema.items():
        with closing(sqlite3.connect((home/(db+".sqlite")).as_uri()+"?mode=ro",uri=True)) as c:
            for table in tables:
                row=c.execute("select sql from sqlite_master where type='table' and name=?",(table,)).fetchone()
                if not row:
                    raise ValueError("缺少共享表 "+table)
                result[table]=row[0]
    return result


PROJECTION = "thread_history_projection_state"
REVISION = (11, "thread items revision", 1, bytes.fromhex(
    "A8AE0CD09A26E688167DDCC68CD0105F0CE4D25DD1E058361BE35865ACFEC9A35D7A77D836090493A450945F1679E892"))


def revision_upgrade(probe, live):
    # Only accept the exact two nullable columns left by the newer desktop.
    ddl = probe[PROJECTION]
    return ddl.endswith(")") and live == {
        **probe, PROJECTION: ddl[:-1] + ", items_revision TEXT, items_revision_byte_offset INTEGER)"}


def replay_revision(root, reference):
    """Reproduce migration 11 in a fresh synthetic home, never in the reference."""
    from contextlib import closing
    path = root / "thread_history_1.sqlite"
    source = reference / path.name
    if (not root.name.startswith("probe-") or root.resolve().is_relative_to(HOME.resolve())
            or path.resolve().parent != root.resolve() or path.samefile(source)
            or path.stat().st_nlink != 1):
        raise ValueError("历史库复验必须使用独立样本")
    migrations = "select version,description,success,checksum from _sqlx_migrations order by version"
    layout = "select type,name,sql from sqlite_master where sql is not null order by type,name"
    with closing(sqlite3.connect(source.as_uri()+"?mode=ro", uri=True)) as ref:
        ref.execute("begin")
        expected = ref.execute(migrations).fetchall()
        schema = ref.execute(layout).fetchall()
    with closing(sqlite3.connect(path.as_uri()+"?mode=rw", uri=True)) as db, db:
        db.execute("begin immediate")
        prior = db.execute(migrations).fetchall()
        if ([r[0] for r in prior] != list(range(1,11)) or not all(r[2] == 1 for r in prior)
                or prior + [REVISION] != expected):
            raise ValueError("历史库迁移与已核对的第 11 版不符")
        db.execute("alter table thread_history_projection_state add column items_revision TEXT")
        db.execute("alter table thread_history_projection_state add column items_revision_byte_offset INTEGER")
        db.execute("insert into _sqlx_migrations(version,description,success,checksum,execution_time)"
                   " values(?,?,?,?,0)", REVISION)
        if db.execute(layout).fetchall() != schema:
            raise ValueError("历史库复验结构不一致")
    print("Replayed history migration 11 on artificial paginated chat")


def test(base, long_form=True, desktop=CLI, *, held=False, history_reference=None):
    # Restart Manager expects a lock path below MAX_PATH even on long-path systems.
    root = base.resolve() / ("probe-" + uuid.uuid4().hex[:24])
    lock_sample = root / "thread-writer-locks" / (str(uuid.uuid4()) + ".lock")
    if len(str(lock_sample).encode("utf-16le")) // 2 >= 260:
        raise ValueError("本机应用数据目录过深，无法核对写入占用")
    assert not root.is_relative_to(HOME.resolve())
    root.mkdir()
    (root / 'memories_v2_1.sqlite').touch()
    (root / "config.toml").write_text(
        '[features]\nplugins=false\nmemories=true\n[memories]\nversion="v2"\ngenerate_memories=true\nmin_rollout_idle_hours=12\n',
        encoding='utf-8')
    with Server(root,desktop) as s:
        section = s.call("threadSection/create", {"name":w.NAME})["section"]["id"]
    initial=contract(root)
    t = int(time.time()) - 50000
    ts = datetime.fromtimestamp(t, timezone.utc)
    tid = str(uuid.uuid4())
    file = root / ts.strftime("sessions/%Y/%m/%d") / ("rollout-"+ts.strftime("%Y-%m-%dT%H-%M-%S")+"-"+tid+".jsonl")
    file.parent.mkdir(parents=True, exist_ok=True)
    mode = "paginated" if long_form else "legacy"
    stamp = ts.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    records = [("session_meta",dict(id=tid,timestamp=stamp,history_mode=mode,cwd=str(root),originator="codex_vscode",cli_version="0.177.4",source="vscode",model_provider="openai")),
                           ("response_item",dict(type="message",role="user",content=[dict(type="input_text",text="fixture")]))]
    if held:
        assert mode=="paginated"
        turn=str(uuid.uuid4())
        records[1:1]=[("event_msg",dict(type="task_started",turn_id=turn,started_at=t-1)),
                      ("event_msg",dict(type="user_message",message="fixture"))]
        records.append(("event_msg",dict(type="task_complete",turn_id=turn,completed_at=t,last_agent_message="ok")))
    with file.open("x",encoding="utf-8") as f:
        for index,(kind,data) in enumerate(records):
            line=dict(type=kind,timestamp=stamp,payload=data)
            if held:
                line["ordinal"]=index
            print(json.dumps(line),file=f)
    os.utime(file,(t,t))
    regular_dir=root/"sessions"
    for spelling in (file,extended(file)):
        for directory in (regular_dir,extended(regular_dir)):
            assert w.rollout_in(spelling,directory,tid)
            assert not w.rollout_in(spelling,directory,str(uuid.uuid4()))
            assert not w.rollout_in(spelling.with_name("missing-"+file.name),directory,tid)
    outside=root/"sessions-other"/file.name
    outside.parent.mkdir()
    outside.write_bytes(file.read_bytes())
    for wrong in (outside, extended(outside),regular_dir/".."/outside.parent.name/file.name):
        assert not w.rollout_in(wrong,regular_dir,tid)
    def sql(db,stmt,*args):
        con = sqlite3.connect(root / (db+".sqlite"))
        with con:
            con.execute(stmt,args)
        con.close()
    sql('state_5',"""insert or ignore into threads
        (id,rollout_path,created_at,updated_at,source,model_provider,cwd,title,sandbox_policy,
        approval_mode,preview,thread_source,memory_mode) values(?,?,?,?,'vscode','openai',?,
        'fixture','{"type":"read-only"}','never','fixture','user','enabled')""", tid,str(file),t,t,str(root))
    sql("state_5","update threads set history_mode=? where id=?",mode,tid)
    mem = 'memories_v2_1'
    def move(to):
        with Server(root,desktop) as s:
            s.call("thread/section/move",dict(threadId=tid,sectionId=to))
    move(section)
    if held:
        if history_reference is not None:
            # History is initialized lazily on the first paginated read.
            class HistoryReader(Server):
                probe_methods = {"thread/turns/list"}
            with HistoryReader(root,desktop) as reader:
                reader.call("thread/turns/list",dict(threadId=tid,limit=1))
            replay_revision(root, history_reference)
        test_held(root,desktop,section,tid,file,sql)
        return contract(root,history=True)
    original = "人工保留的标题 · 第 1 版"
    def rename(name):
        with Server(root,desktop) as s:
            s.call("thread/name/set",dict(threadId=tid,name=name))
    if mode == "paginated":
        # An unlabelled sidebar item is a preview, not an empty conversation.
        # Exercise the real name endpoint before assigning the ordinary fixture name.
        preview = "完整的预览，不生成摘要，不添加编号。"*12
        preview_log = root/"preview-receipts.jsonl"
        sql("state_5","update threads set name=null,preview=?,title=?,memory_mode='disabled' where id=?",
            preview,preview,tid)
        def mark_preview():
            return w.try_mark(root,section,tid,w.read_history(preview_log),preview_log,
                              clock=lambda:time.time()+120)
        saved_bytes=file.read_bytes()
        assert mark_preview()==w.DONE
        with Server(root,desktop) as reader:
            shown=reader.call("thread/list",dict(includedThreadIds=[tid],archived=False,
                sectionId=section,modelProviders=[],useStateDbOnly=True))["data"][0]
        assert shown["name"]==w.PREFIX+preview and shown["preview"]==preview
        rename("外部命名器更新的名字")
        assert mark_preview()==w.DONE
        from contextlib import closing
        with closing(w.connect(root)) as db:
            seen=db.execute("select name,memory_mode,archived from threads where id=?",(tid,)).fetchone()
        assert tuple(seen)==(w.PREFIX+"外部命名器更新的名字","disabled",0)
        assert saved_bytes==file.read_bytes() and preview not in preview_log.read_text("utf8")
        sql("state_5","update threads set memory_mode='enabled',preview='fixture' where id=?",tid)
        print("PASS full preview and external rename retain their base, no memory mode or content change")
    rename(original)
    def spelling(p):
        return str(extended(p) if long_form else p)
    sql("state_5","update threads set rollout_path=? where id=?",spelling(file),tid)
    assert w.pending(root,section)==[tid]
    log = root / "receipt.jsonl"
    def get():
        return w.decision(root,section,tid,time.time()+120,w.read_history(log))[0]
    calls = []
    class Trace(Server):
        def call(self, method, params):
            calls.append(method)
            assert method in ("initialize","thread/list","thread/name/set")
            return super().call(method,params)
    def submit(server=Trace, expected=None):
        return w.try_mark(root, section, tid, w.read_history(log), log, server=server,
                          clock=lambda: time.time()+120, expected=expected)
    def verify(title):
        assert file.exists() and child.exists()
        assert w.pending(root,section)==[tid]
        with Server(root,desktop) as s:
            items=s.call("thread/list",dict(includedThreadIds=[tid],archived=False,
                    sectionId=section,modelProviders=[],useStateDbOnly=True))["data"]
            assert len(items)==1 and items[0]["id"]==tid and items[0]["name"]==title, items
            assert items[0]["section"]["id"]==section and items[0]["section"]["name"]==w.NAME
            assert not s.call("thread/list",dict(includedThreadIds=[tid],archived=True,
                    modelProviders=[],useStateDbOnly=True))["data"]

    def fast():
        return w.decision(root,section,tid,time.time()+120,w.read_history(log),intake=True)
    assert "等待官方" in get(),get()
    state, item = w.decision(root,section,tid,time.time()+864000,{})
    assert state == w.REVIEW and "回看期" in item.reason
    new_t = int(time.time())-8*3600
    sql('state_5','update threads set updated_at=?,updated_at_ms=? where id=?',new_t,new_t*1000,tid)
    assert "空闲" in submit()
    status, selected = fast()
    assert status == w.SUBMIT and selected[0] == tid and selected[1] == new_t*1000
    assert selected[3]==spelling(file)
    sql("state_5","update threads set rollout_path=? where id=?",spelling(outside),tid)
    assert fast()[0]=="聊天路径异常"
    sql("state_5","update threads set rollout_path=? where id=?",spelling(file),tid)
    assert w.decision(root,section,tid,time.time(),{},intake=True)[1] is None
    sql('state_5','update threads set updated_at=?,updated_at_ms=? where id=?',t,t*1000,tid)
    sql(mem,"insert into jobs(kind,job_key,status,input_watermark,last_success_watermark,finished_at,retry_remaining) values('memory_stage1',?,'done',?,?,?,3)",tid,t-1,t-1,t+100)
    assert "等待官方" in submit()
    sql(mem,"update jobs set status='failed'")
    assert "失败" in submit()
    sql(mem,"update jobs set status='running',lease_until=?",int(time.time())+3600)
    assert "提取中" in submit()
    assert fast()[1] is None
    sql(mem,"update jobs set status='error',input_watermark=?,retry_at=?,retry_remaining=2",t,int(time.time())+3600)
    assert fast()[1] is None
    sql(mem,"update jobs set status='done',input_watermark=?,last_success_watermark=?",t,t)
    assert get()==w.READY,get()
    assert fast()[0]==w.READY
    assert '撤销' in w.decision(root,section,tid,time.time(),{})[0]
    for excluded in ("disabled","polluted"):
        sql('state_5',"update threads set memory_mode=? where id=?",excluded,tid)
        if mode=="legacy":
            # Legacy name updates reconcile mode from the rollout and can undo
            # a SQLite-only exclusion. The helper must not send such an update.
            assert "不参加记忆" in submit() and "可归档" in fast()[0]
            assert not calls and not log.exists()
            from contextlib import closing
            with closing(w.connect(root)) as db:
                assert db.execute("select memory_mode from threads where id=?",(tid,)).fetchone()[0]==excluded
        else:
            assert get()==w.READY and fast()[0]==w.READY
    sql('state_5',"update threads set memory_mode='enabled' where id=?",tid)
    move(None)
    assert submit()==w.CANCEL and not log.exists()
    assert fast()==(w.CANCEL,None)
    move(section)
    assert get()==w.READY,get()
    print('PASS section, missing/stale, failed, running, grace, disabled, cancel, rejoin')
    sql('queue_1',"insert into queued_items(id,thread_id,payload_json,queue_order,created_at_ms,updated_at_ms) values(?,?,?,0,?,?)",str(uuid.uuid4()),tid,'{}',t*1000,t*1000)
    assert '排队' in submit()
    sql('queue_1',"delete from queued_items where thread_id=?",tid)
    class Change(Trace):
        def __enter__(self):
            sql('state_5','update threads set updated_at=?,updated_at_ms=? where id=?',t+1,(t+1)*1000,tid)
            return super().__enter__()
    assert submit(Change)==w.CANCEL
    assert not log.exists() and file.exists()
    sql('state_5','update threads set updated_at=?,updated_at_ms=? where id=?',t,t*1000,tid)
    print('PASS queued message, concurrent update')
    sql('goals_1',"insert into thread_goals(thread_id,goal_id,objective,status,created_at_ms,updated_at_ms) values(?,?,?,'active',?,?)",tid,str(uuid.uuid4()),'fixture',t*1000,t*1000)
    assert "目标" in submit()
    sql('goals_1',"update thread_goals set status='complete' where thread_id=?",tid)
    cid=str(uuid.uuid4())
    child=file.with_name(file.name.replace(tid,cid))
    child.write_text(file.read_text().replace(tid,cid),encoding='utf-8')
    os.utime(child,(t,t))
    sql('state_5',"""insert into threads
        (id,rollout_path,created_at,updated_at,source,model_provider,cwd,title,sandbox_policy,
        approval_mode,preview,thread_source,memory_mode) values(?,?,?,?,'vscode','openai',?,
        'test-child','{"type":"read-only"}','never','child','user','enabled')""",cid,str(child),t,t,str(root))
    sql('state_5',"insert into thread_spawn_edges(parent_thread_id,child_thread_id,status) values(?,?,'open')",tid,cid)
    assert "单独核实" in submit()
    sql('state_5',"update threads set thread_source='subagent' where id=?",cid)
    sql('state_5',"update threads set rollout_path=? where id=?",spelling(child),cid)
    assert get()==w.READY,get()
    print('PASS active goal, unrelated child, inactive subagent')
    locks = root / 'thread-writer-locks'
    locks.mkdir(exist_ok=True)
    with (locks / (cid+'.lock')).open('a+b') as lock:
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        assert "子线程 " + cid in submit() and not log.exists()
    assert not w.writer_open(root,cid)
    with (locks / (tid+'.lock')).open('a+b') as lock:
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        assert w.OPEN in submit() and w.OPEN in submit() and not log.exists()
    assert get()==w.READY
    assert not calls.count("thread/name/set")
    class Moved(Trace):
        def __enter__(self):
            move(None)
            return super().__enter__()
    assert submit(Moved)==w.CANCEL
    assert not log.exists()
    move(section)
    class Renamed(Trace):
        def call(self,method,params):
            result=super().call(method,params)
            if method=="thread/list":
                rename("提取期间手改标题")
            return result
    assert submit(Renamed)==w.CANCEL
    assert not log.exists()
    verify("提取期间手改标题")
    original = "提取期间手改标题"
    # Force a cursor rollover on a native metadata-only rename.
    sql("state_5","update threads set updated_at_ms=? where id=?",t*1000+999,tid)
    status,initial_check=fast()
    assert status==w.READY, status
    assert submit(expected=(tid,t*1000-1,initial_check.entered,spelling(file)))==w.CANCEL
    for state in ["已归档","上次归档结果不确定，未再次提交，请核查"]:
        assert w.decision(root,section,tid,time.time()+120,{initial_check.key:{"state":state}})[0]==w.LEGACY
    class Busy(Trace):
        def call(self,method,params):
            if method=="thread/name/set":
                raise RuntimeError("already has an active writer")
            return super().call(method,params)
    assert submit(Busy)==w.BUSY and get()==w.READY
    assert submit(expected=initial_check.request)==w.DONE
    verify(w.PREFIX+original)
    first=w.read_history(log)[initial_check.key]
    assert first["file"]==list(initial_check.file)
    assert get()==fast()[0]==submit()==w.DONE
    assert calls.count("thread/name/set")==1
    print("PASS no-output, official title + section + unarchived, idle repeat, cursor",
          mode,initial_check.version,first["version"])
    def update(version):
        with file.open("a",encoding="utf8") as f:
            print(json.dumps(dict(type="response_item",timestamp=stamp,payload=dict(type="message",
                role="user",content=[dict(type="input_text",text="next")]))),file=f)
        os.utime(file,(version,version))
        sql("state_5","update threads set updated_at=?,updated_at_ms=? where id=?",version,version*1000,tid)
    def success(version):
        sql(mem,"update jobs set status='done',input_watermark=?,last_success_watermark=?,finished_at=?",
            version,version,version+20)
    update(t+200)
    assert fast()[0]==w.STALE
    assert submit(Busy)==w.BUSY and get()==w.STALE
    assert submit()==w.CLEARED
    verify(original)
    assert fast()[0]==w.SUBMIT,fast()
    sql(mem,"update jobs set status='failed'")
    assert "失败" in submit()
    verify(original)
    success(t+200)
    sql(mem,"insert into stage1_outputs(thread_id,source_updated_at,raw_memory,rollout_summary,generated_at) values(?,?,'x','x',?)",tid,t+200,t+220)
    class Lost(Trace):
        def call(self,method,params):
            result=super().call(method,params)
            if method=="thread/name/set":
                raise TimeoutError
            return result
    assert submit(Lost)==w.UNKNOWN
    assert get()==w.RECOVER
    assert submit()==submit()==w.DONE
    assert calls.count("thread/name/set")==3
    verify(w.PREFIX+original)
    rename("人工重新命名")
    assert submit()==w.DONE
    verify(w.PREFIX+"人工重新命名")
    rename("人工重新命名")
    assert submit()==w.MANUAL
    verify("人工重新命名")
    update(t+400)
    success(t+400)
    status, review = fast()
    assert status == w.REVIEW and "不一致" in review.reason
    sql(mem,"delete from stage1_outputs")
    rename("用户自己加的"+w.PREFIX)
    assert "已有标记" in submit()
    update(t+600)
    assert fast()[0]==w.SUBMIT
    verify("用户自己加的"+w.PREFIX)
    success(t+600)
    rename("新标题")
    class DuringWrite(Trace):
        def call(self,method,params):
            result=super().call(method,params)
            if method=="thread/name/set":
                update(t+800)
            return result
    assert submit(DuringWrite)==w.STALE
    assert submit()==w.CLEARED and fast()[0]==w.SUBMIT
    verify("新标题")
    rename("新版手改")
    assert fast()[0]==w.SUBMIT
    success(t+800)
    class Rejected(Trace):
        def call(self,method,params):
            if method=="thread/name/set":
                raise TimeoutError
            return super().call(method,params)
    assert submit(Rejected)==submit()==w.UNKNOWN
    verify("新版手改")
    assert calls.count("thread/name/set")==6
    # New entry, no previous official result. Never trigger for an agent-created root.
    from contextlib import closing
    previous_entry = next(reversed(w.read_history(log)))
    move(None)
    time.sleep(0.01)
    move(section)
    sql("state_5","update threads set thread_source='agent_created_thread' where id=?",tid)
    sql(mem,"delete from jobs where job_key=?",tid)
    assert fast()[0]==w.NATURAL,fast()[0]
    assert submit()==w.NATURAL
    later = time.time()+48*3600
    result = w.try_mark(root,section,tid,w.read_history(log),log,server=Trace,clock=lambda:later)
    assert result==w.NATURAL,result
    assert next(reversed(w.read_history(log)))==previous_entry
    verify("新版手改")
    status, pending = w.assess(root,section,tid,later,w.read_history(log),intake=True)
    assert status==w.NATURAL and not w.allow_request(status,pending,root,tid,None)
    if mode=="paginated":
        expired = later+10*86400
        assert w.try_mark(root,section,tid,w.read_history(log),log,server=Trace,clock=lambda:expired)==w.DONE
        status, checked = w.assess(root,section,tid,expired,w.read_history(log),intake=True)
        assert status==w.DONE and checked.expired and "未提取" in w.explain(status,checked)
        assert not w.allow_request(status,checked,root,tid,None)
        verify(w.PREFIX+"新版手改")
    with closing(w.connect(root)) as db:
        latest=db.execute("select updated_at from threads where id=?",(tid,)).fetchone()[0]
    sql(mem,"insert into jobs(kind,job_key,status,input_watermark,last_success_watermark,finished_at,retry_remaining) values('memory_stage1',?,'done',?,?,?,3)",tid,latest,latest,latest+2)
    assert submit()==w.DONE
    verify(w.PREFIX+"新版手改")
    assert calls.count("thread/name/set")==7
    print("PASS agent-created root waits without intake, accepts a later genuine success")
    assert original not in log.read_text("utf8")
    assert contract(root)==initial, "共享库结构被另一端改写"
    assert not (root/"archived_sessions"/file.name).exists()
    print("PASS writer, manual rename, leave, new messages, output, unknown, zero archive requests",
          mode,long_form,sorted(set(calls)))
    return initial


def test_held(root, desktop, section, tid, file, sql):
    from contextlib import closing
    from types import SimpleNamespace
    assert not root.is_relative_to(HOME.resolve()) and root.name.startswith("probe-")
    class IsolatedOwner(Server):
        probe_methods = {"thread/resume","thread/turns/list","thread/inject_items"}

        def close(self):
            self.proc.stdin.close()
            self.proc.wait(timeout=60)

    def state():
        with closing(w.connect(root)) as db:
            return tuple(db.execute("select updated_at_ms,archived,thread_section_id from threads where id=?",
                                    (tid,)).fetchone())
    log=root/"receipt.jsonl"
    gate=SimpleNamespace(record={"identity":{"directory":str(desktop.parent)}},check=lambda:True)
    def submit():
        return w.try_mark(root,section,tid,w.read_history(log),log,gate=gate,clock=lambda:time.time()+130)
    def title(client):
        row,=client.call("thread/list",dict(includedThreadIds=[tid],sectionId=section,archived=False,
                                            useStateDbOnly=True,modelProviders=[]))["data"]
        assert row["id"]==tid and row["section"]["id"]==section
        return row["name"]
    original="持有端手改标题"
    cid=str(uuid.uuid4())
    child=file.with_name(file.name.replace(tid,cid))
    lines=file.read_bytes().replace(tid.encode(),cid.encode()).splitlines()
    meta=json.loads(lines[0])
    meta["payload"]["thread_source"]="subagent"
    lines[0]=json.dumps(meta).encode()
    child.write_bytes(b"\n".join(lines)+b"\n")
    sql("state_5","""insert into threads(id,rollout_path,created_at,updated_at,source,model_provider,cwd,
        title,sandbox_policy,approval_mode,preview,thread_source,memory_mode,history_mode)
        select ?,?,created_at,updated_at,source,model_provider,cwd,'child',sandbox_policy,approval_mode,
        preview,'subagent',memory_mode,history_mode from threads where id=?""",cid,str(child),tid)
    sql("state_5","insert into thread_spawn_edges(parent_thread_id,child_thread_id,status) values(?,?,'open')",tid,cid)
    with IsolatedOwner(root,desktop) as owner:
        owner.call("thread/resume",dict(threadId=cid,approvalPolicy="never",sandbox="read-only",excludeTurns=True))
        owner.call("thread/turns/list",dict(threadId=cid,limit=1))
        child_before=child.read_bytes()
        assert w.desktop_owner(w.writer_owners(root,cid),desktop)
        thread=owner.call("thread/resume",dict(threadId=tid,approvalPolicy="never",sandbox="read-only",
                                               excludeTurns=True))["thread"]
        assert thread["status"]["type"]=="idle"
        assert owner.call("thread/turns/list",dict(threadId=tid,limit=1))["data"][0]["status"]=="completed"
        owner.call("thread/name/set",dict(threadId=tid,name=original))
        assert title(owner)==original
        assert w.desktop_owner(w.writer_owners(root,tid),desktop),w.writer_owners(root,tid)
        before=file.read_bytes()
        ms=state()[0]
        sql("memories_v2_1","""insert into jobs(kind,job_key,status,input_watermark,last_success_watermark,
            finished_at,retry_remaining) values('memory_stage1',?,'done',?,?,?,3)""",tid,ms//1000,ms//1000,ms//1000+1)
        # Only in this synthetic home, vary the projected status independently
        # from the active recorder to exercise slow generation and index lag.
        sql("thread_history_1","update thread_turns set status='inProgress' where thread_id=?",tid)
        assert w.OPEN in submit() and not log.exists()
        sql("thread_history_1","update thread_turns set status='completed' where thread_id=?",tid)
        sql("thread_history_1","update thread_history_projection_state set next_rollout_byte_offset=0 where thread_id=?",tid)
        assert w.OPEN in submit() and not log.exists()
        sql("thread_history_1","update thread_history_projection_state set next_rollout_byte_offset=? where thread_id=?",len(before),tid)
        sql("thread_history_1","update thread_turns set status='inProgress' where thread_id=?",cid)
        blocked=submit()
        assert cid in blocked and w.OPEN in blocked and not log.exists(),blocked
        sql("thread_history_1","update thread_turns set status='completed' where thread_id=?",cid)
        result=submit()
        assert result==w.DONE,result
        assert child.read_bytes()==child_before and w.desktop_owner(w.writer_owners(root,cid),desktop)
        assert title(owner)==w.PREFIX+original and file.read_bytes()==before
        after=state()
        assert after[1:]==(0,section)
        first=log.read_bytes()
        assert submit()==w.DONE and log.read_bytes()==first and state()==after
        assert w.desktop_owner(w.writer_owners(root,tid),desktop)
        owner.call("thread/inject_items",dict(threadId=tid,items=[dict(type="message",role="user",
                   content=[dict(type="input_text",text="fixture_followup")])]))
        assert title(owner)==w.PREFIX+original
        assert file.read_bytes().startswith(before) and b"fixture_followup" in file.read_bytes()
        assert w.decision(root,section,tid,time.time()+130,w.read_history(log))[0]==w.STALE
        owner.call("thread/name/set",dict(threadId=tid,name="持有端再次手改"))
        assert title(owner)=="持有端再次手改"
        assert submit()!=w.DONE and log.read_bytes()==first
        owner.call("thread/section/move",dict(threadId=tid,sectionId=None))
        assert submit()==w.CANCEL
        assert state()[1:]==(0,None)
    print("PASS real idle parent and child writers, busy/lag guards, unchanged original bytes, owner readback, followup, rename, leave",
          desktop,ms,after[0])
