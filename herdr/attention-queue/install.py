"""Install only this mod; no changes to layouts, keys, existing panes or queue data."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import sys

root = Path(__file__).resolve().parent
parent = Path.home() / ".config/herdr-app/mods"
dest = parent / "attention-queue"
# Min reader generation: v2 understands attributed monitor mail and quiet
# monitor_response deliveries; v3 adds the overseer mailbox, so a v2 installer
# must refuse to replace it (it would drop the overseer command). Old
# installers recognize only their own and earlier marker filenames.
prefix = ".local-attention-queue-v"
legacy, marker = (prefix+"1", prefix+"2"), prefix+"3"

def installed_generation():
    if not os.path.lexists(dest):
        return None
    if not dest.is_symlink() and dest.is_dir():
        markers = [p for p in dest.iterdir() if p.name.startswith(prefix)]
        if len(markers)==1:
            p=markers[0]
            if p.name in (*legacy,marker) and not p.is_symlink() and p.is_file():
                return p.name
    sys.exit("Refusing to replace an unrelated, ambiguous, or newer installation.")
# Install leaf modules before their callers and publish UI last.
files = [root / n for n in ("routing.py","monitor_role.py","overseer_role.py","monitor_launch.py","stream_editors.py","recurring_tasks.py","task_workers.py","monitor_commands.py",
                            "queue_cli.py","seed.json","README.md","MONITOR-API.md","MONITOR-GUIDANCE.md",
                            "MONITOR-EXAMPLES.md","MONITOR-DESIGN.md","WORKFLOW.md","OVERSEER-API.md")]
files += [root / "mod" / n for n in ("fixture.js","mod.json","main.js")]
installed_generation()
if not parent.is_dir():
    sys.exit("No local Herdr mod directory; not installed.")
with tempfile.TemporaryDirectory(dir=parent.parent, prefix=".attention-stage-") as stage:
    folder = Path(stage) / "attention-queue"
    folder.mkdir(mode=0o700)
    for src in files:
        shutil.copyfile(src, folder/src.name)
        (folder/src.name).chmod(0o600)
    (folder/marker).touch(mode=0o600)
    subprocess.run([str(Path.home()/".local/bin/herdr-app"),"check",str(folder)],check=True)
    previous=installed_generation()  # recheck after staging and native validation
    if previous is None:
        folder.rename(dest) # Publish the complete new folder, not a half-built mod.
    else:
        if previous in legacy:
            # Rename, don't copy. A legacy installer must see *no* marker it
            # accepts. If a file replacement fails, this installer can retry.
            (dest/previous).rename(dest/marker)
        for f in files:
            (folder/f.name).replace(dest/f.name)
print("Installed: " + str(dest))
