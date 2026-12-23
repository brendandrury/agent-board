"""Disposable HOME; no host installs, live Herdr or database access."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parent
V1=".local-attention-queue-v1"
V2=".local-attention-queue-v2"
V3=".local-attention-queue-v3"


class InstallerGeneration(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.home=Path(temp.name); self.env=dict(os.environ,HOME=str(self.home))
        self.dest=self.home/".config/herdr-app/mods/attention-queue"
        self.dest.parent.mkdir(parents=True)
        self.checker=self.home/".local/bin/herdr-app"
        self.checker.parent.mkdir(parents=True); self.checker.write_text("#!/bin/sh\nexit 0\n"); self.checker.chmod(0o700)

    def run_installer(self):
        return subprocess.run([sys.executable,"-B",str(ROOT/"install.py")],env=self.env,capture_output=True)

    def test_fresh_and_repeat_install_refuse_the_exact_legacy_approval_predicate(self):
        for _ in range(2):
            self.assertEqual(self.run_installer().returncode,0)
            self.assertTrue((self.dest/V3).is_file())
            # Legacy v1 installers proceed on existing non-symlink dirs only
            # when (dest / V1).is_file(); v2 installers also accept V2. A v3
            # install must expose neither, or they would drop the overseer CLI.
            self.assertFalse((self.dest/V1).is_file()); self.assertFalse((self.dest/V2).is_file())

    def test_migrate_only_after_check_and_preserve_local_extras(self):
        self.dest.mkdir(); (self.dest/V1).touch(); extra=self.dest/"local-extra"; extra.write_text("keep")
        self.checker.write_text("#!/bin/sh\nexit 1\n")
        self.assertNotEqual(self.run_installer().returncode,0)
        self.assertTrue((self.dest/V1).exists()); self.assertFalse((self.dest/V3).exists())
        self.checker.write_text("#!/bin/sh\nexit 0\n")
        self.assertEqual(self.run_installer().returncode,0)
        self.assertFalse((self.dest/V1).exists()); self.assertTrue((self.dest/V3).is_file())
        self.assertEqual(extra.read_text(),"keep")

    def test_upgrade_v2_to_v3_leaves_no_marker_a_v2_installer_accepts(self):
        self.dest.mkdir(); (self.dest/V2).touch(); extra=self.dest/"local-extra"; extra.write_text("keep")
        self.assertEqual(self.run_installer().returncode,0)
        self.assertEqual(sorted(p.name for p in self.dest.iterdir() if p.name.startswith(".local-attention-queue-v")),[V3])
        self.assertTrue((self.dest/"overseer_role.py").is_file()); self.assertEqual(extra.read_text(),"keep")

    def test_v3_refuses_future_ambiguous_and_unrelated_installations(self):
        self.dest.mkdir(); keep=self.dest/"queue_cli.py"; keep.write_text("unchanged")
        for names in [(),(".local-attention-queue-v4",),(V1,V2),(V2,V3),(V3,".local-attention-queue-v4")]:
            with self.subTest(markers=names):
                for n in names: (self.dest/n).touch()
                self.assertNotEqual(self.run_installer().returncode,0); self.assertEqual(keep.read_text(),"unchanged")
                for n in names: (self.dest/n).unlink()
