"""No real profile, paid requests or task changes in the test suite."""
from pathlib import Path
import json
import os
import sys
import time
import unittest
from unittest.mock import Mock,patch

if os.name=="nt":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
    import main,version_gate as v,fast_intake as fast,validate_upgrade as trial
    from local_server import RpcFailure


@unittest.skipUnless(os.name=="nt","Windows backend")
class QueueTests(unittest.TestCase):
    def test_excessive_lock_path_stops_before_probe(self):
        import test_wait_archive as probes
        base=Path.cwd()/("long-"*42)
        with patch.object(probes,"Server") as server:
            with self.assertRaisesRegex(ValueError,"目录过深"):
                probes.test(base)
            server.assert_not_called()

    def test_login_required_is_not_rate_limit(self):
        exc=RpcFailure("account/rateLimits/read","codex account authentication required to read rate limits",-32600)
        self.assertIn("登录",exc.diagnostic())

    def test_pause_prevents_processing(self):
        with patch.object(v,"load",return_value={"paused":True}),patch.object(v,"maintain") as maintain:
            self.assertEqual(main.process(Path("."),Path(".")),0)
            maintain.assert_not_called()

    def test_no_custom_provider(self):
        with self.assertRaises(ValueError):
            main.check_profile({"model_provider":"custom"})

    def test_request_uses_bound_section(self):
        gate=Mock(folder=Path("bundle"),record={"section":"different-id"})
        request=("thread",42100,42400,"中文/路径")
        call=fast.Intake(Path("data"),request,gate)
        cmd,env,folder=call.launch()
        self.assertEqual(json.loads(env["CODEX_WAIT_ARCHIVE_ONE"]),[*request,"different-id"])
        self.assertIn("exec",cmd)
        gate.record["section"]=""
        with self.assertRaises(ValueError):
            call.launch()

    def test_groups_are_paged(self):
        client=Mock()
        client.call.side_effect=[dict(data=[dict(name=main.NAME,id="a")],nextCursor="page"),
                                 dict(data=[dict(name=main.NAME,id="b")])]
        self.assertEqual(main.sections(client),["a","b"])

    def test_setup_preserves_custom_idle_and_model(self):
        cfg={"memories":{"extract_model":"existing","min_rollout_idle_hours":8,"version":"v2"}}
        self.assertEqual([item["keyPath"] for item in main.edits(cfg)],
                         ["features.memories","memories.generate_memories","memories.use_memories"])

    def test_native_rate_fence_and_rollback(self):
        host=Mock()
        rate={"primary":{"usedPercent":75},"secondary":{"usedPercent":76}}
        host.call.return_value={"rateLimits":rate}
        with patch.object(Path,"read_text",return_value="[memories]"):
            self.assertTrue(fast.quota_wait(host))
            rate["secondary"]["usedPercent"]=75
            self.assertIsNone(fast.quota_wait(host))
            rate["rateLimitReachedType"]="server_limit"
            self.assertTrue(fast.quota_wait(host))
            host.call.return_value={"rateLimits":None}
            self.assertTrue(fast.quota_wait(host))

    def test_lost_confirmation_never_replayed(self):
        item={"pilot":{"step":"submitted","worker":"w","id":"t","submitted_at":time.time()}}
        with patch.object(trial,"snapshot",return_value=(False,False,None)),patch.object(trial,"Intake") as intake:
            self.assertIn("不重复",trial.pilot(Path("."),item,None,Mock()))
            item["pilot"]["submitted_at"]-=3700
            with self.assertRaises(ValueError):
                trial.pilot(Path("."),item,None,Mock())
            intake.assert_not_called()

    def test_retry_detail_does_not_copy_server_payload(self):
        item={}
        v.failed(item,RpcFailure("account/rateLimits/read","connection reset CONTENT",503))
        self.assertGreater(item["retry_after"],time.time())
        self.assertNotIn("CONTENT",str(item))
        for step in ("creating","starting"):
            item={"pilot":{"step":step}}
            v.failed(item,RpcFailure("thread/start","timeout"))
            self.assertIn("blocked",item)
            self.assertNotIn("retry_after",item)

    def test_nonmatching_receipt_is_not_proof(self):
        with patch.object(trial.w,"connect") as connect:
            connect.return_value.execute.return_value.fetchall.return_value=[
                ("other","done",1,3,1,1)]
            with self.assertRaises(ValueError):
                trial.proof(dict(worker="w",id="t",version=1000,idle=21600))


if __name__=="__main__":
    unittest.main()
