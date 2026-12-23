"""Explicit macOS diagnostic: one synthetic, disposable Herdr terminal.

No provider/model, auth, real worktree, shared memories, or queue. Custom HTTP
fixture returns one deterministic Responses tool call and a canned completion.
Codex receives an allowlisted environment and a fresh isolated home/workspace.
The outer macOS seatbelt forbids external networking and real user home reads.
Requires the installed native codex binary and hc. Does NOT install anything.

Example (use the actual native Homebrew binary, not a profile script):
  python3 qa/codex-no-daemon-probe.py --npm-wrapper --code-mode --codex /opt/homebrew/.../bin/codex
Drop --code-mode for the direct exec_command control. --npm-wrapper runs a
synthetic zsh function and the installed npm codex.js in the empty home.

Exit 0 requires unmodified in-process PTY binding and verified teardown.
If the outer seatbelt forbids exec of macOS /bin/ps, expect exit 1, EPERM,
and a separate outside-kernel ancestry result taken while the actual tool
process is held. That observation is NOT an in-process authentication.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0,str(ROOT))
import routing


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--codex",required=True,type=Path,help="absolute path of the native installed binary, not a preset")
    p.add_argument("--npm-wrapper",action="store_true",help="use a clean zsh function + installed npm codex launcher")
    p.add_argument("--code-mode",action="store_true",help="enable installed code_mode using synthetic tool data")
    opts=p.parse_args()
    codex=opts.codex.resolve(strict=True)
    if (sys.platform!="darwin" or codex.name!="codex" or not codex.is_relative_to(Path("/opt/homebrew"))
            or not os.access(codex,os.X_OK)):
        raise ValueError("requires native Homebrew-installed macOS Codex")
    hc=routing._hc()
    name="aq-probe-"+uuid.uuid4().hex[:16]
    def cmd(*args):
        return subprocess.run([hc,*args],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,timeout=5)
    with tempfile.TemporaryDirectory(dir="/private/tmp",prefix=name) as td:
        base=Path(td); home=base/"home"; ch=home/".codex"; tmp=base/"tmp"; work=base/"work"
        for d in (home,ch,tmp,work): d.mkdir(mode=0o700)
        shutil.copyfile(ROOT/"routing.py",work/"routing.py")  # just the code under test
        launcher=base/"launch.py"
        launcher.write_text("""import os,re,sys
tid=os.environ.get('HC_TERMINAL_ID','')
if not re.fullmatch(r't[0-9a-z]+',tid): sys.exit(20)
home,ch,tmp,work,profile,codex,wrapper,code_mode=sys.argv[1:]
env=dict(HOME=home,CFFIXED_USER_HOME=home,CODEX_HOME=ch,TMPDIR=tmp,PATH='/opt/homebrew/bin:/usr/bin:/bin',SHELL='/bin/sh',
         TERM='xterm-256color',TERM_PROGRAM='ghostty',COLORTERM='truecolor',
         LC_ALL='C',HC_TERMINAL_ID=tid,PYTHONDONTWRITEBYTECODE='1')
args=['--no-daemon','-C',work,'-s','danger-full-access','-a','never','Perform the one synthetic local check.']
if code_mode=='True': args[:0]=['--enable','code_mode']
prog=[codex]+args if wrapper=='False' else ['/bin/zsh','-fc','fixture() { /opt/homebrew/bin/codex "$@"; }; fixture "$@"; status_for_test=$?; exit $status_for_test','fixture']+args
os.execve('/usr/bin/sandbox-exec',['sandbox-exec','-f',profile]+prog,env)
""")
        (work/"probe.py").write_text("""import json,os,subprocess,time
from pathlib import Path
import routing
t=routing._Target(**json.loads(Path('target.json').read_text()))
ans={'ran':True,'env_matches':os.environ.get('HC_TERMINAL_ID')==t.terminal}
try:
    ans['binding']=routing._binding(t,True,time.monotonic()+2.5)[0]
except ValueError as e:
    ans['binding']='refused'
    ans['reason']=str(e)
    try:
        chain=[]
        for p in routing._ancestors(os.getpid(),time.monotonic()+2.5):
            b=Path(p.comm).name
            chain.append([b if b in ('codex','sh','zsh','python3','Python','codex-code-mode-host') else 'other',
                p.pid==t.agent_pid,p.start==t.agent_start,p.group==t.fg_pid,p.tty_group==t.fg_pid])
        ans['ancestry']=chain
    except ValueError:
        ans['ancestry']='not visible'
    try:
        pc=subprocess.run(['/bin/ps','-p',str(os.getpid()),'-o','pid='],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1)
        ans['ps_exit']=pc.returncode
    except OSError as e: ans['ps_launch_errno']=e.errno
# Parent will inspect this *actual* tool PID while it is still here. Never
# put real session/thread identifiers, argv or environment in either report.
Path('held-pid').write_text(str(os.getpid()))
Path('proof.tmp').write_text(json.dumps(ans)); Path('proof.tmp').rename('proof.json')
until=time.monotonic()+3
while not Path('observed').exists() and time.monotonic()<until: time.sleep(.05)
print('Synthetic identity check saved.')
""")
        info={"fixture":name,"requests":0,"tool_sent":False,"scoped_inspection":False}
        target_ready=threading.Event()

        class Fixture(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers()
                self.wfile.write(b'{"data":[{"id":"fixture"}]}')
            def do_POST(self):
                if self.path!="/v1/responses": self.send_error(404); return
                n=int(self.headers.get("Content-Length",0))
                if n<=0 or n>4000000: self.send_error(400); return
                request=json.loads(self.rfile.read(n))
                info["requests"]+=1
                for x in request.get("input",[]):
                    if isinstance(x,dict) and x.get("type") in ("function_call_output","custom_tool_call_output"):
                        v=str(x.get("output","")).lower()
                        info["result_indicators"]=[m for m in ("error","denied","sandbox","not permitted","operation not permitted","failed","traceback","no such file","saved","exit code 0","session_id","timeout") if m in v]
                scope={}; kinds={}
                for x in request.get("tools",[]):
                    if not isinstance(x,dict):continue
                    if x.get("type")=="namespace":
                        ts=x.get("tools",[]); ns=x.get("name")
                    else: ts=[x]; ns=None
                    for t in ts:
                        nam=t.get("name")
                        if nam in ("exec","exec_command","shell_command"):
                            scope[nam]=ns; kinds[nam]=t.get("type")
                names=list(scope)
                if names: info["surface"]=kinds
                self.send_response(200);self.send_header("Content-Type","text/event-stream");self.end_headers()
                def send(kind,**kw):
                    data=json.dumps(dict(type=kind,**kw))
                    self.wfile.write(("event: "+kind+"\ndata: "+data+"\n\n").encode());self.wfile.flush()
                send("response.created",response=dict(id="resp_fixture"))
                if not info["tool_sent"] and names:
                    if target_ready.wait(8):
                        tool="exec" if "exec" in names and opts.code_mode else names[0]
                        info["tool"]=tool
                        arg="cmd" if tool=="exec_command" else "command"
                        item=dict(type="function_call",id="fc_fixture",call_id="call_fixture",name=tool,
                                  arguments=json.dumps({arg:"/usr/bin/python3 probe.py"}))
                        if tool=="exec":
                            item=dict(type="custom_tool_call",id="fc_fixture",call_id="call_fixture",
                                      name=tool,input='text(await tools.exec_command({cmd:"/usr/bin/python3 probe.py"}))')
                        if scope[tool]: item["namespace"]=scope[tool]
                        send("response.output_item.added",output_index=0,item={**item,("input" if tool=="exec" else "arguments"):""})
                        send("response.output_item.done",output_index=0,item=item)
                        info["tool_sent"]=True
                send("response.completed",response=dict(id="resp_fixture",status="completed",output=[]))

        server=ThreadingHTTPServer(("127.0.0.1",0),Fixture)
        port=server.server_port
        th=threading.Thread(target=server.serve_forever,daemon=True);th.start()
        profile=base/"fixture.sb"
        profile.write_text(f'''(version 1)
(allow default)
(deny network*)
(allow network-outbound (remote ip "localhost:{port}"))
(deny file-read* file-write* (subpath "/Users") (subpath "/Volumes") (subpath "/Network")
      (subpath "/home") (subpath "/net") (subpath "/private/var/root")
      (subpath "/Library/Keychains")
      (subpath "/etc/codex") (subpath "/private/etc/codex"))
(deny mach-lookup (global-name "com.apple.securityd") (global-name "com.apple.SecurityServer"))
''')
        (ch/"config.toml").write_text(f'''model="fixture"
model_provider="synthetic"
cli_auth_credentials_store="file"
mcp_oauth_credentials_store="file"
check_for_update_on_startup=false
project_doc_max_bytes=0
[analytics]
enabled=false
[model_providers.synthetic]
name="Synthetic loopback only"
base_url="http://127.0.0.1:{port}/v1"
wire_api="responses"
requires_openai_auth=false
supports_websockets=false
[projects."{work}"]
trust_level="trusted"
''')
        terminal=None;created=None
        try:
            result=cmd("run","--bg","--json","--name",name,"--label","aq-fixture="+name,"--cwd",str(work),"--no-parent","--no-notify","--",
                       "/usr/bin/python3","-IS",str(launcher),str(home),str(ch),str(tmp),str(work),str(profile),str(codex),str(opts.npm_wrapper),str(opts.code_mode))
            entry=json.loads(result.stdout)
            if not (result.returncode==0 and entry["name"]==name and routing._TERM.fullmatch(entry["address"])):
                raise ValueError("fixture launch not confirmed")
            terminal=entry["address"]
            info["launch_fields"]={k:type(v).__name__ for k,v in entry.items()}
            info["initial_state"]=entry.get("state")
            found=cmd("get","--json",terminal)
            if found.returncode: raise ValueError("fixture exited during startup")
            record=json.loads(found.stdout)
            if record["name"]!=name or record["address"]!=terminal: raise ValueError("fixture identity changed")
            created=record["created_ms"]
            info["confirmed"]={"state":record["state"],"created_ms_type":type(created).__name__}
            until=time.monotonic()+23
            while time.monotonic()<until:
                try:
                    target,state=routing._inspect(terminal,time.monotonic()+1)
                    if target.created_ms!=created or target.app!="codex": break
                    if not target_ready.is_set():
                        (work/"target.json").write_text(json.dumps(target._asdict()))
                        info["scoped_inspection"]=True;target_ready.set()
                except ValueError:
                    pass
                check=cmd("get","--json",terminal)
                if check.returncode==0 and json.loads(check.stdout).get("state")=="finished":
                    info["exit_code"]=json.loads(check.stdout).get("exit_code");break
                if (work/"proof.json").is_file():
                    info.update(json.loads((work/"proof.json").read_text()))
                    pid=int((work/"held-pid").read_text())
                    observed,_=routing._inspect(terminal,time.monotonic()+1.5)
                    exp=routing._Target(**json.loads((work/"target.json").read_text()))
                    info["fresh_target_same"]=observed==exp
                    info["actual_tool_descends_from_target"]=any(
                        p.pid==observed.agent_pid and p.start==observed.agent_start and
                        p.group==observed.fg_pid and p.tty_group==observed.fg_pid
                        for p in routing._ancestors(pid,time.monotonic()+2))
                    (work/"observed").touch()
                    break
                if "result_indicators" in info and info["tool_sent"]: break
                time.sleep(.3)
            if not info.get("ran") and terminal:
                # No raw screens/logs retained or emitted. Only our private fixture.
                scr=cmd("read","--lines","18",terminal).stdout.lower()
                info["diagnostics"]=[word for word in ("trust","approval","sandbox","error","welcome",
                                     "sign in","fixture","responses","model","retrying","connect","failed",
                                     "denied","not permitted","is not a terminal","config","signal","panic",
                                     "library","no such file","term","profile","python","permission") if word.encode() in scr]
        finally:
            target_ready.set()
            try:
                found=cmd("get","--json",name)
                if found.returncode==0:
                    r=json.loads(found.stdout)
                    if (r["name"]==name and r.get("labels",{}).get("aq-fixture")==name and
                            r["cwd"]==str(work) and routing._TERM.fullmatch(r["address"]) and
                            (terminal is None or r["address"]==terminal) and
                            (created is None or created==r["created_ms"])):
                        if r["state"]=="live": cmd("kill",r["address"])
                        cmd("rm",r["address"])
            finally:
                server.shutdown();server.server_close()
            info["cleaned"]=cmd("get","--json",name).returncode!=0
        print(json.dumps(info,sort_keys=True))
        return 0 if info.get("binding")=="pty" and info["cleaned"] else 1

if __name__=="__main__": raise SystemExit(main())
