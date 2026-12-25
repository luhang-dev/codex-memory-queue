"""No GitHub login, release signing key or user profile required."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

if os.name=="nt":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
    import updates as u


def release(ver,beta=False,draft=False):
    return dict(tag_name="v"+ver,draft=draft,prerelease=beta,
                assets=[dict(name=n,state="uploaded") for n in ("update.json",u.package_name(ver))])


@unittest.skipUnless(os.name=="nt","Windows")
class Updates(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.data=self.root/"data"
        self.data.mkdir()
        self.state=dict(version="1.1.0",previous="1.0.1",releases={"1.0.1":"1"*64,"1.1.0":"2"*64},owner="0"*32)
        u.lc._write(self.root/"current.json",self.state)

    def test_real_signature(self):
        sig="eWI2jAGyqZF5Fmk6F3izAtNgRv2cfKhp1tYG3qXW/3gep3wFhcsKK8rtKiEGXlPKiSCKNnWlB87I+sMKSJqt8w=="
        u.verify_signature(b"Codex Memory Queue verifier self-test only",sig)
        with self.assertRaises(ValueError):
            u.verify_signature(b"altered",sig)

    def test_channels(self):
        releases=[release("1.1.1"),release("2.0.0-beta.2",True),release("1.1.10"),
                  release("3.0.0",draft=True),release("3.1.0",True),release("2.0.0-beta.10",True)]
        self.assertEqual(u.choose(releases,"stable","1.1.0"),"1.1.10")
        self.assertEqual(u.choose(releases,"beta","1.1.0"),"2.0.0-beta.10")
        self.assertIsNone(u.choose(releases,"stable","1.1.10"))
        self.assertIsNone(u.choose(releases,"stable","1.1.0",skip="1.1.10"))
        self.assertIsNone(u.choose([dict(release("1.1.1"),assets=[])],"stable","1.1.0"))

    def test_paused_and_suspended_block_manual_update(self):
        with patch.object(u,"read_json") as get:
            u.lc._write(self.data/"pause.json",{"paused":True})
            self.assertFalse(u.handle(self.root,self.state,force=True))
            u.lc._write(self.data/"pause.json",{"paused":False})
            (self.data/"suspended").touch()
            self.assertFalse(u.handle(self.root,self.state,force=True))
            get.assert_not_called()

    def test_redirect_hosts(self):
        u.allowed_url("https://release-assets.githubusercontent.com/download")
        for url in ("https://github.com.example.org/a","http://github.com/a",
                    "https://github.com@other.example.org/","file:///tmp/example"):
            with self.assertRaises(ValueError):
                u.allowed_url(url)

    def test_no_request_when_busy_or_disabled(self):
        with patch.object(u,"read_json") as get:
            for item in [{"pilot":{"step":"submitted"}},{"pilot":{"step":"creating"}}]:
                u.lc._write(self.data/"pending-update.json",item)
                self.assertFalse(u.handle(self.root,self.state))
            u.lc._write(self.data/"pending-update.json",{})
            for state in [dict(channel="off"),dict(channel="beta",next=9999999999)]:
                u.lc._write(self.data/"updates.json",state)
                self.assertFalse(u.handle(self.root,self.state))
            get.assert_not_called()

    def test_network_failure_does_not_switch(self):
        with patch.object(u,"read_json",side_effect=TimeoutError),patch.object(u.lc,"_manage") as change:
            self.assertFalse(u.handle(self.root,self.state))
            change.assert_not_called()
            self.assertIn("保留",u.summary(self.data))

    def test_failed_preflight_waits_for_a_newer_release_or_explicit_retry(self):
        with patch.object(u,"read_json",return_value=[release("1.1.1")]), \
                patch.object(u,"obtain",side_effect=u.IncompatibleRelease) as preflight, \
                patch.object(u.lc,"_manage") as change:
            self.assertFalse(u.handle(self.root,self.state))
            with patch.object(u.time,"time",return_value=9999999999):
                self.assertFalse(u.handle(self.root,self.state))
            self.assertEqual(preflight.call_count,1)
            self.assertFalse(u.handle(self.root,self.state,force=True))
            self.assertEqual(preflight.call_count,2)
            change.assert_not_called()

    def test_archive_not_started_if_invalid(self):
        meta=dict(version="1.2.0",channel="stable",size=20,sha256="a"*64,signature="bad")
        with patch.object(u,"read_json",return_value=meta),patch.object(u,"fetch") as download,patch.object(u,"unpack") as unpack:
            with self.assertRaises(ValueError):
                u.obtain(self.root,"1.2.0")
            download.assert_not_called()
            with patch.object(u,"verify_signature"):
                with self.assertRaises(ValueError):
                    u.obtain(self.root,"1.2.0")
            unpack.assert_not_called()

    def test_reject_foreign_urls(self):
        for url in ["http://github.com","https://github.com.example.com","https://github.com@invalid.test"]:
            with self.assertRaises(ValueError):
                u.allowed_url(url)

    def test_bad_zip(self):
        for path in ("../unexpected","/absolute","NUL","a\\b","a:stream","file."):
            z=self.root/"test.zip"
            with zipfile.ZipFile(z,"w") as out:
                out.writestr("CodexMemoryQueue/"+path,b"test")
            if "\\" in path:
                # Windows ZipFile normalizes the slash during creation. Feed a raw name.
                z.write_bytes(z.read_bytes().replace(b"Queue/a/b",b"Queue/a\\b"))
            with self.assertRaises(ValueError):
                u.unpack(z,self.root/"sandbox","1.2.0")
            self.assertFalse((self.root/"unexpected").exists())

    def test_switch_and_no_repeat(self):
        new=dict(self.state,version="1.2.0")
        with patch.object(u,"read_json",return_value=[release("1.2.0")]) as check, \
                patch.object(u,"obtain",return_value=self.root/"stage"),patch.object(u.lc,"_manage") as change:
            self.assertTrue(u.handle(self.root,self.state))
            change.assert_called_once_with("upgrade",self.root/"stage",self.root,None)
            self.assertFalse(u.handle(self.root,new,force=True))
            check.assert_called_once()
            u.finish(self.root,new,True)
            self.assertNotIn("trial",u.preferences(self.data))

    def test_rollback_requires_verified_previous_and_no_submission(self):
        u.lc._write(self.data/"updates.json",dict(trial="1.1.0",previous="1.0.1",channel="stable"))
        u.lc._write(self.data/"pending-update.json",{"blocked":"schema"})
        with patch.object(u.lc,"_manage") as switch:
            u.finish(self.root,self.state,False)
            switch.assert_not_called()
            u.lc._write(self.data/"active.json",dict(binding=dict(manifest="1"*64),verified=1))
            u.lc._write(self.data/"pending-update.json",{"blocked":"timeout","pilot":{"step":"submitted"}})
            u.finish(self.root,self.state,False)
            switch.assert_not_called()
            u.lc._write(self.data/"pending-update.json",{"blocked":"schema"})
            u.finish(self.root,self.state,False)
            switch.assert_called_once_with("rollback",self.root,self.root,None)
            self.assertEqual(u.preferences(self.data)["skip"],"1.1.0")
