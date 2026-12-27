"""Synthetic queues. No account, user titles, model requests or scheduler changes."""
import os
from pathlib import Path
from functools import partial
import json
import sqlite3
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import Mock, patch
from contextlib import closing

if os.name == "nt":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
    import wait_archive as w
    import fast_intake as fast


@unittest.skipUnless(os.name == "nt", "Windows")
class Queue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.section = str(uuid.uuid4())
        self.id = str(uuid.uuid4())
        self.name = "自然处理"
        self.log = self.home/"receipt.jsonl"
        self.now = int(time.time())
        self.t = self.now - 180
        self.ms = self.t * 1000
        self.entered = (self.now - 120) * 1000
        self.file = self.home/"sessions"/(self.id+".jsonl")
        self.file.parent.mkdir()
        self.file.write_bytes(b"fixture")
        os.utime(self.file, (self.t, self.t))
        (self.home/"config.toml").write_text(
            '[features]\nmemories=true\n[memories]\nversion="v2"\nmin_rollout_idle_hours=12\n')
        schemas = {
            "state_5": """create table thread_sections(id,name);
                create table threads(id,updated_at,updated_at_ms,memory_mode,thread_source,
                    source,attached_thread_parent_id,section_entered_at_ms,is_pinned,rollout_path,
                    preview,history_mode,name,title,archived,thread_section_id);
                create table thread_spawn_edges(parent_thread_id,child_thread_id);""",
            "memories_v2_1": """create table jobs(kind,job_key,status,input_watermark,last_success_watermark,
                                      finished_at,retry_at,retry_remaining,lease_until);
                create table stage1_outputs(thread_id,source_updated_at);""",
            "goals_1": "create table thread_goals(thread_id,status)",
            "queue_1": "create table queued_items(thread_id)"}
        for db, ddl in schemas.items():
            with closing(sqlite3.connect(self.home/(db+".sqlite"))) as c:
                c.executescript(ddl)
        self.sql("insert into thread_sections values(?,?)", self.section, w.NAME)
        self.sql("""insert into threads values(?,?,?,'enabled','agent_created_thread','vscode',
            null,?,0,?,'test','paginated',?,'',0,?)""", self.id, self.t, self.ms, self.entered,
                 str(self.file), self.name, self.section)
        self.calls = []
        self.bump = 0
        self.lost = False

    def sql(self, stmt, *args, db="state_5"):
        with closing(sqlite3.connect(self.home/(db+".sqlite"))) as c, c:
            return c.execute(stmt,args).fetchall()

    def job(self, result="done", output=True, version=None, ended=None):
        v = self.t if version is None else version
        db = "memories_v2_1"
        self.sql("delete from jobs",db=db)
        self.sql("delete from stage1_outputs",db=db)
        self.sql("insert into jobs values('memory_stage1',?,?,?,?,?,null,2,?)",
                 self.id,result,v,v if result=="done" else None,
                 v+2 if ended is None else ended,self.now+300,db=db)
        if output:
            self.sql("insert into stage1_outputs values(?,?)",self.id,v,db=db)

    def read(self):
        return w.decision(self.home,self.section,self.id,self.now,w.read_history(self.log),intake=True)[0]

    def rename(self):
        return w.try_mark(self.home,self.section,self.id,w.read_history(self.log),self.log,
                          server=self.server,clock=lambda:self.now)

    def title(self):
        return self.sql("select name from threads")[0][0]

    def server(self, home):
        case=self
        assert home==case.home
        class Client:
            def __enter__(self):
                return self

            def __exit__(self,*args):
                pass

            def call(self,method,params):
                if method=="thread/list":
                    ms,preview=case.sql("select updated_at_ms,preview from threads")[0]
                    return {"data":[dict(id=case.id,name=case.title(),preview=preview,updatedAt=ms//1000,
                        sectionEnteredAt=case.entered//1000, section=dict(id=case.section,name=w.NAME),
                        status=dict(type="idle"))]}
                case.assertEqual(method,"thread/name/set")
                case.assertEqual(params["threadId"],case.id)
                case.calls.append(params["name"])
                case.sql("update threads set name=?,updated_at_ms=updated_at_ms+?,updated_at=(updated_at_ms+?)/1000",
                         params["name"],case.bump,case.bump)
                if case.lost:
                    raise TimeoutError()
        return Client()

    def test_natural_does_not_enter_intake_or_get_a_false_marker(self):
        with patch.object(fast,"process") as send:
            lines=w.run(self.home,self.section,self.home,execute=True,accelerate=True)
            send.assert_not_called()
        self.assertIn(w.NATURAL,lines[0])
        self.assertFalse(self.log.exists())
        self.assertEqual(self.title(),self.name)

    def test_quota_recovery_waits_for_the_selected_chats_latest_success(self):
        self.sql("update threads set thread_source='user'")
        for flag in ("enabled", "fast-enabled"):
            (self.home / flag).touch()
        journal = self.home / "intake.jsonl"
        quota = {"usedPercent": 99, "resetsAt": self.now - 1}
        calls = []
        requests = []
        case = self

        class LocalIntake(fast.Intake):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def call(self, method, params):
                calls.append(method)
                if method == "account/rateLimits/read":
                    return {"rateLimits": {"secondary": quota}}
                if method == "thread/start":
                    return {"thread": {"id": "worker", "source": "exec"}}
                case.assertEqual(method, "turn/start")
                requests.append(self.request)
                return {"reply": "OK"}

            def observe(self, finish):
                # The acknowledgement arrives before the official job finishes.
                case.job("running", output=False)
                return finish()

        gate = Mock(record={"identity": {"directory": str(self.home)}})
        def tick():
            return w.run(self.home, self.section, self.home, execute=True, accelerate=True, gate=gate)[0]

        with patch.object(fast, "HOME", self.home), patch.object(w, "SECTION", self.section), \
                patch.object(fast, "Intake", LocalIntake), \
                patch.object(w, "try_mark", partial(w.try_mark, server=self.server)):
            self.assertIn("额度保护", tick())
            self.assertEqual(calls, ["account/rateLimits/read"])
            self.assertFalse(journal.exists())
            self.assertEqual(self.title(), self.name)
            quota["usedPercent"] = 0
            tick()
            self.assertEqual(requests, [(self.id, self.ms, self.entered, str(self.file))])
            self.assertIn("官方提取中", tick())
            self.assertFalse(self.calls)
            self.assertFalse(self.log.exists())
            self.job(output=False)
            self.assertIn("无单条输出", tick())
            receipts = self.log.read_bytes()
            self.assertIn("可归档", tick())
            self.assertEqual(self.log.read_bytes(), receipts)
        self.assertEqual(calls, ["account/rateLimits/read"] * 2 + ["thread/start", "turn/start"])
        self.assertEqual(self.calls, [w.PREFIX + self.name])
        self.assertEqual(w.pending(self.home, self.section), [self.id])
        events = [json.loads(line) for line in journal.read_bytes().splitlines()]
        self.assertEqual([e["id"] for e in events if e["result"] == "trigger"], [self.id])

    def test_excluded_user_chat_never_submits_or_fabricates_success(self):
        self.sql("update threads set thread_source='user', memory_mode='disabled'")
        with patch.object(fast, "process") as submit, \
                patch.object(w, "try_mark", partial(w.try_mark, server=self.server)):
            for mode in ("disabled", "polluted"):
                self.sql("update threads set memory_mode=?", mode)
                report = w.run(self.home, self.section, self.home, execute=True, accelerate=True)
                self.assertIn("不参加记忆", report[0])
                self.assertNotIn("官方已处理", report[0])
                self.assertEqual(self.title(), w.PREFIX + self.name)
                self.assertEqual(self.sql("select memory_mode,archived from threads"), [(mode, 0)])
            submit.assert_not_called()
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.sql("select * from jobs", db="memories_v2_1"))

    def test_no_review_at_24_hours_unless_there_is_a_real_anomaly(self):
        self.now=self.entered//1000+86400-1
        self.assertEqual(self.read(),w.NATURAL)
        self.now+=1
        self.assertEqual(self.read(),w.NATURAL)
        self.assertFalse(self.log.exists())
        self.job('error',output=False)
        self.sql("update jobs set retry_remaining=0",db="memories_v2_1")
        self.assertEqual(self.read(),w.REVIEW)
        self.assertEqual(self.rename(),w.REVIEWED)
        self.assertEqual(self.title(),w.REVIEW_PREFIX+self.name)
        self.assertEqual(self.rename(),w.REVIEWED)
        self.job()
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.title(),w.PREFIX+self.name)
        self.assertEqual(len(self.calls),2)
        self.assertNotIn(self.name,self.log.read_text("utf8"))

    def test_late_followup_delays_review(self):
        self.now=self.entered//1000+2*86400
        self.sql("update threads set updated_at=?, updated_at_ms=?",self.now-600,(self.now-600)*1000)
        self.assertEqual(self.read(),w.NATURAL)

    def test_age_out_has_millisecond_boundary_and_no_phantom_success(self):
        self.sql("update threads set updated_at_ms=updated_at_ms+850")
        self.now=self.t+10*86400+0.850
        self.assertEqual(self.rename(),w.NATURAL)
        self.now+=0.002
        self.assertEqual(self.rename(),w.DONE)
        for i in range(2):
            state,ck=w.assess(self.home,self.section,self.id,self.now,w.read_history(self.log),intake=True)
            self.assertEqual(state,w.DONE)
            self.assertIn("未提取",w.explain(state,ck))
            self.assertNotIn("官方已处理",w.explain(state,ck))
            self.assertFalse(w.allow_request(state,ck,self.home,self.id,None))
            self.assertIsNone(ck.finished)
            self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.sql("select * from jobs",db="memories_v2_1"))
        receipt=next(iter(w.read_history(self.log).values()))
        self.assertTrue(receipt["expired"])
        self.assertIsNone(receipt["finished"])
        self.assertEqual(receipt["proof"],[None]*4)
        self.job()
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(len(self.calls),1)
        self.assertFalse(next(iter(w.read_history(self.log).values()))["expired"])
        state,ck=w.assess(self.home,self.section,self.id,self.now,w.read_history(self.log),intake=True)
        self.assertIn("官方已处理",w.explain(state,ck))
        self.assertFalse(ck.expired)
        self.sql("delete from jobs",db="memories_v2_1")
        self.sql("delete from stage1_outputs",db="memories_v2_1")
        self.assertEqual(self.rename(),w.CLEARED)
        self.assertEqual(self.rename(),w.REVIEWED)

    def test_configured_window_uses_content_age_and_rechecks_after_followup(self):
        with (self.home/"config.toml").open("a") as f:
            f.write("max_rollout_age_days = 3\n")
        self.now=self.t+3*86400+1
        self.assertEqual(self.rename(),w.DONE)
        later=self.now-90
        self.file.write_bytes(b"additional user message")
        os.utime(self.file,(later,later))
        self.sql("update threads set updated_at=?,updated_at_ms=?",later,later*1000)
        self.assertEqual(self.rename(),w.CLEARED)
        self.assertEqual(self.title(),self.name)
        self.assertEqual(self.read(),w.NATURAL)

    def test_age_out_never_applies_to_other_or_unknown_sources(self):
        self.now+=12*86400
        for source in ("user",None,"voice_chat","chatgpt_handoff","subagent","unknown"):
            self.sql("update threads set thread_source=?",source)
            self.assertNotIn(self.read(),(w.SUBMIT,w.READY,w.DONE))
        self.assertFalse(self.calls)

    def test_expired_ai_still_checks_writers_turns_and_competing_jobs(self):
        self.now+=12*86400
        with patch.object(w,"writer_owners",return_value=None):
            self.assertIn(w.OPEN,self.rename())
        self.sql("insert into queued_items values(?)",self.id,db="queue_1")
        self.assertIn("排队",self.rename())
        self.sql("delete from queued_items",db="queue_1")
        for state in ("running","failed","error","pending","unrecognized"):
            self.job(state,output=False)
            self.assertNotIn(self.read(),(w.DONE,w.READY,w.SUBMIT))
        self.job(version=self.t-10)
        self.sql("update jobs set lease_until=null",db="memories_v2_1")
        self.assertEqual(self.read(),w.READY)
        self.sql("update stage1_outputs set source_updated_at=source_updated_at-1",db="memories_v2_1")
        self.assertNotIn(self.read(),(w.DONE,w.READY,w.SUBMIT))
        self.assertFalse(self.calls)

    def test_deleted_proof_cannot_be_reinterpreted_as_normal_expiry(self):
        self.job()
        self.assertEqual(self.rename(),w.DONE)
        self.sql("delete from jobs",db="memories_v2_1")
        self.sql("delete from stage1_outputs",db="memories_v2_1")
        self.now+=12*86400
        self.assertEqual(self.rename(),w.CLEARED)
        self.assertEqual(self.rename(),w.REVIEWED)
        self.assertEqual(self.rename(),w.REVIEWED)
        self.assertEqual(self.title(),w.REVIEW_PREFIX+self.name)

    def test_full_unnamed_preview_is_preserved_and_not_logged(self):
        preview=" 词语与案例 / 第二次整理 · 数据 🌿"*16
        preview=preview.strip()
        self.sql("update threads set name=null, preview=?,memory_mode='disabled'",preview)
        self.assertIn(preview,w.display_report(self.home,self.section,self.id+"  等待"))
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.title(),w.PREFIX+preview)
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(len(self.calls),1)
        self.assertNotIn(preview,self.log.read_text("utf8"))
        self.assertEqual(self.sql("select preview,memory_mode from threads")[0],(preview,"disabled"))
        self.assertTrue(next(iter(w.read_history(self.log).values()))["from_preview"])

    def test_external_retitle_or_marker_removal(self):
        self.job()
        self.assertEqual(self.rename(),w.DONE)
        self.sql("update threads set name='新标题'")
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.title(),w.PREFIX+"新标题")
        self.sql("update threads set name='新标题'")
        self.assertEqual(self.rename(),w.MANUAL)
        self.assertEqual(self.title(),"新标题")
        self.assertIn("可归档",w.run(self.home,self.section,self.home)[0])
        self.assertEqual(len(self.calls),2)

    def test_external_retitle_between_checks_cancels_stale_write(self):
        self.sql("update threads set name=null, memory_mode='disabled'")
        client=self.server(self.home)
        orig=client.call
        def competing(method,params):
            result=orig(method,params)
            if method=="thread/list":
                self.sql("update threads set name='另一个命名器完成了'")
            return result
        client.call=competing
        with patch.object(self,"server",return_value=client):
            self.assertEqual(self.rename(),w.CANCEL)
        self.assertFalse(self.calls)
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.title(),w.PREFIX+"另一个命名器完成了")

    def test_external_retitle_during_last_writer_check_is_not_overwritten(self):
        self.job()
        def change(*args):
            if self.log.exists():
                self.sql("update threads set name='最后一次查询时的新名字'")
            return None
        with patch.object(w,"wait_reason",side_effect=change):
            self.assertEqual(self.rename(),w.CANCEL)
        self.assertFalse(self.calls)
        self.assertEqual(self.title(),"最后一次查询时的新名字")
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.title(),w.PREFIX+"最后一次查询时的新名字")

    def test_manual_removal_during_revocation_does_not_report_a_lost_proof(self):
        self.job(output=False)
        self.assertEqual(self.rename(),w.DONE)
        self.sql("delete from jobs",db="memories_v2_1")
        original=w.try_mark
        def remove(*args,**kwargs):
            self.sql("update threads set name=?",self.name)
            return original(*args,**kwargs)
        with patch.object(w,"try_mark",side_effect=remove):
            lines=w.run(self.home,self.section,self.home,execute=True,accelerate=True)
        self.assertNotIn("可归档",lines[0])
        self.assertNotIn("已处理",lines[0])
        self.assertEqual(self.title(),self.name)

    def test_legacy_rename_loses_agent_source_does_not_confirm_expiry(self):
        t=self.t-11*86400
        os.utime(self.file,(t,t))
        self.sql("update threads set history_mode='legacy',title=name,updated_at=?,updated_at_ms=?",t,t*1000)
        client=self.server(self.home)
        call=client.call
        def indexed(method,params):
            result=call(method,params)
            if method=="thread/name/set":
                self.sql("update threads set title=name,thread_source=null")
            return result
        client.call=indexed
        original=w.try_mark
        def issue(*args,**kwargs):
            return original(*args,**kwargs,server=lambda home:client)
        with patch.object(w,"try_mark",side_effect=issue), patch.object(fast,"process") as send:
            lines=w.run(self.home,self.section,self.home,execute=True,accelerate=True)
            send.assert_not_called()
        self.assertNotIn("可归档",lines[0])
        self.assertEqual(self.title(),self.name)
        self.assertNotIn(w.DONE,[json.loads(x)["state"] for x in self.log.read_bytes().splitlines()])
        self.assertEqual(len(self.calls),2)

    def test_compressed_child_identity_projection_and_activity(self):
        try:
            from compression import zstd
        except ImportError:
            self.skipTest("requires packaged Python 3.14")
        self.job()
        cid=str(uuid.uuid4())
        plain=self.file.with_name(cid+".jsonl")
        physical=Path(str(plain)+".zst")
        body=(json.dumps(dict(type="session_meta",payload=dict(id=cid)))+"\n").encode()+b"x"*256
        physical.write_bytes(zstd.compress(body))
        self.sql("""insert into threads values(?,?,?,'enabled','subagent','vscode',
                 null,null,0,?,'test','paginated','child','',0,null)""",cid,self.t,self.ms,str(plain))
        self.sql("insert into thread_spawn_edges values(?,?)",self.id,cid)
        history="thread_history_1"
        self.sql("create table thread_turns(thread_id,status,rollout_ordinal,rollout_end_byte_offset)",db=history)
        self.sql("create table thread_history_projection_state(thread_id,next_rollout_byte_offset)",db=history)
        self.sql("insert into thread_turns values(?,'completed',0,?)",cid,len(body),db=history)
        self.sql("insert into thread_history_projection_state values(?,?)",cid,len(body)-1,db=history)
        self.assertIn("子线程文件",self.rename())
        self.sql("update thread_history_projection_state set next_rollout_byte_offset=?",len(body),db=history)
        self.sql("update thread_turns set status='inProgress'",db=history)
        self.assertIn("仍在运行",self.rename())
        self.sql("update thread_turns set status='completed'",db=history)
        self.assertEqual(self.rename(),w.DONE)
        self.assertFalse(plain.exists())
        self.assertEqual(zstd.decompress(physical.read_bytes()),body)
        physical.write_bytes(physical.read_bytes()[:-1])
        self.assertIn("子线程文件",self.rename())

    def test_review_does_not_override_the_original_intake_policy(self):
        self.now+=86400
        self.sql("update threads set thread_source='voice_chat'")
        self.assertEqual(self.rename(),w.REVIEWED)
        def allowed():
            state,check=w.assess(self.home,self.section,self.id,self.now,w.read_history(self.log),intake=True)
            return w.allow_request(state,check,self.home,self.id,None)
        self.assertFalse(allowed())
        self.sql("update threads set thread_source='user'")
        self.assertTrue(allowed())
        self.job('error',output=False)
        self.assertFalse(allowed())
        self.sql("update threads set thread_source='agent_created_thread'")
        self.job()
        self.assertEqual(self.rename(),w.DONE)

    def test_no_output_is_success(self):
        self.job(output=False)
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.read(),w.DONE)

    def test_legacy_exclusion_is_status_only_even_when_a_marker_would_change(self):
        self.sql("update threads set history_mode='legacy',title=?,thread_source='user'",self.name)
        for mode in ("disabled","polluted"):
            self.sql("update threads set memory_mode=?",mode)
            with patch.object(fast,"process") as send:
                lines=w.run(self.home,self.section,self.home,execute=True,accelerate=True)
                send.assert_not_called()
            self.assertIn("可归档 · ",lines[0])
            self.assertIn("不参加记忆",lines[0])
            self.assertIn("保留原标题",self.rename())
            self.assertFalse(self.calls)
            self.assertFalse(self.log.exists())
        self.job("running",output=False)
        self.assertNotIn("可归档",self.rename())
        self.job()
        with patch.object(w,"wait_reason",return_value="写入中"):
            self.assertEqual(self.rename(),"写入中")
        self.sql("update threads set memory_mode='other'")
        self.assertIn("需核查",self.rename())
        self.assertFalse(self.calls)

    def test_legacy_exclusion_blocks_clearing_an_old_marker(self):
        self.job()
        self.assertEqual(self.rename(),w.DONE)
        self.sql("update threads set history_mode='legacy',title=name,memory_mode='polluted'")
        self.assertIn("不参加记忆",self.rename())
        self.assertEqual(len(self.calls),1)

    def test_legacy_source_disappearing_cannot_promote_a_natural_chat(self):
        self.now+=86400
        self.sql("update threads set thread_source='voice_chat'")
        self.assertEqual(self.rename(),w.REVIEWED)
        self.sql("update threads set history_mode='legacy',title=name,thread_source=null")
        state,check=w.assess(self.home,self.section,self.id,self.now,w.read_history(self.log),intake=True)
        self.assertEqual(state,w.REVIEWED)
        self.assertFalse(w.allow_request(state,check,self.home,self.id,None))

    def test_earlier_legacy_rename_conflict_never_submits(self):
        self.sql("update threads set memory_mode='polluted'")
        self.assertEqual(self.rename(),w.DONE)
        item=next(iter(w.read_history(self.log).values()))
        w.append(self.log,item,w.STALE)
        self.sql("update threads set history_mode='legacy',title=name,memory_mode='enabled',thread_source='user'")
        with patch.object(fast,"process") as send:
            lines=w.run(self.home,self.section,self.home,execute=True,accelerate=True)
            send.assert_not_called()
        self.assertIn("暂停此条提取",lines[0])
        self.assertEqual(len(self.calls),1)

    def test_disabled_and_polluted_are_not_memory_success(self):
        for mode in ("disabled","polluted"):
            self.sql("update threads set memory_mode=?",mode)
            self.assertIn(self.read(),(w.READY,w.DONE))
            self.assertEqual(self.rename(),w.DONE)
            lines=w.run(self.home,self.section,self.home,accelerate=True)
            self.assertIn("不参加记忆",lines[0])
            self.assertIsNone(w.read_history(self.log)[f"{self.id}/{self.entered}"]["proof"][0])
        self.sql("update threads set memory_mode='enabled'")
        self.assertEqual(self.rename(),w.CLEARED)
        self.assertEqual(self.title(),self.name)
        self.assertEqual(self.read(),w.NATURAL)

    def test_disabled_busy_and_unknown_never_assume_success(self):
        self.sql("update threads set memory_mode='disabled'")
        self.job("running",output=False)
        self.assertNotEqual(self.read(),w.READY)
        self.sql("delete from jobs",db="memories_v2_1")
        self.sql("insert into queued_items values(?)",self.id,db="queue_1")
        self.assertIn("排队",self.rename())
        self.sql("delete from queued_items",db="queue_1")
        self.sql("update threads set memory_mode='mystery'")
        self.assertEqual(self.read(),w.REVIEW)
        self.assertEqual(len(self.calls),0)

    def old(self):
        self.job()
        self.sql("update threads set name=?",self.name+w.OLD_SUFFIX)
        stat=self.file.stat()
        row=dict(key=f"{self.id}/{self.entered}",action="add",version=self.ms,
                 target=w.digest(self.title()),proof=["done",self.t,self.t,self.t],
                 file=[stat.st_ino,stat.st_size,stat.st_mtime_ns],finished=self.t+2)
        w.append(self.log,row,w.DONE)

    def test_upgrade_managed_marker(self):
        self.old()
        old=self.log.read_bytes()
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.title(),w.PREFIX+self.name)
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(len(self.calls),1)
        self.assertTrue(self.log.read_bytes().startswith(old))

    def old_tail(self, review=False, preview=False):
        marker=w.REVIEW_PREFIX if review else w.PREFIX
        self.sql("update threads set name=?,preview=?",self.name+marker,self.name if preview else "test")
        s=self.file.stat()
        item=dict(key=f"{self.id}/{self.entered}",action="mark-review" if review else "mark-ready",
                  version=self.ms,content_ms=self.ms,suffix=marker,base=w.digest(self.name),
                  target=w.digest(self.title()),from_preview=preview,early=False,
                  proof=[None]*4,finished=None,mode="enabled",file=[s.st_ino,s.st_size,s.st_mtime_ns])
        w.append(self.log,item,w.REVIEWED if review else w.DONE)

    def test_move_verified_long_preview_suffix_once_without_shortening(self):
        self.name="完整保留文字和空格  🌱 "*18+"标题结尾"
        self.sql("update threads set memory_mode='disabled'")
        self.old_tail(preview=True)
        prefix=self.log.read_bytes()
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.title(),w.PREFIX+self.name)
        self.assertEqual(self.calls,[w.PREFIX+self.name])
        receipt=w.read_history(self.log)[f"{self.id}/{self.entered}"]
        self.assertTrue(receipt["from_preview"])
        self.assertEqual(receipt["action"],"prefix-ready")
        self.assertEqual(receipt["base"],w.digest(self.name))
        self.assertTrue(self.log.read_bytes().startswith(prefix))
        current=self.log.read_bytes()
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(current,self.log.read_bytes())

    def test_review_moves_to_front_then_success_replaces_only_our_prefix(self):
        self.old_tail(review=True)
        self.job('error',output=False)
        self.sql("update jobs set retry_remaining=0",db="memories_v2_1")
        self.assertEqual(self.rename(),w.REVIEWED)
        self.assertEqual(self.title(),w.REVIEW_PREFIX+self.name)
        self.assertEqual(self.rename(),w.REVIEWED)
        self.job()
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.title(),w.PREFIX+self.name)
        self.assertEqual(len(self.calls),2)

    def test_ordinary_wait_clears_old_review_without_adding_a_prefix(self):
        self.old_tail(review=True)
        self.assertEqual(self.rename(),w.CLEARED)
        self.assertEqual(self.title(),self.name)
        self.assertEqual(self.read(),w.NATURAL)

    def test_never_claim_an_unverified_edge_or_nested_title(self):
        self.job()
        for mark in w.MARKS:
            for text in (mark+self.name,self.name+mark,mark+self.name+mark):
                self.sql("update threads set name=?",text)
                self.assertIn("保留已有标记",self.rename())
                self.assertEqual(self.title(),text)
        self.assertFalse(self.log.exists())
        self.assertFalse(self.calls)

    def test_move_receipt_conflict_prevents_destructive_trimming(self):
        self.old_tail()
        self.job()
        stored=next(iter(w.read_history(self.log).values()))
        for bad in (dict(base="wrong"),dict(suffix=w.REVIEW_PREFIX),dict(action="prefix-ready")):
            w.append(self.log,dict(stored,**bad),w.DONE)
            self.assertEqual(self.rename(),w.UNKNOWN)
            self.assertFalse(self.calls)
        self.assertEqual(self.title(),self.name+w.PREFIX)

    def test_move_cancelled_when_already_archived_or_removed(self):
        self.old_tail()
        self.job()
        self.sql("update threads set archived=1")
        self.assertEqual(self.rename(),w.CANCEL)
        self.sql("update threads set archived=0,thread_section_id=null")
        self.assertEqual(self.rename(),w.CANCEL)
        self.assertEqual(self.title(),self.name+w.PREFIX)
        self.assertFalse(self.calls)

    def test_prefix_does_not_change_a_marker_inside_a_title(self):
        self.name="讨论"+w.PREFIX+"的使用方式"
        self.old_tail()
        self.job()
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.title(),w.PREFIX+self.name)
        self.job("error",output=False)
        self.assertEqual(self.rename(),w.CLEARED)
        self.assertEqual(self.title(),self.name)

    def test_manual_old_suffix_or_reentry_is_never_claimed(self):
        self.old()
        self.sql("update threads set section_entered_at_ms=?",self.entered-5000)
        self.assertIn("保留已有标记",self.rename())
        self.assertFalse(self.calls)

    def test_manually_edited_title_protected(self):
        self.old()
        self.sql("update threads set name=?", "人工修改"+w.OLD_SUFFIX)
        self.assertEqual(self.rename(),w.MANUAL)
        self.assertFalse(self.calls)

    def test_review_loss_of_reply_does_not_repeat(self):
        self.now+=86400
        self.job('error',output=False)
        self.sql("update jobs set retry_remaining=0",db="memories_v2_1")
        self.lost=True
        self.assertEqual(self.rename(),w.UNKNOWN)
        self.assertEqual(self.rename(),w.REVIEWED)
        self.assertEqual(self.rename(),w.REVIEWED)
        self.assertEqual(len(self.calls),1)

    def test_recorder_and_location_guards_hold_for_ai(self):
        self.job()
        with patch.object(w,'writer_owners',return_value=None):
            self.assertIn(w.OPEN,self.rename())
        self.sql("update threads set is_pinned=1")
        self.assertNotEqual(self.read(),w.READY)
        self.sql("update threads set is_pinned=0,attached_thread_parent_id='parent'")
        self.assertNotEqual(self.read(),w.READY)
        self.sql("update threads set attached_thread_parent_id=null, thread_source='subagent'")
        self.assertNotEqual(self.read(),w.READY)
        self.assertFalse(self.calls)

    def test_future_result_and_wrong_output(self):
        self.job(ended=self.now+300)
        self.assertNotIn(self.read(),(w.READY,w.SUBMIT))
        self.job()
        self.sql("update stage1_outputs set source_updated_at=source_updated_at-1",db="memories_v2_1")
        self.assertNotIn(self.read(),(w.READY,w.SUBMIT))

    def test_newer_input_can_bypass_old_error_only_for_user(self):
        self.job("error",output=False,version=self.t-60)
        self.assertEqual(self.read(),w.NATURAL)
        self.sql("update threads set thread_source='user'")
        self.assertEqual(self.read(),w.SUBMIT)
        with patch.object(w,"writer_owners",return_value=None):
            self.assertNotEqual(self.read(),w.SUBMIT)
        self.job("error",output=False)
        self.assertNotIn(self.read(),(w.SUBMIT,w.READY))
        self.sql("update jobs set retry_remaining=0",db="memories_v2_1")
        self.assertEqual(self.read(),w.REVIEW)

    def test_cursor_rollover_after_title_write(self):
        self.job()
        self.sql("update threads set updated_at_ms=updated_at_ms+999")
        self.bump=1
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.read(),w.DONE)
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(len(self.calls),1)

    def test_same_second_new_bytes_need_new_proof(self):
        self.job()
        self.assertEqual(self.rename(),w.DONE)
        self.file.write_bytes(b"fixture + new")
        os.utime(self.file,(self.t,self.t))
        self.assertEqual(self.rename(),w.CLEARED)
        self.assertNotIn(self.read(),(w.READY,w.DONE))
        self.job(ended=self.t+5)
        self.assertEqual(self.rename(),w.DONE)

    def test_invalid_future_timestamp_does_not_poison_a_later_success(self):
        self.job(ended=self.now+86400)
        self.assertEqual(self.rename(),w.REVIEWED)
        self.t+=10
        self.file.write_bytes(b"new")
        os.utime(self.file,(self.t,self.t))
        self.sql("update threads set updated_at=?,updated_at_ms=?",self.t,self.t*1000)
        self.job()
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.title(),w.PREFIX+self.name)

    def test_protected_title_cannot_block_original_user_intake(self):
        self.sql("update threads set name=null,thread_source='user'")
        self.assertEqual(self.read(),w.SUBMIT)
        self.job()
        self.assertEqual(self.rename(),w.DONE)
        self.assertEqual(self.title(),w.PREFIX+"test")

    def test_gone_or_contradictory_success_revokes(self):
        for case in ("running","error","failed","gone","mismatch"):
            self.job()
            self.assertEqual(self.rename(),w.DONE)
            if case=="gone":
                self.sql("delete from jobs",db="memories_v2_1")
            elif case=="mismatch":
                self.sql("update stage1_outputs set source_updated_at=source_updated_at-1",db="memories_v2_1")
            else:
                self.job(case)
            self.assertEqual(self.read(),w.STALE)
            self.assertEqual(self.rename(),w.CLEARED)
            self.assertEqual(self.title(),self.name)

    def test_error_does_not_starve_second_chat(self):
        pair=[(0,("bad",100,1,"a")),(1,("next",100,2,"b"))]
        fast.event(self.home,pair[0][1],"error")
        self.assertEqual(fast.rotation(self.home,pair),pair[::-1])
        self.assertFalse(fast.cooldown(self.home))

    def test_status_shows_titles_only_locally(self):
        line=self.id+"  等待"
        self.assertIn(self.name,w.display_report(self.home,self.section,line))
        w.publish(self.home,[line])
        self.assertNotIn(self.name,(self.home/"归档状态.txt").read_text("utf-8-sig"))

    def test_open_turn_without_recorder_blocks_a_marker(self):
        self.job()
        self.sql("create table thread_turns(thread_id,status,rollout_ordinal)",db="thread_history_1")
        self.sql("insert into thread_turns values(?,'inProgress',1)", self.id,db="thread_history_1")
        self.assertIn(w.OPEN,self.rename())
        self.assertFalse(self.calls)
        self.sql("update thread_turns set status='completed'",db="thread_history_1")
        self.assertEqual(self.rename(),w.DONE)

    def test_withdrawal_after_startup_blocks_submission(self):
        self.sql("update threads set thread_source='user'")
        for flag in ("enabled", "fast-enabled"):
            (self.home / flag).touch()
        gate = Mock(record={"identity": {"directory": str(self.home)}})
        with patch.object(fast, "HOME", self.home), patch.object(w, "SECTION", self.section), \
                patch.object(fast, "Intake") as intake:
            host = intake.return_value.__enter__.return_value
            host.call.return_value = {"rateLimits": {"primary": {"usedPercent": 0}}}
            host.begin.side_effect = lambda: self.sql("update threads set thread_section_id=null")
            report = w.run(self.home, self.section, self.home, execute=True, accelerate=True, gate=gate)
            host.begin.assert_called_once()
            host.submit.assert_not_called()
        self.assertIn("取消本次触发", report[0])
        self.assertFalse((self.home / "intake.jsonl").exists())
        self.assertFalse(self.log.exists())
        self.assertEqual(self.title(), self.name)

    def test_trigger_must_recheck_queue_after_a_last_minute_pause(self):
        self.sql("update threads set thread_source='user'")
        (self.home/"enabled").touch()
        (self.home/"fast-enabled").touch()
        gate=Mock(record={"identity":{"directory":str(self.home)}})
        (self.home/"pause.json").write_text('{"paused":true}',encoding='utf8')
        with patch.object(fast,'HOME',self.home), patch.object(w,'SECTION',self.section), patch.object(fast,'Intake') as intake:
            fast.process(self.home,self.section,self.home,[(0,(self.id,self.ms,self.entered,str(self.file)))],[""],gate)
            intake.assert_not_called()

    def test_evidence_reuse_is_bound_to_release_desktop_and_target(self):
        import version_gate as gate
        import lifecycle as lc
        import validate_upgrade as trial
        old="4a69bee7f62ed4eb6276789257cb623813e04ab4eec65751652ca496fe5664a4"
        identity=dict(package="app",directory="test",appStamp=[1,2,3],cliStamp=[4,5,6])
        prior=dict(manifest=old,home=str(self.home),section=self.section,identity=identity)
        binding=dict(prior,manifest="0"*64,identity=dict(identity,cliStamp=[7,8,9]))
        p=dict(id=self.id,worker="w",entered=self.entered,version=self.ms,idle=43200,step="marked",
               integration="no-output",finished=self.t+3,output=False)
        active=dict(binding=prior,verified=self.now,tests=self.now-30,pilot=p)
        cur=dict(version="1.2.3",previous="1.1.0",releases={"1.1.0":old,"1.2.3":"0"*64})
        files={"bin/codex.exe":"1"*64,"bin/codex-app-server.exe":"2"*64}
        with patch.object(lc,"_state",return_value=cur),patch.object(lc,"_manifest",return_value=files) as manifests, \
                patch.object(gate,"stamp",return_value=identity["cliStamp"]), \
                patch.object(gate,"memory_settings",return_value=({"min_rollout_idle_hours":12},)), \
                patch.object(trial,"proof",return_value=(p["finished"], False)) as proof:
            check=lambda:gate.same_engine_proof(self.home,active,binding)
            self.assertIsNone(check())  # No title receipt
            rec = dict(key=f"{self.id}/{self.entered}",action="add",finished=p["finished"],
                       target=w.digest("待归档版本兼容性测试（已提取）"),
                       version=self.ms,proof=["done",self.t,self.t,None])
            for bad in ({"action":"remove-mark"},{"proof":["error",self.t,self.t,None]},
                        {"target":"bad"},{"version":self.ms+2000}):
                w.append(self.log,dict(rec,**bad),w.DONE)
                self.assertIsNone(check())
            w.append(self.log,rec,w.DONE)
            self.assertEqual(check()["worker"],"w")
            mid="ca92bd261c6bc5cfee8fc08067a5aeecc2ab98b9f0cc9c605854fc49703e337d"
            passed=check()
            via=dict(binding=dict(prior,manifest=mid),tests=self.now,verified=self.now+1,prior_engine_trial=passed)
            cur.update(previous="1.2.0",releases={**cur["releases"],"1.2.0":mid})
            self.assertEqual(gate.same_engine_proof(self.home,via,binding),passed)
            for change in (dict(id="other"),dict(finished=1),dict(manifest="other"),dict(integration="official-pass")):
                bad=dict(via,prior_engine_trial=dict(passed,**change))
                self.assertIsNone(gate.same_engine_proof(self.home,bad,binding))
            self.assertIsNone(gate.same_engine_proof(self.home,dict(via,pilot=p),binding))
            self.assertIsNone(gate.same_engine_proof(self.home,active,binding))
            cur["previous"]="1.1.0"
            self.assertIsNone(gate.same_engine_proof(self.home,dict(active,pilot=dict(p,output=True)),binding))
            for key in ("section","home","manifest"):
                self.assertIsNone(gate.same_engine_proof(self.home,active,dict(binding,**{key:"other"})))
            self.assertIsNone(gate.same_engine_proof(self.home,active,dict(binding,identity=dict(identity,appStamp=[]))))
            self.assertIsNone(gate.same_engine_proof(self.home,dict(active,verified=0),binding))
            proof.return_value=(p["finished"]-1,False)
            self.assertIsNone(check())
            proof.return_value=(p["finished"],False)
            manifests.side_effect=[files,dict(files,**{"bin/codex-app-server.exe":"3"*64})]
            self.assertIsNone(check())

        # Use the actual read-only proof query for a synthetic archived pilot.
        cur["releases"]["1.2.1"]="67fd4a187a63ba065f1842cf28cb97a950197523ed172f3ad75cb1f0cd5edbbd"
        cur["releases"]["1.2.2"]="1c701d5476b25b36bebd8e57b3a839717e6bc38d639c8388db09fa5bcce68ab3"
        self.sql("update threads set archived=1,thread_section_id=null")
        db="memories_v2_1"
        self.job(output=True,ended=p["finished"])
        self.sql("alter table jobs add column worker_id",db=db)
        self.sql("alter table jobs add column started_at",db=db)
        self.sql("update jobs set worker_id=?,started_at=?",p["worker"],self.t+1,db=db)
        direct=dict(p,output=True,integration="official-pass",version=self.ms+999)
        ready=dict(rec,action="mark-ready",target=w.digest("待归档版本兼容性测试（可归档）"),
                   proof=["done",self.t,self.t,self.t],content_ms=self.ms+999,version=self.ms+1000)
        w.append(self.log,ready,w.DONE)
        with patch.object(lc,"_state",return_value=cur),patch.object(lc,"_manifest",return_value=files) as manifests, \
                patch.object(gate,"stamp",return_value=identity["cliStamp"]), \
                patch.object(gate,"memory_settings",return_value=({"min_rollout_idle_hours":12},)), \
                patch.object(trial,"HOME",self.home):
            def evaluate(previous, **evidence):
                cur["previous"]=previous
                source=dict(prior,manifest=cur["releases"].get(previous))
                status=dict(binding=source,tests=self.now,verified=self.now+2,**evidence)
                return gate.same_engine_proof(self.home,status,binding)
            self.assertIsNone(evaluate(None,pilot=direct))
            mid_trial=evaluate("1.2.0",pilot=direct)
            self.assertEqual(mid_trial["version"],"1.2.0")
            earlier_trial=evaluate("1.2.1",pilot=direct)
            self.assertEqual(earlier_trial["version"],"1.2.1")
            self.assertEqual(evaluate("1.2.1",prior_engine_trial=mid_trial),mid_trial)
            self.assertIsNone(evaluate("1.2.1",prior_engine_trial=earlier_trial))
            latest_trial=evaluate("1.2.2",pilot=direct)
            self.assertEqual(latest_trial["version"],"1.2.2")
            inherit=lambda ev:evaluate("1.2.2",prior_engine_trial=ev)
            self.assertEqual(inherit(mid_trial),mid_trial)
            self.assertEqual(inherit(earlier_trial),earlier_trial)
            self.assertIsNone(inherit(latest_trial))
            w.append(self.log,dict(ready,target=w.digest("（可归档）待归档版本兼容性测试")),w.DONE)
            self.assertIsNone(inherit(earlier_trial))
            self.assertIsNone(evaluate("1.2.2",pilot=direct))
            w.append(self.log,ready,w.DONE)
            self.assertIsNone(inherit(dict(mid_trial,integration="no-output")))
            self.assertIsNone(inherit(dict(mid_trial,verified=self.now+3)))
            self.assertIsNone(evaluate("1.2.2",pilot=direct,prior_engine_trial=mid_trial))
            with patch.dict(cur["releases"],{"1.2.2":"9"*64}):
                self.assertIsNone(evaluate("1.2.2",pilot=direct))
                self.assertIsNone(inherit(earlier_trial))
            manifests.side_effect=[files,files,dict(files,**{"bin/codex.exe":"9"*64})]
            self.assertIsNone(inherit(mid_trial))
            manifests.side_effect=None
            self.sql("update jobs set status='error'",db=db)
            with self.assertRaises(ValueError):
                inherit(mid_trial)
            self.sql("update jobs set status='done'",db=db)
            self.assertIsNone(inherit(passed))  # A later marker alone is not a 1.1.0 pilot.
            self.sql("delete from stage1_outputs",db=db)
            w.append(self.log,rec,w.DONE)
            self.assertEqual(inherit(passed),passed)
            self.assertEqual(evaluate("1.2.1",prior_engine_trial=passed),passed)
            original=dict(rec,file=[1,42,73])
            migrated=dict(original,action="mark-ready",target=ready["target"],content_ms=self.ms)
            for changed in ({"file":[2,42,73]},{}):
                w.append(self.log,original,w.DONE)
                w.append(self.log,migrated,w.UNKNOWN)
                w.append(self.log,dict(migrated,version=self.ms+1,**changed),w.DONE)
                self.assertEqual(inherit(passed),None if changed else passed)
            w.append(self.log,dict(rec,key=f"{self.id}/{self.entered+1}"),w.DONE)
            self.assertIsNone(inherit(passed))
