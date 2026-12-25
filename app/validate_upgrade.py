"""Version qualification. Only the designated new test chat may run before activation."""
from contextlib import closing
import os
from pathlib import Path
import time
import tomllib
import uuid

import wait_archive as w
from version_gate import require
from fast_intake import Intake, quota_wait, snapshot
from local_server import HOME, Server


def regression(dest, desktop, base):
    import test_wait_archive
    require(__debug__,"不能跳过测试断言")
    for long_form in (False,True):
        native=test_wait_archive.test(base,long_form)
        shared=test_wait_archive.test(base,long_form,desktop)
        require(native==shared==test_wait_archive.contract(HOME),"两端与本机共享表结构不一致")
    held = test_wait_archive.test(base,True,desktop,held=True)
    live = test_wait_archive.contract(HOME,history=True)
    if held != live:
        require(test_wait_archive.revision_upgrade(held,live),"桌面持有聊天时的历史表结构不一致")
        held = test_wait_archive.test(base,True,desktop,held=True,history_reference=HOME)
    require(held==live==test_wait_archive.contract(HOME,history=True),
            "桌面持有聊天时的历史表复验不一致")
    class Probe(Server):
        def launch(self):
            return ([str(dest/"bin/codex-app-server.exe"),"--session-source","exec","--strict-config"],
                    dict(os.environ,CODEX_HOME=str(self.home)),self.home)
    isolated=base/("smoke-"+uuid.uuid4().hex)
    isolated.mkdir()
    # Never start a background marketplace clone in a disposable CODEX_HOME.
    (isolated/"config.toml").write_text("[features]\nplugins=false\n",encoding="utf8")
    with Probe(isolated) as server:
        result=server.call("threadSection/list",{})
        require("data" in result,"候选程序无法读取分组")
        worker=server.call("thread/start",dict(cwd=str(isolated),sandbox="read-only",
                           approvalPolicy="never",ephemeral=False))["thread"]
        require(worker.get("source")=="exec","隔离执行会话来源异常")
    with Server(isolated) as server:
        user=server.call("thread/start",dict(cwd=str(isolated),sandbox="read-only",
                         approvalPolicy="never",ephemeral=False,threadSource="user"))["thread"]
        require(user.get("source") in ("cli","vscode"),"隔离验证聊天来源异常")


def quota_check(item,server):
    item["stage"]="读取验证额度"
    waiting=quota_wait(server,HOME)
    if waiting:
        item["quota_wait"]=waiting
    return waiting


def create_pilot(root,item,gate,save):
    item["stage"]="连接本机验证服务"
    gate.check()
    with Server() as server:
        if waiting:=quota_check(item,server):
            return waiting
        gate.check()
        mem=tomllib.loads((HOME/"config.toml").read_text("utf-8-sig"))["memories"]
        idle=mem.get("min_rollout_idle_hours",6)
        require(type(idle) is int and idle>0,"普通聊天空闲期必须大于零才能验证提前提取")
        # Persist intent before the first mutating call, even if no ID comes back.
        item["stage"]="创建专用测试聊天"
        item["pilot"]={"step":"creating","idle":idle*3600}
        save()
        chat=server.call("thread/start",dict(cwd=str(root),sandbox="read-only",approvalPolicy="never",
                                            ephemeral=False,threadSource="user"))["thread"]
        tid=chat["id"]
        item["pilot"]["id"]=tid
        require(chat["source"] in ("cli","vscode"),"测试聊天来源异常")
        item["stage"]="启动专用测试回合"
        save()
        turn=server.call("turn/start",{"threadId":tid,"input":[
            {"type":"text","text":"本机版本兼容性测试。只回复 OK，不调用工具，不执行其他操作。"}]})["turn"]["id"]
        limit=time.monotonic()+180
        while True:
            msg=server.events.get(timeout=max(.01,limit-time.monotonic()))
            require(msg is not None,"启动测试中断")
            if msg.get("method")=="turn/completed" and msg["params"]["turn"]["id"]==turn:
                require(msg["params"]["turn"]["status"]=="completed","启动测试失败")
                break
        # Never terminate an official memory pass started by this ordinary test session.
        time.sleep(4)
        while snapshot(HOME,tid,tid)[0]:
            time.sleep(3)
        gate.check()
        # Only the newly created, unqueued qualification thread is moved.
        def unassigned():
            with closing(w.connect(HOME)) as db:
                row=db.execute("select thread_section_id,archived from threads where id=?",(tid,)).fetchone()
                require(row and row[0] is None and not row[1],"专用测试聊天已有分组或已归档，暂停")
        unassigned()
        item["stage"]="命名专用测试聊天"
        server.call("thread/name/set",{"threadId":tid,"name":"待归档版本兼容性测试"})
        unassigned()
        item["stage"]="移入专用测试聊天"
        server.call("thread/section/move",{"threadId":tid,"sectionId":w.SECTION})
    with closing(w.connect(HOME)) as db:
        row=db.execute("select updated_at_ms,section_entered_at_ms from threads where id=? and thread_section_id=?",
                       (tid,w.SECTION)).fetchone()
        require(row is not None,"测试聊天未入组")
        item["pilot"].update(step="queued",version=row[0],entered=row[1])
        save()
    return "专用测试聊天已创建，等待撤销期结束。"


def proof(p):
    with closing(w.connect(HOME,(("m","memories_v2_1"),))) as db:
        rows=db.execute("""select job_key,status,started_at,finished_at,last_success_watermark,input_watermark
            from m.jobs where kind='memory_stage1' and worker_id=?""",(p["worker"],)).fetchall()
        require(len(rows)==1 and rows[0][0]==p["id"],"未能证明仅提取测试聊天")
        _,status,started,finished,success,version=rows[0]
        require(status=="done" and success==version==p["version"]//1000 and
                started < version+p["idle"] and finished>=started,"未验证到定向提取成功")
        out=db.execute("select source_updated_at from m.stage1_outputs where thread_id=?",(p["id"],)).fetchone()
        require(out is None or out[0]==version,"单聊输出版本异常")
        return finished,bool(out)


def consolidation(finished,minimum):
    with closing(w.connect(HOME,(("m","memories_v2_1"),))) as db:
        row=db.execute("""select status,started_at,finished_at,last_success_watermark
           from m.jobs where kind='memory_consolidate_global' and job_key='global'""").fetchone()
    if row and (row[1] or 0)>=finished and row[0]=="error":
        raise ValueError("官方整合失败，需复核")
    return bool(row and (row[1] or 0)>=finished and (row[2] or 0)>=row[1] and
                row[0] in ("done","pending") and (row[3] or 0)>=minimum and
                (HOME/"memories_v2/memory_summary.md").is_file() and
                (HOME/"memories_v2/memory_summary.md").stat().st_size>0)


def pilot(root,item,gate,save):
    if "pilot" not in item:
        return create_pilot(root,item,gate,save)
    p=item["pilot"]
    require(p.get("step") in ("queued","submitted","marked"),
            "上次测试创建或启动结果不明，保留现场，禁止重发")
    tid=p["id"]
    log=root/"receipt.jsonl"
    if p["step"]=="queued":
        current=tomllib.loads((HOME/"config.toml").read_text("utf-8-sig"))["memories"]
        require(current.get("min_rollout_idle_hours",6)*3600==p["idle"],
                "普通聊天空闲期已变化，需复核验证条件")
        item["stage"]="核对测试聊天版本"
        status,request=w.decision(HOME,w.SECTION,tid,time.time(),w.read_history(log),intake=True)
        if "撤销" in status or "稳定" in status:
            return "等待测试聊天稳定。"
        require(status==w.SUBMIT and request[1:3]==(p["version"],p["entered"]),"测试聊天已改变或无法单独提取")
        item["stage"]="连接定向提取服务"
        with Intake(root,request,gate) as server:
            if waiting:=quota_check(item,server):
                return waiting
            require(time.time()<p["version"]//1000+p["idle"],"测试聊天已过提前提取验证期，不能作为新证据")
            gate.check()
            require(w.decision(HOME,w.SECTION,tid,time.time(),w.read_history(log),intake=True)
                    ==(w.SUBMIT,request),"启动前测试聊天变化，停止提交")
            item["stage"]="建立定向提取会话"
            p.update(step="starting")
            save()
            server.begin()
            require(w.decision(HOME,w.SECTION,tid,time.time(),w.read_history(log),intake=True)
                    ==(w.SUBMIT,request),"提交前测试聊天变化，停止提交")
            item["stage"]="提交定向提取"
            p.update(step="submitted",worker=server.worker,submitted_at=int(time.time()))
            save()
            server.submit()
            server.observe(lambda:"测试完成后复核")
    if p["step"]=="submitted":
        item["stage"]="只读核对定向提取回执"
        if "submitted_at" in p:
            busy,foreign,job=snapshot(HOME,tid,p["worker"])
            require(not foreign,"发现非测试聊天被领取，停止验证")
            if busy or not job or job["worker_id"]!=p["worker"] or job["status"]=="running":
                require(time.time()-p["submitted_at"]<3600,"提取回执不明，禁止再次提交")
                return "等待已提交的提取回执，不重复提交。"
        finished,output=proof(p)
        item["stage"]="核对测试标题和原组"
        expected = (tid, p["version"], p["entered"])
        key = f"{tid}/{p['entered']}"
        history = w.read_history(log)
        status, check = w.decision(HOME,w.SECTION,tid,time.time(),history)
        if status in (w.READY, w.RECOVER):
            require(check.key==key and (status==w.RECOVER or check.request[:3]==expected),
                    "测试版本变化，保留")
            result=w.try_mark(HOME,w.SECTION,tid,history,log,gate=gate,
                              expected=check.request if status==w.READY else None)
            if result==w.BUSY or w.OPEN in result:
                return "等待官方释放测试聊天。"
        history = w.read_history(log)
        require(history.get(key,{}).get("state")==w.DONE and
                w.decision(HOME,w.SECTION,tid,time.time(),history)[0]==w.DONE,
                "未确认原组内测试聊天标题标记")
        p.update(step="marked",finished=finished,output=output)
        save()
    require(p["step"]=="marked","测试启动未完成，避免重复创建")
    item["stage"]="核对官方整合"
    if p["output"] and not consolidation(p["finished"],p["version"]//1000):
        return "测试聊天已标记，等待官方自然整合。"
    p["integration"]="official-pass" if p["output"] else "no-output"
    save()
    return None
