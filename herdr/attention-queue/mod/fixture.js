// Synthetic render coverage for herdr-app check only; no fallback feed.
export function fixture() {
  const day = "2026-12-22";
  const base = {
    id: "alpha", title: "Field notes", lane: "primary", state: "moving", owner: "North",
    why: "Collect one week's observations.", next: "First notebook ready to read.",
    checked: "2026-12-22T11:00:00-08:00", by: "North", source: "wt/example.out/NOTES.md",
    fresh: "current", revisit: null, due: false, origin: "North", originBound: true, urgent:false, asks: [], events: []
  };
  return {day, coverage: "Render fixtures only.", monitor: {state:"vacant",holder:null,generation:2,lastSeen:null,pending:1,successor:null,recoverable:false,
    tiers:[{id:"small",label:"Small",available:true,configRevision:"a".repeat(64)},{id:"large",label:"Large",available:false,configRevision:"b".repeat(64)}]}, streams: [
    {...base, editor:{editor:"North",offer:{to:"East"}},worker:{state:"assigned",kind:"reviewer",unassigned:false,available:true,revision:2,reservation:null,terminal:null,holder:null,tier:null,
      recurring:{days:7,source:"wt/example.out/REVIEW-BRIEF.md",nextDue:"2026-12-29",valid:true,verifiedAt:base.checked}}, asks: [
      {id:"format",text:"Use the short notebook?",without:"The editor keeps the current outline.",origin:"North",originBound:true,status:"open",urgent:true},
      {id:"cover",text:"Include a cover?",without:"Leave the first page blank.",origin:"South",originBound:false,status:"clarifying"}
    ], events:[{at:"2026-12-22T10:00:00-08:00",kind:"note",text:"Checked the first draft.",origin:"North",delivery:"saved"},
      {at:"2026-12-22T10:30:00-08:00",ask:"format",kind:"clarify",text:"Which template?",origin:"North",delivery:"monitor_pending"}]},
    {...base,id:"offset",title:"Page numbering",lane:"interrupt",state:"blocked",fresh:"changed",asks:[{id:"page",text:"Start on page 2?",without:"Printing waits.",origin:"West",originBound:false,status:"open"}]},
    {...base,id:"shelf",title:"Print edition",lane:"other",state:"parked",why:"Waiting for a physical proof.",plan:{state:"parked"}},
    {...base,id:"date",title:"Review batch",lane:"other",state:"scheduled",revisit:day,due:true,plan:{state:"scheduled"}},
    {...base,id:"label",title:"Label sheet",lane:"other",state:"complete"}
  ]};
}
