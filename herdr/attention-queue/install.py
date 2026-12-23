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
marker = ".local-attention-queue-v1"
# Install leaf modules before their callers and publish UI last.
files = [root / n for n in ("routing.py","monitor_role.py","monitor_launch.py","stream_editors.py","recurring_tasks.py","task_workers.py","monitor_commands.py",
                            "queue_cli.py","seed.json","README.md","MONITOR-API.md","MONITOR-GUIDANCE.md",
                            "MONITOR-EXAMPLES.md","MONITOR-DESIGN.md","WORKFLOW.md")]
files += [root / "mod" / n for n in ("fixture.js","mod.json","main.js")]
if os.path.lexists(dest) and (dest.is_symlink() or not (dest / marker).is_file()):
    sys.exit("Refusing to replace an unrelated installation.")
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
    if not dest.exists():
        folder.rename(dest) # Publish the complete new folder, not a half-built mod.
    else:
        for f in files:
            (folder/f.name).replace(dest/f.name)
print("Installed: " + str(dest))
