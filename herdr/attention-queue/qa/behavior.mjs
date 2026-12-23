// Exercise the *actual pane code*, using a memory-only stand-in for its helper.
import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { sandbox, allText, nodes, byId, argsOf } from "./standins.mjs";

const root = path.resolve(process.argv[2] || fileURLToPath(new URL("../mod/", import.meta.url)));
const home = "/qa/not-a-real-home";
const calls = [], forbidden = [], timers = [], tasks = [];
const nope = name => (...args) => {forbidden.push([name,args]); throw Error("Unexpected host call: "+name);};
const when = new Date().toISOString();
const today = when.substring(0,10);
const base = {
  id:"alpha", title:"Notebook", state:"moving", owner:"North",
  lane:"primary", origin:"north", originBound:true,
  why:"The editors need a format.", next:"Compare the proof.", checked:when,
  by:"North", source:"wt/example.out/NOTES.md", fresh:"current", due:false,
  revisit:null, asks:[], events:[],
};
const ask = {id:"format", text:"Which format?", without:"Printed proof waits.", origin:"west", originBound:true, status:"open"};
const legacy = {...ask,id:"cover",text:"Which cover?",origin:"south",originBound:false};
const localNote = {id:2,ask:"cover",kind:"clarify",text:"Saved only; awaiting an initiating agent.",delivery:"unrouted",origin:"south",at:when};
const cfgA="a".repeat(64),cfgB="b".repeat(64),cfgC="c".repeat(64);
const vacant = {state:"vacant",holder:null,generation:4,lastSeen:null,successor:null,pending:0,reservation:null,recoverable:false,
  tiers:[{id:"small",label:"Small",available:true,configRevision:cfgA},{id:"large",label:"Large",available:false,reason:"Launcher missing",configRevision:cfgC},
    {id:"old-helper",label:"Unversioned",available:true},{id:"bad-rev",label:"Invalid revision",available:true,configRevision:"A".repeat(64)}]};
const doc = {day:today, coverage:"Just the QA sample.", monitor:{...vacant}, streams:[
  {...base, asks:[legacy], events:[localNote]},
  {...base,id:"urgent",title:"Printing",lane:"interrupt",state:"blocked",fresh:"changed",asks:[{...ask,text:"Double-sided?"}]},
  {...base,id:"late",title:"Paper",lane:"other",fresh:"stale",asks:[{...ask,text:"Change weight?"}]},
  {...base,id:"missing",title:"Binding",lane:"other",fresh:"missing",asks:[{...ask,text:"Glue?"}]},
  {...base,id:"folded",title:"Index",lane:"other",fresh:"stale"},
  {...base,id:"shelf",title:"Shelf",state:"parked",lane:"other",plan:{state:"parked"},
    why:"Wait for approval.",reportedState:"blocked",reportedWhy:"Proof not signed",reportedRevisit:null},
  {...base,id:"due",title:"Final pass",state:"scheduled",revisit:today,due:true,lane:"other",plan:{state:"scheduled"}},
  {...base,id:"done",title:"Proof ready",state:"complete",lane:"other"},
]};
let result = {id:5,delivery:"monitor_pending",message:"Queued for monitor review."}, writeError="";
let readError = "";
let visible = true;
let waitForWrite;
const theme = new Proxy({}, {get:(_,s)=>"#-"+String(s)});
const host = {
  checking:()=>false, props:()=>({}), settings:()=>({zoom:1}),
  theme:()=>theme, window:()=>({visible}), home:()=>home,
  run:nope("run"), closeOverlay:nope("closeOverlay"),
  async exec(command, argv) {
    assert.equal(command, "/usr/bin/python3");
    const [entry, ...args] = argv;
    assert.equal(entry, home+"/.config/herdr-app/mods/attention-queue/queue_cli.py");
    calls.push(args);
    if (args[0] === "view") return readError ? {code:1,stdout:JSON.stringify({error:readError})} :
      {code:0,stdout:JSON.stringify(doc)};
    if (waitForWrite) await waitForWrite;
    return writeError ? {code:1,stdout:JSON.stringify({error:writeError})} : {code:0,stdout:JSON.stringify(result)};
  },
};
const copied=[];
const cx = {notify(){},stop_propagation(){},write_to_clipboard:s=>copied.push(s), focus_handle:()=>({focus(){}}),
  spawn:fn=>{tasks.push(Promise.resolve(fn(cx)));}, timer:{every:(_ms,fn)=>timers.push(fn)},
};
const drain = async () => {while(tasks.length) await Promise.all(tasks.splice(0));};
const Pane = await sandbox(root, host);
const view = new Pane();
view.init(null,cx);
await drain();
const tree = () => view.render(cx);
function text() {return allText(tree()).join("\n");}
function clickable(id) {return argsOf(byId(tree(),id) || {calls:[]}, "on_click")?.[0];}
async function click(id) {
  const fn = clickable(id); assert.ok(fn, "Expected active: "+id);
  fn({},cx); await drain();
}
const commands = () => calls.filter(args=>args[0]!=="view");
function includes(...strings) {
  const seen=text(); for (const str of strings) assert.ok(seen.includes(str), "Rendered tree missing: "+str);
}
function uniqueIds() {
  const ids = [...nodes(tree())].map(n=>argsOf(n,"id")?.[0]).filter(Boolean);
  assert.equal(new Set(ids).size,ids.length,"Duplicate interactive id");
}
assert.deepEqual(calls, [["view"]], "Opening must not mutate");
// First-use shape: an unsponsored question on the primary stream, with
// clarification already saved locally. This is ONE owner pickup, not the user's ask.
includes("PRIMARY FOCUS","INTERRUPT","No verified filed asks waiting on you.","Owner pickup · 1","1 unsent note");
assert.equal(allText(tree()).filter(t=>t===base.title).length,1,"Primary stream must appear once");
assert.ok(!text().includes(legacy.text) && !clickable("ask-alpha-cover-write") && !clickable("ask-alpha-cover-clarify"),
  "An unbound ask cannot be a human decision, even when the STREAM has a mailbox");
await click("delivery-alpha"); includes(localNote.text,"Saved locally · no recipient");
await click("detail-back"); await click("pickup-alpha"); includes(legacy.text, "→ monitor inbox"); await click("detail-back");
assert.deepEqual(commands(),[],"Opening owner or delivery detail cannot send or replay anything");
// A separate routed ask on that same stream is actionable and is rendered once.
doc.streams[0].asks.unshift(ask); await click("refresh");
includes("Which format?","Printed proof waits.","Needs recheck","Back for review");
assert.equal(allText(tree()).filter(t=>t===base.title).length,1);
assert.equal(allText(tree()).filter(t=>t===ask.text).length,1);
assert.ok(clickable("ask-alpha-format-write") && !clickable("ask-alpha-cover-write"));
assert.ok(!clickable("ask-urgent-format-write")&&!clickable("ask-late-format-write")&&!clickable("ask-missing-format-write"),
  "Noncurrent questions must not be presented as verified open asks");
await click("more-recheck");
includes("Change weight?", "Glue?","Index");
assert.deepEqual(commands(), [], "Expanding a group must not dispatch any command");
uniqueIds();
console.log("PASS: opening/expanding is read-only; current asks, interrupt and stale/missing/changed evidence are separated.");

// Pane size notifications are synthetic, not pixel/layout tests.
argsOf(byId(tree(),"attention-queue"),"on_size_change")[0]({width:385,height:530},cx);
includes("Which format?", "Needs recheck");
await click("recheck-urgent"); includes("Double-sided?"); await click("choose-urgent-format");
view.editor.type("Don't close the stale ask.",cx);
assert.ok(clickable("send-reply") && clickable("ask-question"), "Stale asks accept feedback without declaring them answered");
includes("Evidence needs rechecking","wt/example.out/NOTES.md","Send question as note");
await click("detail-back");
await click("pickup-alpha"); view.editor.type("Unbound note",cx);
includes("Queue feedback","Queuing it does not deliver it to an owner or answer an ask.");
writeError="Inbox write failed";
await click("send-reply");
assert.deepEqual(commands().at(-1), ["reply","alpha","cover","Unbound note"]);
includes("Inbox write failed", "Draft retained");
assert.equal(view.editor.value(),"Unbound note","A failed submission is retained, not silently discarded");
await click("choose-alpha-format");
assert.equal(view.editor.value(),"","Never carry a draft between recipients");
await click("choose-alpha-cover");
assert.equal(view.editor.value(),"Unbound note","Returning to its original target restores the draft");
writeError="";await click("send-reply");includes("Queued for monitor review.");
assert.equal(view.editor.value(),"","The durably queued text is not an unsent draft");
await click("detail-back");

// Command recorder never starts Python. Check exact argument boundaries, recipient ask,
// and hold/notification distinctions via the same JSON interface consumed in Herdr.
result = {id:8,delivery:"monitor_pending",message:"Queued for monitor review."};
await click("ask-alpha-format-write");
const message = "- Leave as-is;\n- use \"short\" instead.";
view.editor.type(message,cx);
let finish;
waitForWrite = new Promise(resolve=>{finish=resolve;});
const writing = clickable("ask-question");
const priorCount = commands().length;
writing({},cx); writing({},cx);
view.editor.type("New text while the first action is pending",cx);
finish(); await drain(); waitForWrite = null;
assert.equal(commands().length,priorCount+1,"Duplicate in-flight clicks dispatched twice");
assert.equal(view.editor.value(),"New text while the first action is pending");
assert.deepEqual(commands().at(-1),["clarify","alpha","format","--",message]);
includes("Queued for monitor review.");
doc.streams[0].events = [
  {id:7,ask:"cover",kind:"reply",text:"Unbound note",delivery:"unrouted",origin:"south",at:when},
  {id:8,ask:"format",kind:"clarify",text:message,delivery:"held",origin:"west",at:when},
  {id:9,ask:"format",kind:"clarify",text:"Maybe",delivery:"uncertain",origin:"west",at:when},
  {id:10,ask:"-",kind:"reply",text:"New note",delivery:"notified",origin:"north",at:when},
];
await click("refresh");
await click("events-expand");
includes("Saved locally · no recipient","Delivery held","Delivery uncertain","Notified · read not confirmed");
assert.ok(!text().includes("Acknowledged"));
await click("detail-back"); includes("Delivery issues");
console.log("PASS: stale evidence stays labeled, errors retain drafts, monitor accepts new feedback, historical delivery outcomes remain distinct.");

await click("tab-all");
await click("f-parked"); includes("Shelf"); assert.ok(!byId(tree(),"all-alpha"));
await click("all-shelf"); includes("Take off shelf","Your plan","Wait for approval.","Agent report","Blocked · Proof not signed");
await click("clear-plan");
assert.deepEqual(commands().at(-1),["unplan","shelf"]); await click("detail-back");
await click("f-scheduled"); await click("all-due"); includes("Clear revisit"); await click("clear-plan");
assert.deepEqual(commands().at(-1),["unplan","due"]); await click("detail-back");
await click("f-complete"); await click("all-done"); assert.ok(!clickable("plan-shelf") && !clickable("plan-date"));
await click("detail-back"); await click("f-All"); await click("all-alpha");
assert.ok(!clickable("clear-plan"), "A source-owned state does not imply a user override");
await click("plan-date"); view.editor.type("not a date",cx); assert.ok(!clickable("save-plan"));
view.editor.type("2030-03-18",cx); result = {message:"Revisit 2030-03-18. No work starts automatically."};
await click("save-plan");
assert.deepEqual(commands().at(-1),["schedule","alpha","2030-03-18"]);
await click("plan-shelf"); view.editor.type("Owner on leave",cx);
result = {message:"Shelved: Owner on leave"};
await click("save-plan"); assert.deepEqual(commands().at(-1),["shelve","alpha","Owner on leave"]);
await click("detail-back"); await click("tab-glance");
const before = calls.length;
readError = "read failed";
visible = false;
for (const f of timers) f(cx);
await drain();
assert.equal(calls.length,before,"Hidden pane did work on a polling tick");
visible = true;
await click("refresh");
includes("Queue unavailable", "Showing last read", "Last successful read · not live");
assert.ok(!clickable("ask-alpha-format-clarify"), "Unavailable data must never be actionable");
readError = ""; await click("refresh"); assert.ok(!text().includes("Queue unavailable"));
await click("ask-alpha-format-write"); view.editor.type("Unsaved new decision",cx);
// An authoritative re-read can change the selected target mid-edit.
doc.streams[0].asks[0].origin = "replacement"; await click("refresh");
assert.ok(!clickable("send-reply") && !clickable("ask-question"));
includes("Target changed"); assert.equal(view.editor.value(),"Unsaved new decision");
assert.deepEqual(forbidden, []);
console.log("PASS: filtered shelves/completed; scheduling and shelving args; hidden ticks; failed/recovered reads; rerouted draft blocked.");

// A mismatched helper cannot direct-deliver on behalf of monitor-mode UI.
delete doc.monitor;await click("refresh");await click("choose-alpha-format");view.editor.type("Do not fall back",cx);
assert.ok(!clickable("send-reply") && !clickable("ask-question"));includes("Monitor inbox unavailable");
doc.monitor={...vacant};await click("refresh");await click("detail-back");
const start=commands().length;
await click("monitor-status");includes("Vacant","0 pending · generation 4");
assert.ok(!clickable("monitor-spawn") && !clickable("tier-large") && !clickable("monitor-recover"));
await click("agent-help");await click("agent-copy-register");assert.match(copied.at(-1),/monitor register MY-SLUG --generation 4 --eligible$/);
await click("tier-small");
assert.ok(!clickable("tier-old-helper") && !clickable("tier-bad-rev"));
const outdatedMonitor=clickable("monitor-spawn");
doc.monitor.tiers[0].configRevision=cfgB;await click("refresh");
assert.ok(!clickable("monitor-spawn"),"Same tier id with new config requires a new monitor selection");
outdatedMonitor({},cx);await drain();
doc.monitor.tiers[0].configRevision=cfgA;await click("refresh");
assert.ok(!clickable("monitor-spawn"),"An invalidated choice must not revive if the old token returns");
doc.monitor.tiers[0].configRevision=cfgB;await click("refresh");await click("tier-small");
outdatedMonitor({},cx);await drain();
assert.equal(commands().length,start,"Opening, choosing a tier or copying commands must not dispatch anything");
await click("monitor-spawn");assert.deepEqual(commands().at(-1),["monitor","spawn","small","--generation","4","--config-revision",cfgB]);
assert.ok(!clickable("monitor-spawn"),"Selecting the tier is required on each new request");
doc.monitor={...vacant,state:"starting",successor:"candidate",launch:null,reservation:12};await click("refresh");
includes("Reserved · terminal not confirmed"); assert.ok(!clickable("monitor-spawn"));
const beforeCancel=commands().length;await click("monitor-cancel");assert.equal(commands().length,beforeCancel);
doc.monitor.reservation=13;await click("refresh");assert.ok(!text().includes("Confirm cancel reservation"));
await click("monitor-cancel");await click("monitor-cancel");
assert.deepEqual(commands().at(-1),["monitor","cancel-launch","--reservation","13","--generation","4","--confirm"]);
doc.monitor={...vacant,state:"running",generation:5,holder:"on-duty",successor:"candidate",lastSeen:when,roleHealth:"live",pending:1};
doc.streams[0].asks[0].status="awaiting_monitor";
doc.streams[0].events.push({id:11,ask:"format",at:when,kind:"reply",origin:"west",text:"Sample feedback",delivery:"monitor_pending"});
await click("refresh");includes("On duty","on-duty","Nominated: candidate","1 pending · generation 5",when,"1 pending monitor review");
includes("successor must first register its own mailbox from a different session");
assert.ok(!clickable("monitor-spawn") && !clickable("monitor-recover"));
await click("agent-copy-handoff");assert.match(copied.at(-1),/monitor handoff SUCCESSOR-SLUG --as on-duty --generation 5$/);
await click("agent-copy-preview");assert.match(copied.at(-1),/monitor preview candidate --generation 5 --eligible$/);
await click("agent-copy-accept");assert.match(copied.at(-1),/monitor accept candidate --generation 5$/);
await click("agent-copy-leave");assert.match(copied.at(-1),/monitor leave --as on-duty --generation 5$/);
doc.monitor.successor=null;await click("refresh");await click("agent-copy-launch-successor");
assert.match(copied.at(-1),/monitor spawn TIER-ID --as on-duty --generation 5 --config-revision SELECTED-TIER-CONFIG-REVISION$/);
await click("inbox-alpha");includes("Awaiting monitor","Pending monitor review","Sample feedback");
assert.ok(!text().includes("This ask was answered."));
await click("detail-back");assert.ok(!clickable("ask-alpha-format-write"));includes("1 pending monitor review");
const receipt=doc.streams[0].events.at(-1);
const part={at:when,action:"forward",actor:"on-duty",target:"east",reason:"Cover proof only.",final:0,excerpt:"Sample",delivery:"held",resolution:"keep"};
receipt.receipt={state:"pending",...part,actions:[part]};await click("refresh");
includes("1 pending monitor review · partial → east · Mailbox saved · wake held");
assert.ok(!clickable("ask-alpha-format-write"),"Partial routing does not turn awaiting_monitor into a human ask");
const last={at:when,action:"forward",actor:"on-duty",target:"west",reason:"Owner handles the proof.",final:1,delivery:"notified",resolution:"answer"};
receipt.delivery="monitor_routed";receipt.receipt={state:"routed",...last,actions:[part,last]};
doc.streams[0].asks[0].status="answered";doc.monitor.pending=0;await click("refresh");
await click("lane-alpha");await click("choose-alpha-format");
includes("Closed ask.", "Routed by monitor · 1 partial route · by on-duty · → west · Mailbox notified · read not confirmed",last.reason);
await click("route-trail-alpha-11");includes("Partial · forward",part.reason,"→ east · Mailbox saved · wake held","Excerpt: Sample","Final · forward");
for (const [delivery,label] of [["queued","Mailbox queued · wake not confirmed"],["uncertain","Mailbox saved · wake uncertain"],["acknowledged","Mailbox acknowledged"]]){
  receipt.receipt.delivery=delivery;last.delivery=delivery;await click("refresh");includes("→ west · "+label);
}
view.editor.type("Post-completion feedback",cx);await click("send-reply");
assert.deepEqual(commands().at(-1),["reply","alpha","format","Post-completion feedback"]);includes("Closed ask.");
await click("monitor-status");doc.monitor.state="unknown";await click("refresh");includes("Identity uncertain");
assert.ok(!clickable("monitor-recover")&&!clickable("monitor-spawn"));
doc.monitor.state="stale";doc.monitor.recoverable=true;await click("refresh");
const preRecover=commands().length;await click("monitor-recover");includes("Confirm recovery");assert.equal(commands().length,preRecover);
doc.monitor.generation=6;await click("refresh");assert.ok(!text().includes("Confirm recovery"),"Generation change cancels old confirmation");
await click("monitor-recover");await click("monitor-recover");
assert.deepEqual(commands().at(-1),["monitor","recover","--generation","6","--confirm"]);
// The old task remains complete with stale evidence. Only the monitor's new
// clarification is a human ask, until the submitted feedback awaits disposition.
const finished=doc.streams.find(s=>s.id==="done");finished.fresh="stale";finished.asks=[
  {...ask,id:"old",text:"Original decision?",status:"open"},
  {...ask,id:"clarify-draft",text:"Which part should I send?",origin:"on-duty",status:"open",monitorQuestion:true}];
await click("refresh");await click("tab-glance");includes("Monitor question","Which part should I send?");
assert.ok(clickable("ask-done-clarify-draft-write") && !clickable("ask-done-old-write"));
finished.asks[1].status="awaiting_monitor";await click("refresh");
assert.ok(!clickable("ask-done-clarify-draft-write"));includes("No verified filed asks waiting on you.");
assert.deepEqual(forbidden,[]);
console.log("PASS: monitor queue (legacy read-only, stale/closed feedback, receipts), opt-in spawn, unfaked handoff, fenced recovery/cancel, mixed-version fail-closed.");

// Flagging is passive. Only an otherwise-actionable question can be promoted.
const q={...ask,status:"open",originBound:true,urgent:false};
const w={revision:20,available:true,unassigned:true,state:"unassigned",reservation:null,terminal:null,holder:null,tier:null};
const work={...base,id:"free",title:"Open work",lane:"other",owner:"Unassigned",worker:w,urgent:false,asks:[
  {...q,id:"regular",text:"Ordinary decision?"},{...q,id:"active",text:"Flagged decision?",urgent:true}]};
doc.streams=[
  work,{...base,id:"owned",title:"Owned flagged work",urgent:true,lane:"other",asks:[]},
  {...base,id:"stale-flag",lane:"other",fresh:"stale",asks:[{...q,id:"flag",urgent:true}]},
  {...base,id:"closed-flag",lane:"other",state:"complete",asks:[{...q,id:"flag",status:"answered",urgent:true}]},
];
await click("refresh"); const untouched=commands().length; const words=allText(tree());
assert.ok(words.indexOf("Flagged decision?")>=0 && words.indexOf("Ordinary decision?")>words.indexOf("Flagged decision?"));
includes("Urgent ask","Flagged workstreams","Owned flagged work","Urgent stream","No current decision requested");
assert.ok(!clickable("ask-closed-flag-flag-write")&&!clickable("ask-stale-flag-flag-write"));
await click("ask-free-active-write");includes("Clear ask flag","Flag stream urgent");await click("urgency-ask");
assert.deepEqual(commands().at(-1),["urgency","free","active","off"]);
await click("urgency-stream");assert.deepEqual(commands().at(-1),["urgency","free","-","on"]);
assert.equal(commands().length,untouched+2,"Flags have no secondary launch or dispatch");
await click("worker-open");assert.ok(!clickable("worker-spawn")&&!clickable("worker-tier-large"));
await click("worker-tier-small");assert.equal(commands().length,untouched+2);
assert.ok(!clickable("worker-tier-old-helper") && !clickable("worker-tier-bad-rev"));
const outdatedWorker=clickable("worker-spawn");doc.monitor.tiers[0].configRevision=cfgC;await click("refresh");
assert.ok(!clickable("worker-spawn"),"Same tier id with new config requires a new worker selection");
outdatedWorker({},cx);await drain();assert.equal(commands().length,untouched+2);
await click("worker-tier-small");
w.revision=21;await click("refresh");assert.ok(!clickable("worker-spawn"),"Old selection cannot launch across revisions");
await click("worker-open");await click("worker-tier-small");let spawn=clickable("worker-spawn");spawn({},cx);spawn({},cx);await drain();
assert.deepEqual(commands().at(-1),["worker","spawn","free","small","--revision","21","--config-revision",cfgC]);assert.equal(commands().length,untouched+3);
Object.assign(w,{revision:22,state:"launching",reservation:31,tier:"small",available:false});
await click("refresh");includes("Launch reserved · not claimed");assert.ok(!clickable("worker-open")&&!clickable("worker-spawn"));
Object.assign(w,{state:"started",terminal:"t99"});await click("refresh");includes("Agent started · ownership not claimed","t99","reservation 31");
await click("worker-cancel");assert.equal(commands().length,untouched+3);w.reservation=32;await click("refresh");
assert.ok(!text().includes("Confirm release of reservation 31"));await click("worker-cancel");await click("worker-cancel");
assert.deepEqual(commands().at(-1),["worker","cancel","free","--reservation","32","--confirm"]);
for (const state of ["unknown","claimed","assigned"]) {
  Object.assign(w,{state,available:true,unassigned:false});await click("refresh");assert.ok(!clickable("worker-open")&&!clickable("worker-spawn"));
}
Object.assign(work,{reportedOwner:"Shift lead Nora",owner:"worker-mailbox"});Object.assign(w,{state:"claimed",holder:"worker-mailbox"});
await click("refresh");includes("Shift lead Nora","Claimed by worker","worker-mailbox");
await click("detail-back");await click("tab-all");await click("f-All");
for (const term of ["Shift lead Nora","worker-mailbox"]) {view.search.type(term,cx);assert.ok(byId(tree(),"all-free"),"Find by "+term);}
view.search.type("",cx);await click("all-free");delete work.reportedOwner;work.owner="Unassigned";w.holder=null;
Object.assign(w,{state:"unassigned",unassigned:true,available:true,reservation:null});
for (const [state,fresh] of [["parked","current"],["scheduled","current"],["complete","current"],["moving","stale"]]) {
  Object.assign(work,{state,fresh});await click("refresh");assert.ok(!clickable("worker-open")&&!clickable("worker-spawn"));
}
assert.deepEqual(forbidden,[]);
console.log("PASS: flag scope, ranking and passive owned/stale/closed states; explicit unassigned worker, tier/revision fence, duplicate launch guard, start vs ownership and deliberate cancellation.");

// An owned review gets its authority from a separately reviewed brief, not
// freshness of the owner's workstream report. Editing rights never follow launch.
const rec={days:7,source:"wt/example.out/WEEKLY.md",nextDue:"2030-03-21",valid:true,verifiedAt:when,due:false};
Object.assign(work,{state:"moving",reportedState:"moving",fresh:"stale",owner:"Design lead",editor:{editor:"editor-north",offer:{to:"editor-east"}}});
work.editor.lastReassignment={from:"editor-south",to:"editor-north",by:"shift-lead",reason:"Shift handoff",at:"2030-03-15 09:30:00"};
Object.assign(w,{state:"assigned",kind:"reviewer",unassigned:false,recurring:rec,revision:51,reservation:null,available:true,holder:null});
const beforeReview=commands().length;await click("refresh");
includes("Design lead","Editor","editor-north","editor-east · awaiting acceptance; not transferred","Review brief",rec.source,
  "Every 7 days · Next due 2030-03-21","No reviewer on this run","Spawn reviewer…");
includes("Last reassigned","editor-south → editor-north · by shift-lead","Shift handoff");
assert.ok(!text().includes("Spawn agent…"));
await click("worker-open");await click("worker-tier-small");includes("Spawn Small reviewer","does not transfer ownership");
assert.equal(commands().length,beforeReview,"Opening/choosing a reviewer tier never starts an agent or monitor");
await click("worker-spawn");
assert.deepEqual(commands().at(-1),["worker","spawn","free","small","--revision","51","--config-revision",cfgC]);
Object.assign(w,{state:"started",terminal:"t90",reservation:39,available:false});await click("refresh");
includes("Reviewer started · review not claimed","t90","editor-north");assert.ok(!clickable("worker-open"));
Object.assign(w,{state:"claimed",holder:"review-west"});await click("refresh");includes("Reviewer claimed this run · editor unchanged","review-west","editor-north");
assert.ok(!clickable("worker-open"));
Object.assign(w,{state:"assigned",holder:null,reservation:null,terminal:null,available:true});Object.assign(rec,{valid:false,reason:"Independent review brief changed."});
work.fresh="current";await click("refresh");includes("Review brief unavailable: Independent review brief changed.");assert.ok(!clickable("worker-open"));
rec.valid=true;
for (const state of ["scheduled","parked","complete"]) {
  work.state=state;await click("refresh");assert.ok(!clickable("worker-open"));
  work.state="moving";work.reportedState=state;await click("refresh");assert.ok(!clickable("worker-open"));work.reportedState="moving";
}
work.state="blocked";w.available=false;await click("refresh");assert.ok(!clickable("worker-open"),"A valid review brief cannot override the backend availability gate");
w.available=true;w.recurring=null;await click("refresh");assert.ok(!clickable("worker-open"),"An owned row alone is not a review assignment");
assert.equal(commands().length,beforeReview+1);
assert.deepEqual(forbidden,[]);
console.log("PASS: continuing editor and pending transfer; independently verified recurring reviewer on stale owned row; held/invalid/inactive gates; one manual launch, editor unchanged.");
