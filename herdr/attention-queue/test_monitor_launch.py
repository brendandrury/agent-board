"""Isolated launcher checks. The only real child is a sterile synthetic zsh."""
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import monitor_launch as m


class TestLauncher(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name).resolve()
        self.file = self.home / "private.json"
        self.program = self.home / "test's program"
        self.program.touch(mode=0o700)
        self.registry = self.home / "presets.zsh"
        self.registry.write_text('function cheap() { printf "%s" "$1"; }\nalias short=cheap\n')
        self.direct = dict(id="direct", label="Local program", argv=[str(self.program), "arg;literal"],
                           normal_until="2099-01-01")
        self.cfg = dict(version=1, cwd=str(self.home), guidance=str(self.home / "policy.md"),
                        zsh_registry=str(self.registry),
                        registry_sha256=hashlib.sha256(self.registry.read_bytes()).hexdigest(),
                        tiers=[self.direct])
        a = patch.object(m, "config_path", return_value=self.file)
        a.start()
        self.addCleanup(a.stop)
        a = patch.object(m.routing, "_hc", return_value=str(self.program))
        self.find_hc = a.start()
        self.addCleanup(a.stop)
        self.save()

    def save(self):
        self.file.write_text(json.dumps(self.cfg))
        self.file.chmod(0o600)
        self.revision = m.list_tiers()[0]["configRevision"]

    def start(self, tier="direct", reservation=7, generation=4, successor="candidate-123"):
        return m.launch(tier, reservation, generation, successor, self.revision)

    def worker(self,tier,reservation,stream,candidate):
        return m.launch_worker(tier,reservation,stream,candidate,self.revision)

    def test_clean_home_and_private_metadata_only(self):
        with patch.object(subprocess, "run", side_effect=AssertionError("ran program on lookup")):
            self.assertEqual(m.list_tiers(), [dict(id="direct", label="Local program",
                                                    available=True, reason="", configRevision=self.revision)])
            self.assertRegex(self.revision,r"^[0-9a-f]{64}$")
            self.find_hc.assert_called_with(stable=True)
            self.file.unlink()
            self.assertEqual(m.list_tiers(), [])
            self.assertEqual(self.start()["status"], "failed")

    def test_no_unsafe_file_or_ambiguous_config(self):
        with patch.object(subprocess, "run", side_effect=AssertionError("spawn")):
            self.file.chmod(0o644)
            self.assertFalse(m.list_tiers()[0]["available"])
            self.assertEqual(self.start()["status"], "failed")
            self.cfg["tiers"].append(dict(self.direct))
            self.save()
            self.assertFalse(m.list_tiers()[0]["available"])
            self.assertEqual(self.start()["status"], "failed")
            self.file.write_text("{invalid")
            self.assertEqual(self.start()["status"], "failed")
            actual = self.file.rename(self.home / "other")
            self.file.symlink_to(actual)
            self.assertEqual(self.start()["status"], "failed")

    def test_selection_fences_both_roles_before_help_or_hc(self):
        cli, row = self.codex_row()
        self.cfg["tiers"] = [row]
        self.save()
        selected = self.revision
        second_dir=self.home/"another"
        second_dir.mkdir()
        second=second_dir/"codex"
        shutil.copy2(cli,second)
        def verify_stale(token):
            with patch.object(subprocess,"run",side_effect=AssertionError("stale selection executed")):
                self.assertEqual(m.launch("direct",7,4,"monitor-demo",token)["status"],"failed")
                self.assertEqual(m.launch_worker("direct",7,"stream","worker-0101010101010101",token)["status"],"failed")
        with self.assertRaises(TypeError):
            m.launch("direct",7,4,"monitor-demo")
        with self.assertRaises(TypeError):
            m.launch_worker("direct",7,"stream","worker-0101010101010101")
        for token in (None,"","g"*64,selected.upper(),"0"*64):
            verify_stale(token)
        for changed in [dict(argv=[str(cli),"--model","different"]),
                        dict(argv=[str(second),"--model","demo"],codex_program=str(second))]:
            self.cfg["tiers"]=[dict(row,**changed)]
            self.save()
            self.assertTrue(m.list_tiers()[0]["available"])  # different but valid route!
            self.assertNotEqual(self.revision,selected)
            verify_stale(selected)
        self.cfg["tiers"]=[row]
        self.save()
        self.assertEqual(self.revision,selected)
        self.find_hc.return_value=str(second)
        self.assertNotEqual(m.list_tiers()[0]["configRevision"],selected)
        verify_stale(selected)

    def test_launch_resolves_hc_once_and_quotes_exact_bootstrap_path(self):
        selected=self.revision
        self.find_hc.reset_mock()
        fixed=self.program
        name=None
        mark=None
        def hc(args, **kw):
            nonlocal name,mark
            self.assertEqual(args[0],str(fixed))
            if args[1]=="run":
                self.find_hc.side_effect=AssertionError("resolved hc a second time")
                name=args[args.index("--name")+1]
                mark=args[args.index("--label")+1].split("=")[1]
                command=args[-1].split("to see only its local address, run ",1)[1].split(" |",1)[0]
                self.assertEqual(shlex.split(command),[str(fixed),"get","--json",name])
                obj=dict(name=name,address="t2",state="live",agent="shell",turn=0,cwd=str(self.home))
            else:
                self.assertEqual(args[1:],["get","--json","t2"])
                obj=dict(name=name,address="t2",state="live",created_ms=42,labels={"aq-attempt":mark})
            return subprocess.CompletedProcess(args,0,json.dumps(obj))
        with patch.object(subprocess,"run",side_effect=hc):
            receipt=m.launch("direct",7,4,"monitor-demo",selected)
        self.assertEqual(receipt["created_ms"],42)
        self.find_hc.assert_called_once_with(stable=True)

    def test_path_only_reason_is_actionable(self):
        message="Pin an absolute hc path in ~/.config/herdr-attention-queue/hc-path."
        self.find_hc.side_effect=m.routing._Unavailable(message)
        row=m.list_tiers()[0]
        self.assertEqual((row["available"],row["reason"]),(False,message))
        self.assertRegex(row["configRevision"],r"^[0-9a-f]{64}$")

    def test_review_missing_expired_or_blocked_and_program_missing(self):
        for change in [{"normal_until":None}, {"normal_until":"2001-01-01"},
                       {"blocked":"retention"}, {"blocked":"identity"}, {"requires":[str(self.home/"absent")]},
                       {"argv":["/not/installed"]}, {"argv":["relative-name"]}]:
            with self.subTest(change=change), patch.object(subprocess, "run", side_effect=AssertionError("spawn")):
                self.cfg["tiers"] = [dict(self.direct, **change)]
                self.save()
                self.assertFalse(m.list_tiers()[0]["available"])
                self.assertEqual(self.start()["status"], "failed")

    def test_argv_prompt_generation_and_receipt(self):
        (self.home / "policy.md").write_text("private operational words")

        def hc(args, **kw):
            self.assertNotIn("shell", kw)
            name = args[args.index("--name")+1]
            self.assertIn("--bg", args)
            self.assertIn("--no-notify", args)
            self.assertIn("--outlive-parent", args)
            self.assertEqual(args[args.index("--")+1:-1], self.direct["argv"])
            prompt = args[-1]
            for fragment in [name, "reservation 7", "preview candidate-123 --generation 4",
                             "accept candidate-123 --generation 4", "--terminal YOUR_OWN_TID", "policy.md"]:
                self.assertIn(fragment, prompt)
            self.assertNotIn("private operational words", prompt)
            self.assertIn(f"{shlex.quote(args[0])} get --json {name} |", prompt)
            return subprocess.CompletedProcess(args, 0, json.dumps(dict(
                name=name, state="live", address="t15", created_ms=1234, argv=["not for UI"])))
        with patch.object(subprocess, "run", side_effect=hc) as proc:
            result = self.start()
            self.assertEqual(proc.call_count, 1)
            self.assertEqual((result["status"], result["created_ms"], result["terminal"]),
                             ("launched", 1234, "t15"))
            self.assertNotIn("not for UI", str(result))
            self.assertNotIn("arg;literal", str(result))

    def test_caller_cannot_inject_or_substitute(self):
        with patch.object(subprocess, "run", side_effect=AssertionError("spawn")):
            for kwargs in [dict(tier="direct;something"),dict(successor='foo" && exit'),
                           dict(reservation="7"), dict(generation=True),dict(generation=-1),
                           dict(tier="installed-but-not-selected")]:
                with self.subTest(kwargs=kwargs):
                    self.assertEqual(self.start(**kwargs)["status"], "failed")

    def test_worker_name_matches_existing_receipts_and_separates_reservations(self):
        candidate = "worker-fa090123456789bc"
        expected = "aqw-" + hashlib.sha256(f"19:{candidate}".encode()).hexdigest()[:24]
        self.assertEqual(m.worker_name(19, candidate), expected)
        self.assertNotEqual(m.worker_name(20, candidate), expected)
        with self.assertRaises(ValueError):
            m.worker_name(19, "private-stream-label")

    def test_worker_claim_bootstrap_is_opaque_not_a_monitor_handoff(self):
        candidate = "worker-fa090123456789bc"
        stream = "private-client-synthetic"
        def hc(args, **kw):
            self.assertNotIn("shell", kw)
            name = args[args.index("--name")+1]
            self.assertRegex(name, r"^aqw-[a-f0-9]{24}$")
            self.assertEqual(name, m.worker_name(19, candidate))
            self.assertIn("--bg", args)
            self.assertIn("--outlive-parent", args)
            self.assertIn("--no-notify", args)
            self.assertIn(f"{shlex.quote(args[0])} get --json {name} |", args[-1])
            self.assertEqual(args[args.index("--")+1:-1], self.direct["argv"])
            self.assertNotIn(stream, str(args))
            for private in ["monitor preview", "monitor accept", "policy.md"]:
                self.assertNotIn(private, args[-1])
            claim = f"aq worker claim {candidate} --reservation 19 --eligible --terminal YOUR_OWN_TID"
            brief = f"aq worker brief STREAM --as {candidate}"
            self.assertLess(args[-1].index(claim), args[-1].index(brief))
            return subprocess.CompletedProcess(args, 0, json.dumps(dict(name=name, state="live",
                                               address="t12", created_ms=1234, output="private bytes")))
        with patch.object(subprocess, "run", side_effect=hc) as proc:
            receipt = self.worker("direct", 19, stream, candidate)
            self.assertEqual(proc.call_count, 1)
            self.assertEqual((receipt["status"], receipt["terminal"], receipt["created_ms"]),
                             ("launched", "t12", 1234))
            self.assertNotIn(stream, str(receipt))
            self.assertNotIn("private bytes", str(receipt))

    def test_worker_fails_closed_before_attempt_and_holds_uncertain_launches(self):
        candidate = "worker-fa090123456789bc"
        with patch.object(subprocess, "run", side_effect=AssertionError("spawn")):
            for args in [("direct",1,"synthetic","user-selected-title"),
                         ("direct",True,"stream",candidate), ("direct",0,"stream",candidate),
                         ("direct",1,"bad stream",candidate), ("unknown",1,"synthetic",candidate)]:
                self.assertEqual(self.worker(*args)["status"], "failed")
            self.cfg["tiers"][0]["blocked"] = "retention"
            self.save()
            self.assertEqual(self.worker("direct", 1, "s", candidate)["status"], "failed")
        del self.cfg["tiers"][0]["blocked"]
        self.save()
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired([],8)) as proc:
            receipt = self.worker("direct",1,"stream",candidate)
            self.assertEqual(proc.call_count, 1)
            self.assertEqual(receipt["status"], "unknown")
            self.assertTrue(receipt["name"].startswith("aqw-"))
            self.assertIsNone(receipt["terminal"])

    def test_bad_or_unknown_receipts_do_not_retry(self):
        def check(change, rc=0):
            def hc(args, **kw):
                facts = dict(name=args[args.index("--name")+1], state="live", address="t1", created_ms=3)
                return subprocess.CompletedProcess(args, rc, json.dumps(dict(facts, **change)))
            with patch.object(subprocess, "run", side_effect=hc) as proc:
                result = self.start()
                self.assertEqual(proc.call_count, 1)
                self.assertEqual(result["status"], "unknown")
                self.assertIsNone(result["terminal"])
                self.assertIsNone(result["created_ms"])
        for change in [dict(name="other"), dict(state="finished"), dict(created_ms=True),
                       dict(address="other/t7"), dict(reason="spawn_pending"),
                       dict(labels={"aq-attempt":"wrong"}), dict(started=False)]:
            with self.subTest(change=change):
                check(change)
        check({}, rc=1)
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired([], 8)) as proc:
            self.assertEqual(self.start()["status"], "unknown")
            self.assertEqual(proc.call_count, 1)

    def test_actual_condensed_ack_requires_one_correlated_exact_address_lookup(self):
        for start in [self.start, lambda: self.worker("direct", 4, "s", "worker-0101010101010101")]:
            for ack_changes, get_changes, lookup_rc, expected, count in [
                    ({}, {}, 0, "launched", 2),
                    ({}, {"labels":{}}, 0, "unknown", 2),
                    ({}, {"labels":{"aq-attempt":"old-attempt"}}, 0, "unknown", 2),
                    ({}, {"name":"replacement"}, 0, "unknown", 2),
                    ({}, {"address":"t9"}, 0, "unknown", 2),
                    ({}, {"state":"finished"}, 0, "unknown", 2),
                    ({}, {"created_ms":False}, 0, "unknown", 2),
                    ({}, {}, 1, "unknown", 2),
                    ({"state":"finished"}, {}, 0, "unknown", 1),
                    ({"created_ms":None}, {}, 0, "unknown", 1),
                    ({"turn":False}, {}, 0, "unknown", 1),
                    ({"started":False}, {}, 0, "unknown", 1),
                    ({"name":"unrelated"}, {}, 0, "unknown", 1),
                    ({"address":"remote/t7"}, {}, 0, "unknown", 1),
                    ({"cwd":"wrong"}, {}, 0, "unknown", 1)]:
                named = {}
                def hc(args, **kw):
                    if args[1] == "run":
                        self.assertFalse(named)  # NEVER a second run
                        named["name"] = args[args.index("--name")+1]
                        key,marker = args[args.index("--label")+1].split("=")
                        self.assertEqual(key, "aq-attempt")
                        self.assertRegex(marker, r"^[0-9a-f]{32}$")
                        named["labels"] = {key:marker}
                        # Exact six-field CLI run summary from the isolated local probe.
                        ack = dict(name=named["name"],address="t21",state="live",turn=0,
                                   agent="shell",cwd=str(self.home))
                        return subprocess.CompletedProcess(args, 0, json.dumps(dict(ack,**ack_changes)))
                    self.assertEqual(args,[str(self.program),"get","--json","t21"])
                    facts = dict(named,address="t21",created_ms=111,state="live",argv=["private"])
                    return subprocess.CompletedProcess(args,lookup_rc,json.dumps(dict(facts,**get_changes)))
                with self.subTest(ack=ack_changes,get=get_changes,rc=lookup_rc), patch.object(subprocess, "run", side_effect=hc) as p:
                    receipt = start()
                    self.assertEqual(p.call_count,count)
                    self.assertEqual(receipt["status"],expected)
                    if expected == "launched":
                        self.assertEqual((receipt["terminal"],receipt["created_ms"]), ("t21",111))
                    else:
                        self.assertIsNone(receipt["terminal"])
                        self.assertIsNone(receipt["created_ms"])
                    self.assertNotIn("private", str(receipt))

    def codex_row(self):
        # Only a synthetic executable. No actual profile or model runs.
        p = self.home / "codex"
        real = self.home / "codex.js"  # package-managed codex symlink; only a fixture
        real.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        real.chmod(0o700)
        p.symlink_to(real)
        return p, dict(self.direct, argv=[str(p), "--model", "demo"],
                       codex_no_daemon=True, codex_program=str(p))

    def test_codex_option_never_runs_discovery_and_verifies_help_before_hc(self):
        codex, row = self.codex_row()
        self.cfg["tiers"] = [row]
        self.save()
        with patch.object(subprocess, "run", side_effect=AssertionError("discovery ran something")):
            self.assertTrue(m.list_tiers()[0]["available"])

        def run(args, **kw):
            if args == [str(codex), "--help"]:
                self.assertEqual(kw["env"]["HOME"], kw["env"]["CODEX_HOME"])
                self.assertNotIn("CODEX_THREAD_ID", kw["env"])
                return subprocess.CompletedProcess(args, 0, b"Options:\n  --no-daemon  Local mode\n")
            self.assertEqual(args[args.index("--")+1:-1], [*row["argv"], "--no-daemon"])
            name = args[args.index("--name")+1]
            return subprocess.CompletedProcess(args, 0, json.dumps(dict(name=name, state="live",
                                                address="t2", created_ms=3)))

        with patch.object(subprocess, "run", side_effect=run) as proc:
            self.assertEqual(self.start()["status"], "launched")
            self.assertEqual(proc.call_args_list[0].args[0], [str(codex), "--help"])
            self.assertEqual(proc.call_count, 2)
        for help_result in [b"  --no-daemon-logs\n", b"argument to --no-daemon\n", b""]:
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([],0,help_result)) as proc:
                receipt = self.start()
                self.assertEqual(receipt["status"], "failed")
                self.assertIn("no-daemon", receipt["reason"])
                self.assertEqual(proc.call_count, 1)  # help only; Herdr never invoked
                self.assertEqual(proc.call_args.args[0], [str(codex), "--help"])

    def test_no_daemon_only_exact_unambiguous_opt_in(self):
        codex, row = self.codex_row()
        wrong = self.home / "wrong"
        wrong.mkdir()
        (wrong / "codex").touch(mode=0o700)
        for changes in [dict(codex_no_daemon=1), dict(codex_no_daemon=False),
                        dict(codex_program=str(self.program)),dict(codex_program=str(wrong/"codex")),
                        dict(argv=[str(codex),"--model"]),dict(argv=[str(codex),"exec"]),
                        dict(argv=[str(codex),"--"]), dict(argv=[str(codex),"--no-daemon"]),
                        dict(zsh_preset="cheap"), dict(argv=[str(self.program)])]:
            with self.subTest(changes=changes), patch.object(subprocess, "run", side_effect=AssertionError("spawn")):
                self.cfg["tiers"] = [dict(row, **changes)]
                self.save()
                self.assertFalse(m.list_tiers()[0]["available"])
                self.assertEqual(self.start()["status"], "failed")

    @unittest.skipUnless(shutil.which("zsh"), "test preset uses zsh")
    def test_no_daemon_preset_forwards_exact_argv_and_refuses_different_path(self):
        codex, row = self.codex_row()
        row.pop("argv")
        row["zsh_preset"] = "synthetic"
        self.registry.write_text('function synthetic() { command codex --model demo "$@"; }\n')
        self.cfg["registry_sha256"] = hashlib.sha256(self.registry.read_bytes()).hexdigest()
        argv = m._program(self.cfg, row)
        prompt = 'do not expand "$HOME" ; $(exit)'
        env = {"HOME":str(self.home), "PATH":str(self.home)+":/usr/bin:/bin"}
        cmd = [argv[0], "-dfc", *argv[2:], prompt]  # sterile shell, no user profile
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env)
        self.assertEqual((r.returncode,r.stdout.splitlines()), (0, ["--model","demo","--no-daemon",prompt]), r.stderr)
        shadow = self.home / "other-cli"
        shadow.mkdir()
        shutil.copy2(codex, shadow / "codex")
        env["PATH"] = str(shadow)+":"+env["PATH"]
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env)
        self.assertEqual((r.returncode,r.stdout), (126, ""))

    @unittest.skipUnless(shutil.which("zsh"), "test registry uses zsh")
    def test_pinned_registry_and_safe_alias(self):
        # Only from our synthetic temp file; NEVER source machine profiles or run
        # a real agent. -df avoids zshrc/login init in this subprocess test.
        for n in ["cheap","short"]:
            row = dict(id="small", label="Small", zsh_preset=n, normal_until="2099-01-01")
            self.cfg["tiers"] = [row]
            self.save()
            argv = m._program(self.cfg, row)
            prompt = 'literal $HOME; $(false) "quoted"'
            p = subprocess.run([argv[0], "-dfc", *argv[2:], prompt], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, env={"HOME":str(self.home), "PATH":"/usr/bin:/bin"})
            self.assertEqual((p.returncode, p.stdout), (0, prompt), p.stderr)
        self.registry.write_text('function changed() { :; }')
        # Receipt vs. exec race: a user can edit the registry AFTER preflight.
        p = subprocess.run([argv[0], "-dfc", *argv[2:], "ignore"], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, env={"HOME":str(self.home), "PATH":"/usr/bin:/bin"})
        self.assertEqual((p.returncode, p.stdout), (126, ""))
        self.assertFalse(m.list_tiers()[0]["available"])
        self.assertEqual(self.start("small")["status"], "failed")


if __name__ == "__main__":
    unittest.main()
