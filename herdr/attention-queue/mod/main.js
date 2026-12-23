// Attention Queue: the CLI owns all authoritative state and delivery checks.
// This view keeps unfinished text here; opening or refreshing is read-only.
import { View, div } from "gpui-kit";
import { h_flex, v_flex, Input, InputState, Textarea, TextareaState } from "gpui-base";
import { checking, closeOverlay, exec, home, props, settings, theme, window } from "herdr";
import { fixture } from "./fixture.js";

const EVERY = 45000;
const ANY = "All";
const LABEL = {moving:"Moving", blocked:"Blocked", parked:"Shelved", scheduled:"Scheduled", complete:"Completed"};
const FRESH = {current:"Checked", stale:"Needs recheck", changed:"Evidence changed", missing:"Source missing"};
const LANE = {primary:"Primary focus", interrupt:"Interrupt", other:"Workstream"};
const GENERAL = "-";
const tierReady = t=>t?.available===true && typeof t.configRevision==="string" && /^[0-9a-f]{64}$/.test(t.configRevision) && t.configRevision.length===64;
const sameTier = (tier,pin)=>!!pin && tierReady(tier) && tier.id===pin.id && tier.configRevision===pin.configRevision;
const tierListed = (tiers,pin)=>Array.isArray(tiers) && tiers.some(t=>sameTier(t,pin));
const workFlags = (s,all=false)=>{
  const n=s.asks.filter(a=>a.urgent===true && (all || pending(a))).length;
  return [s.urgent===true ? "Urgent stream" : "",n ? n+" urgent ask"+(n===1?"":"s") : ""].filter(Boolean).join(" · ");
};
const liveTask = s=>["moving","blocked"].includes(s.state) && (!s.reportedState || ["moving","blocked"].includes(s.reportedState));
const workerReady = s=>{
  const w=s.worker;
  if (!liveTask(s) || s.plan || w?.available!==true || w.reservation!==null || !Number.isSafeInteger(w.revision) || w.revision<0) return false;
  // This one-run role is authorized by its own reviewed brief. A current
  // workstream report does not substitute for that brief (and vice versa).
  if (w.kind==="reviewer") return w.state==="assigned" && w.unassigned===false && w.recurring?.valid===true && !!w.recurring.source;
  return (!w.kind || w.kind==="owner") && s.fresh==="current" && w.unassigned===true && w.state==="unassigned";
};
const workerBooked = w=>["launching","unknown","started"].includes(w?.state) && Number.isSafeInteger(w.reservation) && w.reservation>0;
const CLARIFY = "Please clarify what you need from me, the options, and what happens if I don't respond.";
const pending = a => ["open","clarifying","awaiting_monitor"].includes(a.status);
const nameOf = s => LABEL[s.state] || s.state;
const reportOwner = s => s.reportedOwner || s.owner || "Unassigned";
const workerLabel = s => s.worker?.state==="claimed" && s.worker.holder
  ? (s.worker.kind==="reviewer" ? "Reviewer: " : "Worker: ")+s.worker.holder : "";
const ownerLine = s => [reportOwner(s),workerLabel(s)].filter(Boolean).join(" · ");
const attention = s => s.asks.filter(pending);
const reportQuestions = s => s.asks.filter(a=>a.monitorQuestion!==true && ["open","clarifying"].includes(a.status));
const remaining = s => s.fresh !== "current" && (reportQuestions(s).length || ["moving","blocked"].includes(s.state) || s.due);
const deliveryIssues = s => s.events.filter(e => ["held","uncertain","unrouted"].includes(e.delivery));
const recipient = (s,a) => a ? a.origin : s.origin;
const routed = (s,a) => !!(a ? a.originBound : s.originBound);
const ownerPickup = s => reportQuestions(s).filter(a=>!routed(s,a));
const MON = {vacant:"Vacant",running:"On duty",stale:"Check-in overdue",dead:"Session ended",unknown:"Identity uncertain",starting:"Starting"};
const RECEIPT = {pending:"Pending monitor review",routed:"Routed by monitor",filed:"Filed by monitor",question:"Monitor requests clarification"};
const monReady = m => !!m && Object.hasOwn(MON,m.state) && Number.isSafeInteger(m.generation) && m.generation>=0 && Number.isSafeInteger(m.pending) && m.pending>=0;
const receiptState = e=>{
  const key=String(e.receipt?.state || e.delivery || "").replace(/^monitor_/,"");
  return (e.receipt || String(e.delivery || "").startsWith("monitor_")) && Object.hasOwn(RECEIPT,key) ? key : "";
};
const receipts = (s,aid)=>s.events.filter(e=>(aid===undefined || e.ask===aid) && receiptState(e));
const wake = {queued:"Mailbox queued · wake not confirmed",notified:"Mailbox notified · read not confirmed",held:"Mailbox saved · wake held",uncertain:"Mailbox saved · wake uncertain",acknowledged:"Mailbox acknowledged",superseded:"Mailbox superseded after reconciliation"};
const actionTrail = e=>Array.isArray(e.receipt?.actions) ? e.receipt.actions : [];
const partial = r=>r.action!=="reopen" && (r.final===0 || r.final===false);
const mailbox = r=>r?.target ? (r.action==="respond" && r.delivery==="queued" ? "Reply saved · no wake" : wake[r.delivery] || "Mailbox status unconfirmed") : "";
const receiptText = e=>{
  const r=e.receipt, parts=actionTrail(e).filter(partial).length;
  return [e.sender && "Agent message from "+e.sender,RECEIPT[receiptState(e)],parts ? parts+" partial route"+(parts===1 ? "" : "s") : "",r?.actor && "by "+r.actor,
    r?.target && "→ "+r.target,mailbox(r),r?.reason].filter(Boolean).join(" · ");
};
const monSummary = s=>{
  const events=receipts(s), pendingCount=events.filter(e=>receiptState(e)==="pending").length;
  if (pendingCount) {
    const lastPartial=events.filter(e=>receiptState(e)==="pending" && actionTrail(e).some(partial)).pop();
    return pendingCount+" pending monitor review"+(lastPartial ? " · partial → "+lastPartial.receipt.target+" · "+mailbox(lastPartial.receipt) : "");
  }
  return events.length ? receiptText(events[events.length-1]) : "";
};
const draftKey = (s,a,mode) => "draft.v1." + JSON.stringify([s.id, a?.id || GENERAL, mode, mode === "response" ? recipient(s,a) : null]);
const age = s => {
  const delta = Date.now() - Date.parse(s);
  if (!Number.isFinite(delta)) return "unknown";
  if (delta < -60000) return "in the future";
  const m = Math.max(0, Math.floor(delta / 60000));
  return m < 1 ? "just now" : m < 60 ? m + "m ago" : m < 1440 ? Math.floor(m/60) + "h ago" : Math.floor(m/1440) + "d ago";
};
const checked = s => (FRESH[s.fresh] || "Unverified") + " · " + age(s.checked);
const line = (str,color,size) => div().min_w(0).truncate().text_color(color).text_size(size || 12).child(String(str ?? ""));
const para = (str,color,size) => div().min_w(0).whitespace_normal().text_color(color).text_size(size || 12).child(String(str ?? ""));
const click = (id,txt,fn,opt={}) => {
  const t = theme();
  const b = h_flex().id(id).flex_none().h(23).px(7).items_center().rounded(4)
    .bg(opt.on ? t.selected : opt.primary ? t.solid : t.surface)
    .border(1).border_color(opt.on ? t.accent : t.border)
    .child(line(txt,opt.off ? t.dim : opt.primary ? t.solid_foreground : opt.on ? t.accent : t.foreground,11).font_medium());
  if (opt.tip) b.tooltip(opt.tip);
  return opt.off ? b : b.cursor_pointer().hover(x=>x.bg(t.hover)).on_click((_e,cx)=>{cx.stop_propagation();fn(cx);cx.notify();});
};
const section = (txt,note) => {
  const t = theme();
  return h_flex().w_full().min_w(0).pt(8).pb(2).gap(8).items_center()
    .child(line(txt,t.foreground,13).font_semibold())
    .when(!!note,b=>b.child(line(note,t.muted,10)));
};
const tile = () => v_flex().min_w(0).flex_none().rounded(6).border(1).border_color(theme().border).bg(theme().surface).p(8).gap(4);
const tag = (txt,color) => line(txt,color,10).font_semibold().flex_none();
const fact = (label,value,color) => {
  const t = theme();
  return h_flex().min_w(0).items_start().gap(8).child(line(label,t.muted,11).w(72).flex_none())
    .child(para(value || "Not recorded",color || t.foreground).flex_1());
};

async function cli(args) {
  if (checking()) throw Error("Actions disabled in check.");
  const path = home() + "/.config/herdr-app/mods/attention-queue/queue_cli.py";
  const res = await exec("/usr/bin/python3",[path,...args],{timeout:15000});
  let doc;
  try { doc = JSON.parse(res.stdout); } catch {}
  if (res.code !== 0 || !doc || doc.error) throw Error(doc?.error || ("Local queue helper unavailable (exit " + res.code + ")."));
  return doc;
}

export default class AttentionQueue extends View {
  init(_props,cx) {
    this.handle = cx.focus_handle();
    this.tab = "glance";
    this.filter = ANY;
    this.search = InputState.new({placeholder:"Find by title, ID, owner, reason, next step or revisit date…"});
    this.search.on("change",(_e,cx)=>cx.notify());
    this.expanded = {};
    this.drill = null;
    this.doc = null;
    this.notice = "";
    this.error = "";
    this.reading = false;
    this.writing = false;
    this.width = 920;
    this.hist = false;
    this.lastAction = null;
    this.workerForm=null;this.workerTier=null;this.workerCancel=null;
    this.monitorOpen = false; this.tier = null; this.recover = null; this.cancel = null; this.agentHelp=false;
    if (checking()) {
      this.doc = fixture();
      this.pick(this.doc.streams[0],this.doc.streams[0].asks[0],"response");
      return;
    }
    this.reload(cx);
    cx.timer.every(EVERY,cx=>{ if (window()?.visible !== false) this.reload(cx); });
  }

  reload(cx) {
    if (checking() || this.reading || this.writing) return;
    this.reading = true;
    cx.spawn(async cx => { await this.readDoc(); this.reading = false; cx.notify(); });
  }
  async readDoc() {
    try {
      const d = await cli(["view"]);
      if (!Array.isArray(d.streams) || typeof d.day !== "string" || !d.streams.every(s=>
        s?.id && s.title && Array.isArray(s.asks) && Array.isArray(s.events))) throw Error("Local helper returned an incomplete view.");
      this.doc = d; this.error = "";
      // Never rebind a selected id to replacement launch settings. Even if
      // the exact old settings later return, the user must select again.
      for (const key of ["tier","workerTier"]) {
        if (this[key] && !tierListed(d.monitor?.tiers,this[key])) {
          this[key]=null;this.notice="The selected tier changed or is unavailable. Choose a tier again before spawning.";
        }
      }
    } catch (e) { this.error = String(e.message || e); }
  }

  // A separate retained native editor per selection. The key captures the
  // originating agent as well as the ask; a reroute never inherits its text.
  storeDraft(key,str) {
    if (!checking()) localStorage.setItem(key,str);
  }
  releaseEditor() {
    if (!this.editor) return;
    this.storeDraft(this.drill.key,this.editor.value());
    this.editor.blur(); this.editor.release(); this.editor = null;
  }
  pick(s,a,mode="response") {
    this.search.blur();
    this.releaseEditor();
    this.workerForm=null;this.workerTier=null;this.workerCancel=null;
    const key = draftKey(s,a,mode);
    const value = checking() ? "" : (localStorage.getItem(key) || "");
    this.drill = {id:s.id, aid:a?.id || GENERAL, key, mode};
    this.hist = false;
    const editor = mode === "schedule"
      ? InputState.new({placeholder:"YYYY-MM-DD",value})
      : TextareaState.new({rows:2,placeholder:mode === "shelve" ? "Why put this workstream on the shelf?" : "Write a reply, or a specific question…",value});
    this.editor = editor;
    editor.on("change",(_e,cx)=>{
      if (this.editor !== editor) return;
      this.storeDraft(key,editor.value()); cx.notify();
    });
  }
  back(tab) {
    if (tab==="glance") this.search.blur();
    this.releaseEditor(); this.drill = null; this.hist = false;
    this.tab = tab || this.tab;
    this.monitorOpen=false;
    this.workerForm=null;this.workerTier=null;this.workerCancel=null;
  }
  taskWrite(s,args,cx) {
    if (checking() || this.writing || this.reading || this.error || this.drill?.id!==s.id || !this.doc?.streams.includes(s)) return;
    this.writing=true;this.notice="";
    cx.spawn(async cx=>{
      try { const r=await cli(args);this.notice=s.title+" · "+(r.message || "Request recorded. Check the current task status."); }
      catch(e) { this.notice=s.title+" · "+String(e.message || e); }
      await this.readDoc();this.writing=false;cx.notify();
    });
  }
  urgencyButton(s,a) {
    const item=a || s, scope=a ? "ask" : "stream";
    return click("urgency-"+scope,item.urgent ? "Clear "+scope+" flag" : "Flag "+scope+" urgent",cx=>{
      if (typeof item.urgent!=="boolean" || (a && (this.drill?.aid!==a.id || !s.asks.includes(a)))) return;
      this.taskWrite(s,["urgency",s.id,a?.id || GENERAL,item.urgent ? "off" : "on"],cx);
    },{off:this.writing||this.reading||!!this.error,on:item.urgent===true,tip:"Passive flag on this "+scope+" only. No notification or dispatch."});
  }
  workerPanel(s) {
    const w=s.worker, t=theme(), busy=this.writing||this.reading||!!this.error, reviewer=w.kind==="reviewer", rec=w.recurring;
    const kind=reviewer ? "reviewer" : "agent";
    const receipt={unassigned:"Explicitly unassigned",assigned:reviewer ? "No reviewer on this run" : "Assigned",launching:"Launch reserved · not claimed",unknown:"Launch outcome unknown · inspect before retrying",
      started:reviewer ? "Reviewer started · review not claimed" : "Agent started · ownership not claimed",
      claimed:reviewer ? "Reviewer claimed this run · editor unchanged" : "Claimed by worker"}[w.state] || "Worker status unavailable";
    const tiers=Array.isArray(this.doc?.monitor?.tiers) ? this.doc.monitor.tiers : [];
    const available=workerReady(s) && tiers.some(tierReady);
    const form=available && this.workerForm?.id===s.id && this.workerForm.rev===w.revision && this.workerForm.kind===kind;
    const chosen=form && tiers.find(t=>sameTier(t,this.workerTier));
    const cancel=workerBooked(w) && this.workerCancel?.id===s.id && this.workerCancel.res===w.reservation;
    return v_flex().min_w(0).gap(3)
      .when(!!rec,b=>b.child(fact("Review brief",rec.source || "Not recorded"))
        .when(!!rec.verifiedAt,b=>b.child(fact("Brief check",rec.verifiedAt)))
        .child(fact("Cadence",[rec.days ? "Every "+rec.days+(rec.days===1?" day":" days") : "",rec.nextDue ? "Next due "+rec.nextDue : "No next date recorded"].filter(Boolean).join(" · ")))
        .when(rec.valid!==true,b=>b.child(para("Review brief unavailable: "+(rec.reason || "it needs to be checked again before launching a reviewer."),t.blocked,11))))
      .child(fact(reviewer ? "Reviewer" : "Task agent",[receipt,w.holder,w.tier,w.terminal || w.launchName,w.reservation ? "reservation "+w.reservation : ""].filter(Boolean).join(" · ")))
      .when(available && !form,b=>b.child(h_flex().child(click("worker-open","Spawn "+kind+"…",()=>{
        this.workerForm={id:s.id,rev:w.revision,kind};this.workerTier=null;
      },{off:busy,tip:reviewer ? "Start one review from the reviewed brief. The owner and editor stay in place." : "Choose a tier for this task, not the inbox monitor."}))))
      .when(workerReady(s) && !available,b=>b.child(para("No configured tier is available.",t.muted,11)))
      .when(form,b=>b.child(para(reviewer ? "Start one review of the brief above. This does not transfer ownership or editing rights, or schedule any launches." : "Choose a tier for this unassigned task. Starting a terminal does not assign ownership.",t.muted,11))
        .child(h_flex().gap(4).flex_wrap().children(tiers.map(t=>click("worker-tier-"+t.id,t.label+(tierReady(t) ? "" : " · unavailable"),
          ()=>{if (tierListed(this.doc?.monitor?.tiers,t)) this.workerTier={id:t.id,configRevision:t.configRevision};},
          {on:chosen?.id===t.id,off:busy||!tierReady(t),tip:t.reason || t.label}))))
        .child(h_flex().gap(4).child(click("worker-spawn",chosen ? "Spawn "+chosen.label+" "+kind : "Spawn "+kind,cx=>{
          if (!sameTier(chosen,this.workerTier) || !tierListed(this.doc?.monitor?.tiers,this.workerTier) || !workerReady(s) || this.workerForm?.rev!==w.revision || this.workerForm.kind!==kind) return;
          const pin=this.workerTier;
          this.workerForm=null;this.workerTier=null;this.taskWrite(s,["worker","spawn",s.id,pin.id,"--revision",String(w.revision),"--config-revision",pin.configRevision],cx);
        },{off:busy||!chosen})).child(click("worker-close","Back",()=>{this.workerForm=null;this.workerTier=null;}))))
      .when(workerBooked(w),b=>b.child(h_flex().gap(4).flex_wrap().child(click("worker-cancel",cancel ? "Confirm release of reservation "+w.reservation : "Inspect / release reservation…",cx=>{
        if (!cancel) {this.workerCancel={id:s.id,res:w.reservation};return;}
        if (this.workerCancel?.res!==w.reservation || this.workerCancel?.id!==s.id) return;
        this.workerCancel=null;this.taskWrite(s,["worker","cancel",s.id,"--reservation",String(w.reservation),"--confirm"],cx);
      },{off:busy})).when(cancel,b=>b.child(click("worker-keep","Keep reservation",()=>{this.workerCancel=null;}))))
      .when(cancel,b=>b.child(para("Inspect the attempt and any terminal above first. Release only this reservation; no agent is stopped or started.",t.muted,11))));
  }
  monitorAction(action,snapshot,cx,chosen=null) {
    const m=this.doc?.monitor;
    if (checking() || this.writing || this.reading || this.error || !monReady(m) || m.generation!==snapshot.generation || m.state!==snapshot.state || m.holder!==snapshot.holder) return;
    let args;
    if (action==="spawn" && m.state==="vacant" && !m.reservation && !m.successor && this.tier?.gen===m.generation && sameTier(chosen,this.tier) && tierListed(m.tiers,this.tier)) {
      args=["monitor","spawn",this.tier.id,"--generation",String(m.generation),"--config-revision",this.tier.configRevision];
    } else if (action==="recover" && this.recover?.gen===m.generation && this.recover.state===m.state && this.recover.holder===m.holder && ["stale","dead"].includes(m.state) && m.recoverable===true) {
      args=["monitor","recover","--generation",String(m.generation),"--confirm"];
    } else if (action==="cancel" && Number.isSafeInteger(m.reservation) && m.reservation>0 && this.cancel?.gen===m.generation && this.cancel.reservation===m.reservation && snapshot.reservation===m.reservation) {
      args=["monitor","cancel-launch","--reservation",String(m.reservation),"--generation",String(m.generation),"--confirm"];
    } else return;
    this.writing=true; this.tier=null; this.recover=null; this.cancel=null;
    cx.spawn(async cx=>{
      try { const result=await cli(args);this.notice=result.message || "Monitor request recorded; see current status."; }
      catch (e) { this.notice=String(e.message || e)+" Check monitor status before retrying."; }
      await this.readDoc();this.writing=false;cx.notify();
    });
  }
  monitorPanel(m) {
    const t=theme(), busy=this.writing||this.reading||!!this.error;
    if (!monReady(m)) return tile().child(para("Monitor status unavailable. No launch or routing action is available.",t.blocked));
    const tiers=Array.isArray(m.tiers) ? m.tiers : [], chosen=this.tier?.gen===m.generation && tiers.find(t=>sameTier(t,this.tier));
    const confirms=this.recover?.gen===m.generation && this.recover.holder===m.holder && this.recover.state===m.state;
    const booked=Number.isSafeInteger(m.reservation) && m.reservation>0, cancel=this.cancel?.gen===m.generation && this.cancel.reservation===m.reservation;
    const activity=this.doc.streams.filter(s=>receipts(s).length);
    return v_flex().min_w(0).gap(6)
      .child(section("Inbox monitor",MON[m.state]))
      .child(fact("Holder",m.holder || "No registered monitor"))
      .child(fact("Check-in",m.lastSeen ? m.lastSeen+" · "+age(m.lastSeen) : "No check-in recorded"))
      .when(!!m.lastInboxCheck,b=>b.child(fact("Inbox read",age(m.lastInboxCheck)+" · "+m.lastInboxResult+" at last read")))
      .child(fact("Inbox",m.pending+" pending · generation "+m.generation))
      .when(!!m.roleHealth,b=>b.child(fact("Identity",m.roleHealth)))
      .when(!!m.successor,b=>b.child(fact("Handoff","Nominated: "+m.successor+" · not transferred until accepted")))
      .when(!!m.launch || booked,b=>b.child(fact("Launch",m.launch || "Reserved · terminal not confirmed")))
      .when(booked,b=>b.child(para("A launch is reserved. Cancel only after checking the attempt. This releases the reservation; it does not stop a terminal.",t.muted,11))
        .child(h_flex().gap(4).child(click("monitor-cancel",cancel ? "Confirm cancel reservation" : "Cancel reservation…",cx=>{
          if (cancel) this.monitorAction("cancel",m,cx); else this.cancel={gen:m.generation,reservation:m.reservation};
        },{off:busy})).when(cancel,b=>b.child(click("keep-reservation","Keep reservation",()=>{this.cancel=null;})))))
      .when(m.state==="vacant" && !booked && !m.successor,b=>b.child(section("Spawn monitor","Optional"))
        .child(para("Select an available tier to launch one agent. Leaving this vacant keeps feedback in the inbox.",t.muted,11))
        .child(h_flex().flex_wrap().gap(4).children(tiers.map(t=>click("tier-"+t.id,t.label+(tierReady(t) ? "" : " · unavailable"),
          ()=>{if (tierListed(this.doc?.monitor?.tiers,t)) this.tier={id:t.id,gen:m.generation,configRevision:t.configRevision};},
          {on:chosen?.id===t.id,off:busy||!tierReady(t),tip:t.reason || t.label}))))
        .when(!tiers.some(tierReady),b=>b.child(para("No configured launcher is available.",t.muted,11)))
        .child(h_flex().child(click("monitor-spawn",chosen ? "Spawn "+chosen.label+" monitor" : "Spawn monitor",cx=>this.monitorAction("spawn",m,cx,chosen),{off:busy||!chosen}))))
      .when(!!m.recoverable && ["stale","dead"].includes(m.state),b=>b.child(para("Recovering releases the current claim and fences its generation. A delayed check-in is not proof of exit. Nothing is spawned.",t.muted,11))
        .child(h_flex().gap(4).child(click("monitor-recover",confirms ? "Confirm recovery" : "Recover…",cx=>{
          if (confirms) this.monitorAction("recover",m,cx); else this.recover={gen:m.generation,holder:m.holder,state:m.state};
        },{off:busy}))
        .when(confirms,b=>b.child(click("cancel-recovery","Cancel",()=>{this.recover=null;})))))
      .child(this.agentControls(m))
      .when(!!activity.length,b=>b.child(this.group("inbox-activity","Feedback by workstream",activity,s=>{
        const all=receipts(s), e=all.find(x=>receiptState(x)==="pending") || all[all.length-1];
        return v_flex().id("inbox-"+s.id).rounded(4).p(4).cursor_pointer().hover(x=>x.bg(t.hover))
          .on_click((_ev,cx)=>{this.monitorOpen=false;this.pick(s,s.asks.find(a=>a.id===e.ask) || null);this.hist=true;cx.notify();})
          .child(line(s.title,t.foreground,12)).child(para(monSummary(s),t.muted,11));
      },4)));
  }
  agentControls(m) {
    const t=theme(), gen=" --generation "+m.generation, safe=(s,fallback)=>/^[a-z0-9][a-z0-9-]*$/.test(s || "") ? s : fallback;
    const owner=safe(m.holder,"CURRENT-SLUG"), next=safe(m.successor,"SUCCESSOR-SLUG");
    const copy=(id,label,cmd)=>{
      const text='/usr/bin/python3 "$HOME/.config/herdr-app/mods/attention-queue/queue_cli.py" monitor '+cmd;
      return click("agent-copy-"+id,label,cx=>{cx.write_to_clipboard(text);this.notice="Copied "+label+". Run only from the appropriate agent session.";},{tip:text});
    };
    return v_flex().min_w(0).gap(4)
      .child(h_flex().child(click("agent-help",this.agentHelp ? "Hide agent commands" : "Agent commands…",()=>{this.agentHelp=!this.agentHelp;})))
      .when(this.agentHelp,b=>b.child(para("Copy a command for the agent’s own terminal. Replace uppercase placeholders. Register or preview may need --terminal with that agent’s own terminal ID. Copying does not change the role.",t.muted,11))
        .when(!!m.holder,b=>b.child(para("For a manual handoff, the successor must first register its own mailbox from a different session. Nominate that existing mailbox slug, not a new name. The successor previews the inbox before accepting.",t.muted,11)))
        .when(!!m.holder && !m.successor && Array.isArray(m.tiers) && m.tiers.some(tierReady),b=>b.child(para("For a successor launch, copy the tier ID and its matching configRevision from monitor status.",t.muted,11)))
        .child(h_flex().flex_wrap().gap(4).child(copy("status","Status","status"))
          .when(m.state==="vacant",b=>b.child(copy("register","Self-register","register MY-SLUG"+gen+" --eligible")))
          .when(!!m.holder,b=>b.child(copy("handoff","Nominate successor","handoff SUCCESSOR-SLUG --as "+owner+gen))
            .when(!m.successor && Array.isArray(m.tiers) && m.tiers.some(tierReady),b=>b.child(copy("launch-successor","Launch successor…","spawn TIER-ID --as "+owner+gen+" --config-revision SELECTED-TIER-CONFIG-REVISION")))
            .child(copy("leave","Leave role","leave --as "+owner+gen)))
          .when(!!m.successor,b=>b.child(copy("preview","Successor: preview inbox","preview "+next+gen+" --eligible"))
            .child(copy("accept","Successor: accept","accept "+next+gen)))));
  }
  mutate(verb,s,a,text,cx,fromEditor=false) {
    if (checking() || this.writing || this.reading || this.error) return;
    const msg = String(text || "").trim(), aid = a?.id || GENERAL;
    const isResponse = verb === "reply" || verb === "clarify";
    const clearing = verb === "unplan";
    const mode = isResponse ? "response" : verb;
    if (isResponse && !monReady(this.doc?.monitor)) return;
    if ((clearing ? !s.plan : !msg) || !this.doc || !this.doc.streams.includes(s)) return;
    if (a && !s.asks.includes(a)) return;
    const stamp = JSON.stringify([verb,s.id,aid,msg]);
    if (this.lastAction?.stamp === stamp && Date.now() - this.lastAction.at < 2000) return;
    const key = draftKey(s,a,mode);
    if (fromEditor && this.drill?.key !== key) return;
    const original = fromEditor ? this.editor.value() : null;
    this.writing = true; this.notice = "";
    cx.spawn(async cx => {
      try {
        // argparse must see even a literal "--help" response as text.
        const end = msg.startsWith("-") ? ["--",msg] : [msg];
        const args = clearing ? [verb,s.id] : isResponse ? [verb,s.id,aid,...end] : [verb,s.id,...end];
        const result = await cli(args);
        this.lastAction = {stamp,at:Date.now()};
        this.notice = s.title + " · " + (result.message || "Saved. Check the event history for delivery.");
        // A queued monitor item is durable, not necessarily delivered or read.
        // Keep failed/unconfirmed drafts and edits made while the write was in flight.
        if (fromEditor && (!isResponse || !!receiptState(result)) && localStorage.getItem(key) === original) {
          this.storeDraft(key,"");
          if (this.drill?.key === key && this.editor?.value() === original) this.editor.set_value("");
        }
      } catch(e) { this.notice = s.title + " · " + String(e.message || e) + (fromEditor ? " · Draft retained." : ""); }
      await this.readDoc(); this.writing = false; cx.notify();
    });
  }

  group(id,title,rows,render,limit,empty) {
    const t = theme(), expanded = this.expanded[id], count = rows.length;
    return v_flex().gap(3).flex_none().min_w(0)
      .child(section(title,String(count)))
      .when(count === 0 && !!empty,b=>b.child(para(empty,t.muted,11)))
      .children((expanded ? rows : rows.slice(0,limit)).map(render))
      .when(count > limit,b=>b.child(h_flex().child(click("more-"+id,expanded ? "Fewer" : "Show "+(count-limit)+" more",()=>{this.expanded[id]=!expanded;}))));
  }
  followup(s) {
    const pickup = ownerPickup(s), issues = deliveryIssues(s);
    const onlyLocal = issues.every(e=>e.delivery==="unrouted");
    return h_flex().min_w(0).gap(4).flex_wrap()
      .when(!!pickup.length,b=>b.child(click("pickup-"+s.id,"Owner pickup · "+pickup.length+" unclaimed ask"+(pickup.length===1 ? "" : "s"),
        ()=>this.pick(s,pickup[0]),{tip:"No registered filing agent. Not waiting on you; the monitor inbox still accepts feedback."})))
      .when(!!issues.length,b=>b.child(click("delivery-"+s.id,
        onlyLocal ? issues.length+" unsent note"+(issues.length===1 ? "" : "s") : "Delivery issues · "+issues.length,
        ()=>{const e=issues[issues.length-1];this.pick(s,s.asks.find(a=>a.id===e.ask) || null);this.hist=true;},
        {tip:onlyLocal ? "Saved locally; no recipient. Open event history." : "Open the stored responses and their delivery states."})));
  }
  streamRow(prefix,s,sub,flags=false) {
    const t = theme(), narrow = this.width < 570;
    return v_flex().id(prefix+"-"+s.id).min_w(0).rounded(4).px(7).py(5).gap(2)
      .cursor_pointer().hover(b=>b.bg(t.hover)).on_click((_e,cx)=>{
        this.pick(s,(prefix==="recheck" ? reportQuestions(s)[0] : null) || null); cx.notify();
      })
      .child(h_flex().gap(8).items_center().min_w(0)
        .child(line(s.title,t.foreground,12).font_medium().flex_1())
        .when(!narrow,b=>b.child(line(ownerLine(s),t.muted,11).w(92).tooltip(ownerLine(s))))
        .child(tag(nameOf(s),s.state==="blocked" ? t.blocked : t.muted))
        .when(!narrow,b=>b.child(line(checked(s),s.fresh === "current" ? t.dim : t.blocked,10).w(146))))
      .when(!!workFlags(s,prefix==="all"),b=>b.child(tag(workFlags(s,prefix==="all"),t.blocked)))
      .when(!!sub || narrow,b=>b.child(line([narrow ? [ownerLine(s),checked(s)].join(" · ") : "",sub].filter(Boolean).join("  /  "),t.muted,11)))
      .when(!!monSummary(s),b=>b.child(line(monSummary(s),t.accent,11).tooltip(monSummary(s))))
      .when(flags,b=>b.child(this.followup(s)));
  }
  focusCard(s,beside) {
    const t = theme(), color = s.lane === "primary" ? t.accent : t.blocked;
    const ownerHandling = s.lane === "interrupt" && s.fresh === "current" && !attention(s).length;
    // Orientation, not another decision card. Keep routing/verification
    // exceptions small and attached to this stream rather than relisting it.
    return v_flex().min_w(0).px(6).py(3).gap(2).id("lane-"+s.id).when(beside,b=>b.flex_1()).cursor_pointer().hover(b=>b.bg(t.hover))
      .on_click((_e,cx)=>{this.pick(s,null);cx.notify();})
      .child(h_flex().min_w(0).gap(6).items_center().child(tag(LANE[s.lane].toUpperCase(),color))
        .child(line(nameOf(s)+" · "+ownerLine(s),t.muted,10)))
      .child(line(s.title,t.foreground,14).font_semibold())
      .when(!!workFlags(s),b=>b.child(tag(workFlags(s),t.blocked)))
      .child(line("Next: "+(s.next || "not reported"),t.muted,11).tooltip(s.next || "Not reported"))
      .when(!remaining(s),b=>b.child(line((ownerHandling ? "No decision requested · " : "")+checked(s),t.dim,10)))
      .when(!!remaining(s),b=>b.child(h_flex().child(click("recheck-"+s.id,checked(s),()=>this.pick(s,reportQuestions(s)[0] || null),
        {tip:"Open the report and any unverified question."}))))
      .when(!!s.due,b=>b.child(line("Back for review · "+s.revisit,t.muted,11)))
      .when(!!monSummary(s),b=>b.child(line(monSummary(s),t.accent,11).tooltip(monSummary(s))))
      .when(!!(ownerPickup(s).length || deliveryIssues(s).length),b=>b.child(this.followup(s)));
  }
  askCard(s,a,context) {
    const t = theme(), id = "ask-"+s.id+"-"+a.id, narrow = this.width < 620;
    const disabled = !!(this.writing || this.reading || this.error || !monReady(this.doc?.monitor));
    const history=receipts(s,a.id), latest=history[history.length-1];
    const title = a.status === "clarifying" ? "Clarification requested" : a.monitorQuestion===true ? "Monitor question" : "Decision";
    const information = v_flex().min_w(0).gap(3)
      .child(h_flex().gap(6).min_w(0).items_center()
        .when(a.urgent===true || s.urgent===true,b=>b.child(tag(a.urgent===true ? "Urgent ask" : "Urgent stream",t.blocked)))
        .child(tag(title,t.accent)).child(line(context,t.muted,11)))
      .child(para(a.text,t.foreground,13).font_medium())
      .child(para("Without a response: "+(a.without || "not recorded"),t.muted,11));
    const actions = v_flex().min_w(0).gap(3)
      .child(line("Response → monitor inbox",t.muted,10))
      .when(!!latest,b=>b.child(line(receiptText(latest),t.accent,10).tooltip(receiptText(latest))))
      .child(h_flex().flex_wrap().gap(4)
        .child(click(id+"-write","Respond…",()=>this.pick(s,a)))
        .child(click(id+"-clarify",a.status === "clarifying" ? "Clarification requested" : "Request clarification",
          cx=>this.mutate("clarify",s,a,CLARIFY,cx),{off:disabled || a.status === "clarifying",tip:CLARIFY})));
    return (narrow ? v_flex() : h_flex()).flex_none().min_w(0).gap(narrow ? 6 : 14).p(8).rounded(5)
      .bg(t.surface).border(1).border_color(t.border).child(narrow ? information : information.flex_1())
      .child(narrow ? actions : actions.w(222).flex_none());
  }
  glance(streams) {
    const t = theme();
    const pairs = streams.flatMap(s=>attention(s).map(a=>({s,a})));
    const rank = ({s,a})=>a.urgent===true ? 2 : s.urgent===true ? 1 : 0;
    const live = pairs.filter(({s,a})=>["open","clarifying"].includes(a.status) &&
      (a.monitorQuestion===true || (s.state!=="complete" && s.reportedState!=="complete" && s.fresh==="current" && routed(s,a))))
      .sort((x,y)=>rank(y)-rank(x));
    // Older confirmations do not become an "all clear". Keep their questions
    // out of the current count, but show how many and how to recheck.
    const activeLane = s=>s.state !== "complete" && s.state !== "parked" && s.state !== "scheduled";
    const focus = streams.filter(s=>s.lane === "primary" && activeLane(s));
    const interrupts = streams.filter(s=>s.lane === "interrupt" && activeLane(s));
    const lanes = [...focus,...interrupts];
    const hasFlags = s=>!!(ownerPickup(s).length || deliveryIssues(s).length || receipts(s).some(e=>receiptState(e)==="pending"));
    const due = streams.filter(s=>s.due && !lanes.includes(s));
    const verify = streams.filter(s=>remaining(s) && !lanes.includes(s) && !s.due);
    const follow = streams.filter(s=>hasFlags(s) && !lanes.includes(s) && !s.due && !remaining(s));
    const flagged = streams.filter(s=>liveTask(s) && !!workFlags(s) && !lanes.includes(s) && !due.includes(s) && !verify.includes(s) &&
      !follow.includes(s) && !live.some(p=>p.s===s));
    const card = p=>this.askCard(p.s,p.a,lanes.includes(p.s) && lanes.filter(s=>s.lane===p.s.lane).length===1 ? LANE[p.s.lane] : p.s.title);
    const beside=this.width>=620 && lanes.length<=2;
    let body = v_flex().flex_none().min_w(0).gap(3);
    if (lanes.length) body = body.child((beside ? h_flex() : v_flex()).min_w(0).gap(5).children(lanes.map(s=>this.focusCard(s,beside))));
    if (!focus.length) body = body.child(line("No active primary focus recorded.",t.muted,11));
    body = body.child(this.group("decisions","Needs a response",live.filter(p=>p.a.status === "open"),card,3,
      this.error ? "Cannot verify current asks." : "No verified filed asks waiting on you."));
    const clarifying = live.filter(p=>p.a.status === "clarifying");
    if (clarifying.length) body = body.child(this.group("clarifying","Awaiting clarification",clarifying,card,1));
    if (flagged.length) body=body.child(this.group("flagged","Flagged workstreams",flagged,s=>this.streamRow("flagged",s,"No current decision requested"),2));
    if (due.length) body = body.child(this.group("due","Back for review",due,s=>this.streamRow("due",s,"Revisit "+s.revisit+" · "+(s.why || "Scheduled review"),hasFlags(s)),2));
    if (verify.length) body = body.child(this.group("recheck","Needs recheck",verify,s=>this.streamRow("recheck",s,reportQuestions(s).length ? reportQuestions(s).length+" unverified ask(s) · "+reportQuestions(s)[0].text : (FRESH[s.fresh] || "Not verified"),hasFlags(s)),2));
    if (follow.length) body = body.child(this.group("follow","Agent follow-up",follow,s=>this.streamRow("follow",s,"",true),2));
    return body;
  }
  all(streams) {
    const t=theme(), filter=this.filter;
    const terms = this.search.value().trim().toLowerCase().split(/\s+/).filter(Boolean);
    const matches = !terms.length ? streams : streams.filter(s=>{
      const text=[s.title,s.id,ownerLine(s),s.why,s.next,s.revisit,s.reportedWhy,s.reportedRevisit].filter(Boolean).join(" ").toLowerCase();
      return terms.every(word=>text.includes(word));
    });
    const rows = matches.filter(s=>filter===ANY || s.state===filter);
    if (filter==="scheduled") rows.sort((a,b)=>{
      const x=a.revisit || "\uffff", y=b.revisit || "\uffff";
      return x < y ? -1 : x > y ? 1 : a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
    });
    return v_flex().min_w(0).gap(4)
      .child(h_flex().gap(4).flex_wrap().children([ANY,...Object.keys(LABEL)].map(k=>click("f-"+k,
        (LABEL[k] || k)+" "+matches.filter(s=>k===ANY || s.state===k).length,()=>{this.filter=k;},{on:k===filter}))))
      .child(section("Workstreams",rows.length+" shown"+(filter==="scheduled" ? " · earliest revisit first" : "")))
      .children(rows.map(s=>this.streamRow("all",s,[s.lane !== "other" ? LANE[s.lane] : "",s.revisit ? "Revisit "+s.revisit : "",
        s.state === "parked" ? s.why : s.next].filter(Boolean).join(" · "))))
      .when(!rows.length,b=>b.child(para(terms.length ? "No matching workstreams in this state. Clear the search or select All." : "No workstreams here.",t.muted)));
  }
  composer(s,a) {
    const t=theme(), {mode,aid,key}=this.drill, raw=this.editor.value(), has=!!raw.trim();
    const gone = aid !== GENERAL && !a, done = !!a && !pending(a);
    const changed = gone || draftKey(s,a,mode) !== key;
    const busy = this.writing || this.reading || !!this.error || changed || (mode==="response" && !monReady(this.doc?.monitor));
    const stale = s.fresh !== "current";
    const edit = mode==="schedule" ? Input.new(this.editor).h(26) : Textarea.new(this.editor).h(52);
    const box = tile().gap(6);
    if (mode !== "response") {
      const schedule = mode==="schedule";
      const valid = has && (!schedule || /^\d{4}-\d{2}-\d{2}$/.test(raw.trim()));
      return box.child(tag(schedule ? "SET A REVISIT DATE" : "SHELVE THIS WORKSTREAM",t.accent))
        .child(para(schedule ? "Return this stream to Glance on a local calendar date. No notification." : "Keep this workstream in the tracker with a reason for pausing.",t.muted,11))
        .child(edit.w_full().px(6).border(1).rounded(4).border_color(t.input).bg(t.background).text_color(t.foreground))
        .child(h_flex().gap(5).items_center().child(click("save-plan",schedule ? "Save date" : "Shelve",cx=>this.mutate(mode,s,null,raw,cx,true),{off:busy||!valid}))
          .child(click("cancel-plan","Back to response",()=>this.pick(s,null))).when(has,b=>b.child(line("Draft kept locally",t.dim,10))));
    }
    const explain = changed ? "Target changed. Draft kept; choose the ask again before sending."
      : !monReady(this.doc?.monitor) ? "Monitor inbox unavailable. Your draft stays here."
      : (done ? (a.status==="withdrawn" ? "Withdrawn ask. " : "Closed ask. ") : a?.monitorQuestion===true ? "The monitor is asking about this feedback, not reopening the original task. " : stale ? "Evidence needs rechecking. " : "")+
        "Feedback is saved for the monitor. Queuing it does not deliver it to an owner or answer an ask.";
    const source=recipient(s,a), history=receipts(s,a?.id || GENERAL);
    const noteOnly=!!a && (done || (a.monitorQuestion!==true && (stale || s.reportedState==="complete")));
    const actualQuestion = has ? raw : CLARIFY;
    return box
      .child(h_flex().min_w(0).gap(7).items_center().child(tag("FEEDBACK",t.accent)).child(line("→ monitor inbox",t.foreground,12).font_medium()))
      .when(!!source,b=>b.child(line("Original filing: "+source,t.muted,10)))
      .when(!!a,b=>b.child(para(a.text,t.foreground,13).font_semibold()).child(para("Without a response: "+(a.without || "not recorded"),t.muted,11)))
      .child(para(explain,(changed || stale) ? t.blocked : t.muted,11))
      .when(!!history.length,b=>b.child(para(receiptText(history[history.length-1]),t.accent,11)))
      .child(edit.w_full().p(5).border(1).rounded(4).border_color(t.input).bg(t.background).text_color(t.foreground))
      .child(h_flex().flex_wrap().gap(5).items_center()
        .child(click("send-reply",noteOnly ? "Queue as note" : "Queue feedback",cx=>this.mutate("reply",s,a,raw,cx,true),{off:busy||!has,primary:!busy&&has}))
        .child(click("ask-question",noteOnly ? "Send question as note" : has ? "Ask as clarification" : "Request clarification",cx=>this.mutate("clarify",s,a,actualQuestion,cx,has),
          {off:busy||(!has && a?.status === "clarifying"),tip:has ? "Send this question rather than an answer." : CLARIFY}))
        .when(has,b=>b.child(line("Draft kept locally",t.dim,10))));
  }
  detail(s) {
    const t=theme(), d=this.drill;
    const a = s.asks.find(a=>a.id===d.aid) || null;
    const selected = (id)=>d.mode==="response" && d.aid === id;
    const askChoice = a=>h_flex().id("choose-"+s.id+"-"+a.id).min_w(0).rounded(4).p(5).gap(7)
      .bg(selected(a.id) ? t.selected : t.surface).cursor_pointer().hover(b=>b.bg(t.hover))
      .on_click((_e,cx)=>{this.pick(s,a);cx.notify();})
      .when(a.urgent===true,b=>b.child(tag("Urgent ask",t.blocked)))
      .child(tag(({clarifying:"Clarifying",awaiting_monitor:"Awaiting monitor",answered:"Answered",withdrawn:"Withdrawn"})[a.status] || "Open",selected(a.id) ? t.accent : t.muted))
      .child(line(a.text,t.foreground,11).flex_1());
    const events = [...s.events].sort((x,y)=> (Date.parse(y.at)-Date.parse(x.at)) || ((y.id||0)-(x.id||0)));
    const delivery = {unrouted:"Saved locally · no recipient",queued:"Queued for delivery",notified:"Notified · read not confirmed",acknowledged:"Acknowledged",uncertain:"Delivery uncertain",held:"Delivery held"};
    const event = e=>{
      const trail=actionTrail(e), key="route-trail-"+s.id+"-"+e.id;
      return v_flex().min_w(0).px(6).py(4).gap(2)
        .child(para([e.at,e.kind,e.ask && e.ask!==GENERAL ? "ask: "+e.ask : "",e.origin,receiptState(e) ? receiptText(e) : delivery[e.delivery] || e.delivery].filter(Boolean).join(" · "),deliveryIssues({events:[e]}).length ? t.blocked : t.muted,10))
        .child(para(e.text,t.foreground,12))
        .when(trail.length>1 || trail.some(partial),b=>b.child(h_flex().child(click(key,
          this.expanded[key] ? "Hide routing history" : "Routing history · "+trail.length,()=>{this.expanded[key]=!this.expanded[key];}))))
        .when(!!this.expanded[key],b=>b.children(trail.map(r=>v_flex().min_w(0).pl(8).py(2)
          .child(para([partial(r) ? "Partial" : "Final",r.action,r.at,r.actor && "by "+r.actor,r.target && "→ "+r.target,mailbox(r)].filter(Boolean).join(" · "),t.muted,10))
          .child(para(r.reason,t.foreground,11))
          .when(!!r.excerpt,x=>x.child(para("Excerpt: "+r.excerpt,t.muted,11))))));
    };
    const plan = d.mode!=="response";
    return v_flex().min_w(0).gap(4)
      .child(h_flex().min_w(0).flex_wrap().gap(6).items_center()
        .child(click("detail-back","‹ Back",()=>this.back()))
        .child(tag((LANE[s.lane] || "Workstream").toUpperCase(),s.lane==="interrupt" ? t.blocked : t.accent))
        .child(line(nameOf(s)+" · "+reportOwner(s),t.muted,11)))
      .child(para(s.title,t.foreground,18).font_semibold())
      .when(s.urgent===true,b=>b.child(tag("Urgent stream",t.blocked)))
      .when(!!s.editor,b=>b.child(fact("Editor",s.editor.editor || "No continuing editor recorded"))
        .when(!!s.editor.lastReassignment,x=>{
          const h=s.editor.lastReassignment;
          return x.child(fact("Last reassigned",h.from+" → "+h.to+" · by "+h.by+" · "+h.at+" UTC · "+h.reason));
        })
        .when(!!s.editor.offer?.to,b=>b.child(fact("Editor offer",s.editor.offer.to+" · awaiting acceptance; not transferred"))))
      .child(fact(s.plan ? "Your plan" : s.state==="parked" ? "Shelved why" : "Why",s.why))
      .when(!!s.plan,b=>b.child(fact("Agent report",
        [LABEL[s.reportedState] || s.reportedState, s.reportedRevisit ? "Revisit "+s.reportedRevisit : "",s.reportedWhy].filter(Boolean).join(" · "))))
      .child(fact("Next",s.next))
      .when(!!s.revisit,b=>b.child(fact("Revisit",s.revisit+(s.due ? " · back for review" : " · local date"))))
      .child(h_flex().flex_wrap().gap(5)
        .when(typeof s.urgent==="boolean",b=>b.child(this.urgencyButton(s,null)))
        .child(click("plan-date","Set revisit date",()=>this.pick(s,null,"schedule"),{on:d.mode==="schedule",off:s.state==="complete"}))
        .child(click("plan-shelf","Shelve…",()=>this.pick(s,null,"shelve"),{on:d.mode==="shelve",off:s.state==="complete"}))
        .when(!!s.plan,b=>b.child(click("clear-plan",s.state==="scheduled" ? "Clear revisit" : "Take off shelf",
          cx=>this.mutate("unplan",s,null,"",cx),{off:this.writing||this.reading||!!this.error,tip:"Remove your plan and show the latest reported status. No agent will be contacted."}))))
      .when(plan,b=>b.child(this.composer(s,null)))
      .when(!!s.worker,b=>b.child(this.workerPanel(s)))
      .when(!plan,b=>b.child(section("Response",s.asks.length ? "Choose a question or a workstream note" : "Workstream note"))
        .children(s.asks.map(askChoice))
        .when(a && typeof a.urgent==="boolean",b=>b.child(h_flex().child(this.urgencyButton(s,a))))
        .when(s.asks.length>0,b=>b.child(h_flex().child(click("general","Workstream note",()=>this.pick(s,null),{on:selected(GENERAL)}))))
        .child(this.composer(s,a)))
      .child(section("Evidence",checked(s)))
      .when(!!s.changeHint,b=>b.child(para(s.changeHint,t.blocked,11)))
      .child(fact("Checked",s.checked ? s.checked+" · "+(s.by || "unknown verifier") : "No timestamp"))
      .child(fact("Source",s.source || "Not recorded"))
      .when(!!s.source,b=>b.child(h_flex().child(click("copy-path","Copy source path",cx=>{cx.write_to_clipboard(home()+"/"+s.source);this.notice="Source path copied."; }))))
      .child(section("Event history",String(events.length)))
      .children((this.hist ? events : events.slice(0,3)).map(event))
      .when(!events.length,b=>b.child(para("No events recorded.",t.muted,11)))
      .when(events.length>3,b=>b.child(h_flex().child(click("events-expand",this.hist ? "Show recent" : "Show all "+events.length,()=>{this.hist=!this.hist;}))));
  }
  render(cx) {
    const t = theme(), doc = this.doc, streams = doc?.streams || [], overlay = props()?.overlay, check=checking();
    const m=doc?.monitor;
    const sel = this.drill ? streams.find(s=>s.id===this.drill.id) : null;
    const tabBtn=(id,title)=>click("tab-"+id,title,()=>this.back(id),{on:this.tab===id&&!this.drill&&!this.monitorOpen});
    const root = v_flex().id("attention-queue").track_focus(this.handle).size_full().min_h(0).min_w(0).overflow_hidden()
      .bg(overlay ? t.popover : t.background).text_color(t.foreground).text_size(12).gap(4).p(7)
      .on_size_change((size,cx)=>{const w=size.width/(Number(settings()?.zoom)||1);if(Math.abs(w-this.width)>1){this.width=w;cx.notify();}})
      .on_key_down((e,cx)=>{
        if (e.key!=="escape") return;
        if (this.monitorOpen) {this.monitorOpen=false;this.recover=null;this.cancel=null;this.tier=null;} else if (this.drill) this.back(); else if (overlay) closeOverlay(overlay); else return;
        cx.stop_propagation();cx.notify();
      })
      .child(h_flex().min_w(0).gap(6).items_center().child(line("Tasks & Asks",t.foreground,16).font_semibold().flex_1())
        .when(this.width>=480 && !!doc,b=>b.child(line(doc.day+" · local",t.muted,11)))
        .child(click("refresh",this.writing ? "Saving…" : this.reading ? "Reading…" : "Refresh",cx=>this.reload(cx),{off:this.reading||this.writing})))
      .child(h_flex().flex_wrap().gap(4)
        .child(tabBtn("glance","Glance")).child(tabBtn("all","All Workstreams"+(doc ? " · "+streams.length : "")))
        .child(click("monitor-status","Monitor · "+(monReady(m) ? (m.state==="running" ? m.holder || MON[m.state] : MON[m.state])+" · "+m.pending+" pending" : "Unavailable"),
          ()=>{this.monitorOpen=!this.monitorOpen;this.search.blur();this.editor?.blur();this.tier=null;this.recover=null;this.cancel=null;},{on:this.monitorOpen})))
      .when(check || (!this.drill && !this.monitorOpen && this.tab==="all"),b=>b.child(h_flex().min_w(0).flex_none().gap(4).items_center()
        .child(Input.new(this.search).id("stream-search").flex_1().min_w(0).h(25).px(6).rounded(4)
          .border(1).border_color(t.input).bg(t.surface).text_size(12).text_color(t.foreground))
        .when(!!this.search.value(),r=>r.child(click("clear-search","Clear search",()=>{this.search.set_value("");this.search.focus();})))))
      .when(!!this.error,b=>b.child(para("Queue unavailable · "+this.error+(doc ? " Showing last read; actions paused." : ""),t.blocked,12)))
      .when(!!this.notice,b=>b.child(h_flex().items_start().min_w(0).gap(4).p(4).bg(t.raised)
        .child(para(this.notice,t.foreground,11).flex_1()).child(click("dismiss-notice","Dismiss",()=>{this.notice="";}))));
    let content = v_flex().id("body-"+(this.monitorOpen ? "monitor" : sel ? "detail-"+sel.id : this.tab)).flex_1().min_w(0).min_h(0).overflow_y_scrollbar().gap(4);
    if (this.monitorOpen || check) content=content.child(this.monitorPanel(m));
    if (!doc) content = content.child(para(this.error ? "Coverage unknown. Refresh to retry." : "Reading the local queue…",t.muted));
    else if (check || !this.monitorOpen) {
      if (check || (!this.drill && this.tab==="glance")) content=content.child(this.glance(streams));
      if (check || (!this.drill && this.tab==="all")) content=content.child(this.all(streams));
      if (sel) content=content.child(this.detail(sel));
      else if (this.drill) content=content.child(para("This stream is no longer in the current view. No reply sent.",t.blocked)).child(h_flex().child(click("lost-back","‹ Back",()=>this.back())));
    }
    return root.child(content)
      .when(!!doc,b=>b.child(line(this.error ? "Last successful read · not live" : (doc.coverage || "Local queue · registered streams only"),t.muted,10).tooltip(doc.coverage || "Coverage not reported.")));
  }
}
