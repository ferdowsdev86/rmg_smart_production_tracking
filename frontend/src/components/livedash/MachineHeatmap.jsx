import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowDown, ArrowUp, ChevronRight, Minus, Search, X } from "lucide-react";

import { resolveHrPhotoUrl } from "../../lib/hrPhoto";
import { DASH } from "./config";
import { hhmm, minutesSince } from "./derive";
import { Panel, Spark, STATUS_PILL, fmt } from "./ui";

/* cell background by % of this machine's hourly target */
function cellStyle(v, target, state, lineRunning) {
  if (state === "future") return { background: "#fff", color: "#cbd5e1" };
  if (v === 0) {
    if (!lineRunning) return { background: "#f8fafc", color: "#cbd5e1" };
    return { background: "#fecdd3", color: "#9f1239", fontWeight: 700 };
  }
  if (!target) return { background: "#eff6ff", color: "#1e3a8a" };
  const pct = (v / target) * 100;
  if (pct >= DASH.CELL_GREEN) return { background: "#059669", color: "#fff", fontWeight: 700 };
  if (pct >= DASH.CELL_LIGHT) return { background: "#bbf7d0", color: "#065f46", fontWeight: 600 };
  if (pct >= DASH.CELL_AMBER) return { background: "#fde68a", color: "#92400e", fontWeight: 600 };
  return { background: "#fca5a5", color: "#7f1d1d", fontWeight: 600 };
}

/* this machine's target for one hour: the layout target of the style(s) it
   sewed in that hour, else its day target */
const targetAt = (m, hour) => Number(m.hourTargets?.[String(hour)]) || m.machineHourTarget;

const WHY_NOT = {
  no_layout: "no line layout saved for this style",
  not_in_layout: "machine is not placed in this style's line layout",
};

const smv2 = (v) => (Number(v) || 0).toFixed(2);
const effTone = (eff) => (eff >= 80 ? "text-emerald-700" : eff >= 50 ? "text-amber-700" : "text-rose-700");

/* why the efficiency reads the way it does — for the cell tooltip */
function effTitle(m) {
  const L = m.layout;
  if (!L) return "No line layout data";
  if (m.eff == null) {
    const s = (L.styles || [])[0];
    if (!m.total) return "No output yet";
    return `Cannot be valued: ${WHY_NOT[s?.reason] || "no process SMV"}${s ? ` (${s.style})` : ""}`;
  }
  const basis = L.worked_basis === "punch" ? "punch" : "clock, no punch";
  const parts = [`Earned ${L.earned_min} min (pcs × process SMV) ÷ worked ${L.valued_min} min (${basis}) = ${m.eff}%`];
  if (L.eff_partial) parts.push(`${L.unmapped_pcs} pcs have no layout SMV — worked time shared by pieces (estimate)`);
  return parts.join(" · ");
}

/** What the line layout has a machine (or an empty station) sewing for one
    style: every process on its own line with its SMV. */
function ProcessLine({ row, showStyle, showStation = true }) {
  const ops = row.operations || [];
  const title = row.mapped
    ? `${row.style} · station ${row.station_no ?? "—"} · ${ops.map((o) => `${o.name} (SMV ${smv2(o.smv)})`).join(" + ")} · target ${Math.round(row.target_per_hour)}/hr${row.pcs ? ` · ${row.pcs} pcs` : ""}`
    : `${row.style} · ${row.pcs} pcs · ${WHY_NOT[row.reason] || ""}`;
  const dot = row.current ? <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-blue-500" title="Sewing this style now" /> : <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-slate-200" />;
  const nameW = showStyle ? "max-w-[130px] md:max-w-[150px]" : "max-w-[130px] md:max-w-[210px]";
  if (!row.mapped) {
    return (
      <div className="flex items-center gap-1 whitespace-nowrap text-[9.5px] leading-tight" title={title}>
        {dot}
        {showStyle ? <span className="hidden max-w-[104px] truncate font-semibold text-slate-500 md:inline">{row.style}</span> : null}
        <span className="max-w-[190px] truncate italic text-amber-700">{row.reason === "no_layout" ? "no layout saved" : "not in line layout"}</span>
        {showStyle && row.pcs ? <span className="hidden tabular-nums text-slate-400 md:inline">{row.pcs} pcs</span> : null}
      </div>
    );
  }
  return (
    <div title={title}>
      {(ops.length ? ops : [{ name: "—", smv: row.smv }]).map((o, i) => (
        <div key={i} className="flex items-center gap-1 whitespace-nowrap text-[9.5px] leading-tight">
          {i === 0 ? dot : <span className="h-1.5 w-1.5 shrink-0" />}
          {i === 0 && showStyle ? <span className="hidden max-w-[104px] truncate font-semibold text-slate-500 md:inline">{row.style}</span> : null}
          {i === 0 && showStation && row.station_no != null ? <span className="font-bold tabular-nums text-slate-500">St {row.station_no}</span> : null}
          <span className={`truncate font-semibold text-indigo-800 ${nameW}`}>{o.name || "—"}</span>
          <span className="rounded bg-indigo-50 px-1 font-bold tabular-nums text-indigo-700">SMV {smv2(o.smv)}</span>
          {i === 0 && showStyle && row.pcs ? <span className="hidden tabular-nums text-slate-400 md:inline">{row.pcs} pcs</span> : null}
        </div>
      ))}
    </div>
  );
}

function StationBadge({ no }) {
  return (
    <span className="shrink-0 rounded bg-slate-800 px-1 text-[10px] font-bold tabular-nums text-white" title="Station in the line layout">
      St {no ?? "—"}
    </span>
  );
}

const sameStyle = (a, b) => String(a || "").replace(/\s+/g, " ").trim().toUpperCase() === String(b || "").replace(/\s+/g, " ").trim().toUpperCase();

/* ---------- people: who is assigned, who is working, do they have the skill ---------- */

function Avatar({ url, name }) {
  const [bad, setBad] = useState(false);
  const src = bad ? null : resolveHrPhotoUrl(url);
  if (src) return <img src={src} alt="" loading="lazy" onError={() => setBad(true)} className="h-7 w-7 shrink-0 rounded-full object-cover ring-1 ring-slate-200" />;
  return <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-slate-200 text-[11px] font-bold text-slate-600">{(name || "?").trim().charAt(0)}</span>;
}

const SKILL_TONE = {
  green: "bg-emerald-100 text-emerald-800 ring-emerald-200",
  yellow: "bg-amber-100 text-amber-800 ring-amber-200",
  red: "bg-rose-100 text-rose-800 ring-rose-200",
};
const SKILL_ICON = { top: "✓", has: "✓", similar: "≈", none: "✕", ungraded: "?" };

function skillTitle(skill) {
  if (skill.reason === "top" || skill.reason === "has")
    return `Skill matrix: graded on ${skill.matched_operation || "this process"}${skill.efficiency != null ? ` at ${skill.efficiency}%` : ""}${skill.reason === "top" ? " — their top skill" : ""}`;
  if (skill.reason === "similar") return `Not graded on this process — similar skill: ${skill.matched_operation || "—"}${skill.efficiency != null ? ` (${skill.efficiency}%)` : ""}`;
  if (skill.reason === "none") return `No skill for this process in the skill matrix${skill.top_skill ? ` · top skill: ${skill.top_skill}` : ""}`;
  return "Not in the skill matrix (not graded)";
}

/** Does this person have the skill for the station's process? */
function SkillBadge({ skill }) {
  if (!skill) return null;
  const showEff = skill.efficiency != null && skill.reason !== "none" && skill.reason !== "ungraded";
  return (
    <span className={`shrink-0 whitespace-nowrap rounded px-1 text-[9.5px] font-bold ring-1 ${SKILL_TONE[skill.level] || "bg-slate-100 text-slate-500 ring-slate-200"}`} title={skillTitle(skill)}>
      {SKILL_ICON[skill.reason] || "?"} {skill.label}{showEff ? ` ${skill.efficiency}%` : ""}
    </span>
  );
}

const ROLE = {
  assigned: ["Assigned", "bg-indigo-100 text-indigo-900 ring-indigo-300", "Assigned to this process in the Operation Bulletin"],
};
/* someone who punched into the machine: are they on it right now? */
const STATE = {
  active: ["Active", "bg-emerald-100 text-emerald-900 ring-emerald-300", "Punched in — working on this machine now"],
  left: ["Left", "bg-slate-200 text-slate-700 ring-slate-300", "Signed out of this machine"],
  worked: ["Worked", "bg-amber-100 text-amber-900 ring-amber-300", "Punched into this machine that day"],
};

const hourLabel = (h) => `${String(h).padStart(2, "0")}–${String(Number(h) + 1).padStart(2, "0")}`;
const pcsHistory = (byHour) =>
  Object.entries(byHour || {})
    .map(([h, v]) => `${hourLabel(h)}: ${v}`)
    .join(" · ");

/** One person: photo, role / state, name, skill · card no., designation,
    in → out time, worked time and their own output on the machine. */
function PersonLine({ role, state, p, note }) {
  const base = state ? STATE[state] : ROLE.assigned;
  const label = state && role === "both" ? `Assigned · ${base[0].toLowerCase()}` : base[0];
  const tip = state && role === "both" ? `Assigned to this process in the bulletin · ${base[2].toLowerCase()}` : base[2];
  const out = p.out_time && p.out_time !== "—" ? p.out_time : null;
  return (
    <div className={`flex items-center gap-1.5 py-0.5 ${state === "left" ? "opacity-80" : ""}`}>
      <Avatar url={p.photo_url} name={p.name} />
      <div className="min-w-0 max-w-[330px] text-[9.5px] leading-tight">
        <div className="flex items-center gap-1 whitespace-nowrap">
          <span className={`inline-flex items-center gap-0.5 rounded px-1 text-[8.5px] font-bold uppercase tracking-wide ring-1 ${base[1]}`} title={tip}>
            {state === "active" ? <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-600" /> : null}
            {label}
          </span>
          <span className="max-w-[120px] truncate text-[10.5px] font-bold text-slate-800" title={p.name}>{p.name}</span>
          <SkillBadge skill={p.skill} />
          {p.pcs != null ? (
            <span className="shrink-0 rounded bg-slate-800 px-1 text-[9.5px] font-bold tabular-nums text-white" title={p.pcs ? `Own output on this machine · ${pcsHistory(p.pcs_by_hour)}` : "No bundle scanned by this person on this machine"}>
              {fmt(p.pcs)} pcs
            </span>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-x-1 whitespace-nowrap text-slate-500">
          {p.card_no ? <span className="font-semibold tabular-nums text-slate-600" title="Card / employee ID">{p.card_no}</span> : null}
          {p.designation && p.designation !== "—" ? <span className="max-w-[90px] truncate">· {p.designation}</span> : null}
          {p.in_time ? (
            <span className="tabular-nums" title={`In ${p.in_time}${out ? ` · out ${out}` : " · still in"} · worked ${p.working_display || "—"}${p.actual_display ? ` (${p.actual_display} without break)` : ""}`}>
              · {out ? `${p.in_time} → ${out}` : `In ${p.in_time}`}{" "}
              <span className={`rounded px-1 font-bold ${p.still_in ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600"}`}>{p.working_display}</span>
            </span>
          ) : null}
          {note}
        </div>
      </div>
    </div>
  );
}

/** Everyone who punched into a machine, the people active now first. The
    live punch rows lead (who is in / out, worked time, own output); photo,
    card no. and skill are filled in from the people data once it loaded. */
function mergeWorking(staffRows, known, staffLoaded) {
  if (!staffLoaded) return known || [];
  const byUid = new Map((known || []).map((w) => [String(w.uid), w]));
  return staffRows
    .map((r) => {
      const k = byUid.get(String(r.operator_id)) || {};
      return {
        ...k,
        uid: r.operator_id,
        name: k.name || r.name,
        card_no: k.card_no || r.operator_id,
        designation: k.designation || r.designation,
        in_time: r.in_time,
        out_time: r.out_time,
        still_in: !!r.still_in,
        working_display: r.working_display,
        actual_display: r.actual_display,
        pcs: r.pcs,
        pcs_by_hour: r.pcs_by_hour,
      };
    })
    .sort((x, y) => Number(y.still_in) - Number(x.still_in));
}

/** The people of one row. ``info`` = a layout station ({assigned, working});
    ``others`` = people on a machine outside the layout; ``staffRows`` = the
    live punch rows of the machine. ``live`` = the day shown is today, so a
    person is either ACTIVE (punched in) or has LEFT (signed out). */
function PeopleCell({ info, others, staffRows = [], staffLoaded = false, live = false, hasMachine = true, mh = null }) {
  const working = mergeWorking(staffRows, info ? info.working : others, staffLoaded);
  const stateOf = (w) => (live ? (w.still_in ? "active" : "left") : "worked");
  const same = info ? working.find((w) => w.is_assigned) : null;
  const rest = working.filter((w) => w !== same);
  const a = info?.assigned;
  const nobodyNow = live && hasMachine && !working.some((w) => w.still_in);
  return (
    <>
      {same ? (
        <PersonLine role="both" state={stateOf(same)} p={same} />
      ) : a ? (
        <PersonLine
          role="assigned"
          p={a}
          note={
            !a.present ? (
              <span className="font-bold text-rose-700">· not punched in today</span>
            ) : a.at_machines?.length ? (
              <span className="font-bold text-amber-700">· {live ? "now at" : "was at"} {a.at_machines.map((x) => `M${x}`).join(", ")}</span>
            ) : null
          }
        />
      ) : info ? (
        <div className="py-0.5 text-[9.5px] italic text-slate-400">No one assigned in the bulletin</div>
      ) : null}
      {rest.map((w) => (
        <PersonLine
          key={w.uid}
          role="working"
          state={stateOf(w)}
          p={w}
          note={
            info ? null : w.assigned_station != null ? (
              <span className="font-bold text-indigo-700" title={`The bulletin assigns this person to station ${w.assigned_station}: ${w.assigned_process || ""} — the skill shown is for that process`}>· assigned to St {w.assigned_station}</span>
            ) : others ? (
              <span className="text-slate-400">· not assigned in the bulletin</span>
            ) : null
          }
        />
      ))}
      {nobodyNow ? (
        working.length ? (
          <div className="whitespace-nowrap py-0.5 text-[9.5px] font-semibold text-slate-500">
            <span className="mr-1 rounded bg-slate-200 px-1 text-[8.5px] font-bold uppercase tracking-wide text-slate-700">Inactive now</span>
            everyone signed out{mh?.out_time && mh.out_time !== "—" ? ` · last out ${mh.out_time}` : ""}
          </div>
        ) : (
          <div className="whitespace-nowrap py-0.5 text-[9.5px] font-semibold text-slate-500">
            <span className="mr-1 rounded bg-slate-200 px-1 text-[8.5px] font-bold uppercase tracking-wide text-slate-700">Inactive</span>
            no one punched into this machine today
          </div>
        )
      ) : !working.length && hasMachine ? (
        <div className="text-[9.5px] italic text-slate-400">No punch on this machine that day</div>
      ) : null}
    </>
  );
}

const stationKey = (plan, slot) => `${plan.floor}-${plan.line}-${slot.slot_no ?? slot.station_no}`;

const FILTERS = [
  { id: "all", label: "All" },
  { id: "running", label: "Running" },
  { id: "slow", label: "Below target" },
  { id: "idle", label: "Idle now" },
  { id: "down", label: "Down (NPT)" },
  { id: "notstarted", label: "Not started" },
  { id: "inactive", label: "Inactive", liveOnly: true },
  { id: "defects", label: "Has defects" },
];

export default function MachineHeatmap({ D, shift, mach, staff, people, peopleLoading = false, compactDefault = false }) {
  const [filter, setFilter] = useState("all");
  const [q, setQ] = useState("");
  const [sortBy, setSortBy] = useState("station");
  const [compact, setCompact] = useState(compactDefault);
  const [showFuture, setShowFuture] = useState(false);
  const [showNoPunch, setShowNoPunch] = useState(false);
  const [drawer, setDrawer] = useState(null); // {machine, hour?}

  // only machines where someone punched today are listed; the rest stay
  // behind the "no punch" toggle (all machines remain in the data)
  const staffMap = staff?.machines || null;
  const noPunchCount = useMemo(
    () => (staffMap ? mach.machines.filter((m) => !staffMap[String(m.mid)]).length : 0),
    [mach.machines, staffMap]
  );
  const baseMachines = useMemo(
    () => (staffMap && !showNoPunch ? mach.machines.filter((m) => staffMap[String(m.mid)]) : mach.machines),
    [mach.machines, staffMap, showNoPunch]
  );

  // today a machine is INACTIVE when no one is punched into it right now:
  // everyone signed out, or nobody punched in at all
  const live = !!shift.isToday && !!staffMap;
  const isInactive = (m) => live && !(staffMap[String(m.mid)] || []).some((r) => r.still_in);

  const hours = (D.hourly || []).map((s) => ({ hour: s.hour, label: s.label }));
  const nowH = shift.nowH;
  const hourState = (h) => (!shift.isToday ? "past" : h < nowH ? "past" : h === nowH ? "now" : "future");
  const visibleHours = showFuture ? hours : hours.filter((h) => hourState(h.hour) !== "future");
  const futureCount = hours.length - hours.filter((h) => hourState(h.hour) !== "future").length;

  // the saved line layout each line is listed by (stations in line order)
  const plans = D.line_station_plans;
  const byStation = sortBy === "station" && (plans || []).some((p) => p.stations?.length);

  const { rows, items } = useMemo(() => {
    const k = q.trim().toLowerCase();
    const matches = (m) => {
      if (filter === "defects" ? !(m.defect > 0) : filter === "inactive" ? !isInactive(m) : filter !== "all" && m.status !== filter) return false;
      if (!k) return true;
      if (String(m.mid).includes(k) || (m.operator || "").toLowerCase().includes(k)) return true;
      if ((staffMap?.[String(m.mid)] || []).some((r) => (r.name || "").toLowerCase().includes(k) || String(r.operator_id || "").toLowerCase().includes(k))) return true;
      return (m.layout?.styles || []).some((r) => (r.operations || []).some((o) => (o.name || "").toLowerCase().includes(k)));
    };
    const sorters = {
      total: (a, b) => b.total - a.total,
      eff: (a, b) => (b.eff ?? -1) - (a.eff ?? -1),
      last: (a, b) => b.lastHourOut - a.lastHourOut,
      problems: (a, b) => (a.status === "running") - (b.status === "running") || b.defect - a.defect,
      machine: (a, b) => a.mid - b.mid,
      gap: (a, b) => (a.gap ?? Infinity) - (b.gap ?? Infinity),
    };
    const list = baseMachines.filter(matches).sort(sorters[sortBy] || sorters.total);
    if (!byStation) return { rows: list, items: list.map((m) => ({ kind: "machine", m })) };

    // Station order: every station of the layout is a row — with its machine
    // when one is placed there, as an empty station otherwise. Machines that
    // are not in the layout follow below.
    const byMid = new Map(mach.machines.map((m) => [m.mid, m]));
    const used = new Set();
    const out = [];
    const shown = [];
    for (const plan of plans) {
      const stations = plan.stations || [];
      if (!stations.length) continue;
      out.push({ kind: "head", plan, key: `head-${plan.floor}-${plan.line}` });
      for (const slot of stations) {
        const key = `st-${plan.floor}-${plan.line}-${slot.slot_no ?? slot.station_no}-${slot.machine_no ?? "x"}`;
        const m = slot.machine_no != null ? byMid.get(slot.machine_no) : null;
        if (m && !used.has(m.mid)) {
          used.add(m.mid);
          if (matches(m)) {
            out.push({ kind: "machine", m, slot, plan });
            shown.push(m);
          }
          continue;
        }
        const slotHit = !k || String(slot.station_no ?? "").includes(k) || (slot.operations || []).some((o) => (o.name || "").toLowerCase().includes(k));
        if (filter === "all" && slotHit) out.push({ kind: "empty", slot, plan, key, dupOf: m ? m.mid : null });
      }
    }
    const rest = list.filter((m) => !used.has(m.mid)).sort(sorters.total);
    if (rest.length) {
      out.push({ kind: "rest", count: rest.length, key: "rest" });
      for (const m of rest) {
        out.push({ kind: "machine", m });
        shown.push(m);
      }
    }
    return { rows: shown, items: out };
  }, [baseMachines, mach.machines, plans, byStation, filter, q, sortBy, staffMap, live]);

  const counts = useMemo(() => {
    const c = { all: baseMachines.length, defects: baseMachines.filter((m) => m.defect > 0).length };
    for (const f of ["running", "slow", "idle", "down", "notstarted"]) c[f] = baseMachines.filter((m) => m.status === f).length;
    // in station order every machine placed in the layout is listed, also
    // the ones nobody punched into today
    const placed = new Set();
    if (byStation) for (const p of plans || []) for (const st of p.stations || []) if (st.machine_no != null) placed.add(st.machine_no);
    const listed = new Set(baseMachines.map((m) => m.mid));
    c.inactive = mach.machines.filter((m) => (listed.has(m.mid) || placed.has(m.mid)) && isInactive(m)).length;
    return c;
  }, [baseMachines, mach.machines, plans, byStation, staffMap, live]);

  const rowH = compact ? "h-[22px]" : "h-[30px]";
  const cellText = compact ? "text-[10.5px]" : "text-[11.5px]";
  const lineRunning = (D.totals?.active_stations || 0) > 0;

  // columns of the table, for the full-width group rows
  const colCount = 2 + visibleHours.length + ((!showFuture && futureCount > 0) || showFuture ? 1 : 0) + 7;

  // people of a row: a layout station, or a machine outside the layout
  const infoFor = (item) => (item.slot && people?.stations ? people.stations[stationKey(item.plan, item.slot)] || null : null);
  const othersFor = (mid) => (people?.machines ? people.machines[String(mid)] || null : null);
  const peopleStats = useMemo(() => {
    if (!people?.stations) return null;
    const c = { manned: 0, same: 0, noSkill: 0, absent: 0 };
    for (const v of Object.values(people.stations)) {
      if (v.working?.length) {
        c.manned += 1;
        if (v.working.some((w) => w.is_assigned)) c.same += 1;
        if (v.working.some((w) => w.skill?.reason === "none")) c.noSkill += 1;
      }
      if (v.assigned && !v.assigned.present) c.absent += 1;
    }
    return c;
  }, [people]);

  const summary = D.machine_eff_summary || null;
  const manyStyles = (summary?.styles?.length || 0) > 1;

  const lineTarget = rows.reduce((a, m) => a + (m.targetSoFar || 0), 0);
  const lineGap = rows.reduce((a, m) => a + (m.gap || 0), 0);
  const hourTotals = visibleHours.map((h) => rows.reduce((a, m) => a + (Number(m.byHour[String(h.hour)]) || 0), 0));

  return (
    <Panel
      id="sec-machines"
      title="Machine Hourly Output"
      right={
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[10px] font-semibold text-slate-400">operation-level pcs (not finished garments)</span>
          <label className="flex items-center gap-1 rounded-md border border-slate-200 px-1.5 py-0.5">
            <Search className="h-3 w-3 text-slate-400" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="machine / operator / process" className="w-36 border-0 p-0 text-[11px] focus:outline-none" />
          </label>
          <select value={sortBy} onChange={(e) => setSortBy(e.target.value)} className="rounded-md border border-slate-200 px-1 py-0.5 text-[11px]">
            <option value="station">Station (line layout)</option>
            <option value="total">Total ▼</option>
            <option value="gap">Most behind target</option>
            <option value="eff">Efficiency</option>
            <option value="last">Last hour</option>
            <option value="problems">Problems first</option>
            <option value="machine">Machine no</option>
          </select>
          <button type="button" onClick={() => setCompact(!compact)} className="rounded-md border border-slate-200 px-1.5 py-0.5 text-[11px] font-semibold text-slate-600 hover:bg-slate-50">
            {compact ? "Comfort" : "Compact"}
          </button>
        </div>
      }
    >
      {/* summary filter chips + line working-hour totals */}
      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        {FILTERS.filter((f) => !f.liveOnly || live).map((f) => (
          <button
            key={f.id}
            type="button"
            onClick={() => setFilter(f.id)}
            className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold transition ${filter === f.id ? "bg-slate-800 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"}`}
          >
            {f.label} {counts[f.id] ?? 0}
          </button>
        ))}
        {noPunchCount > 0 ? (
          <button
            type="button"
            onClick={() => setShowNoPunch(!showNoPunch)}
            className={`rounded-full border border-dashed px-2.5 py-0.5 text-[11px] font-bold transition ${showNoPunch ? "border-slate-500 bg-slate-600 text-white" : "border-slate-300 bg-white text-slate-400 hover:text-slate-600"}`}
            title={showNoPunch ? "Hide machines without a punch today" : "Show machines without a punch today"}
          >
            {showNoPunch ? "Hide" : "+"} {noPunchCount} no punch
          </button>
        ) : null}
        {staff?.totals?.staff ? (
          <span className="ml-auto inline-flex flex-wrap items-center gap-x-2 rounded-lg bg-indigo-50 px-2.5 py-1 text-[11px] font-semibold text-indigo-900 ring-1 ring-indigo-100 tabular-nums">
            <span>Staff {staff.totals.staff}</span>
            {staff.totals.machines ? (
              <>
                <span className="text-indigo-300">|</span>
                <span>Active W/S {staff.totals.machines}</span>
              </>
            ) : null}
            <span className="text-indigo-300">|</span>
            <span>Working {staff.totals.working_display}</span>
            <span className="text-indigo-300">|</span>
            <span>Break {staff.totals.break_display} (1h/W-S)</span>
            <span className="text-indigo-300">|</span>
            <span className="font-bold">Man Hour {staff.totals.actual_display}</span>
          </span>
        ) : null}
      </div>

      {/* styles sewn today + whether each has a line layout to value it */}
      {summary?.styles?.length ? (
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[10.5px]">
          <span className="font-bold uppercase tracking-wide text-slate-400">{summary.styles.length > 1 ? `${summary.styles.length} styles today` : "Style today"}</span>
          {summary.styles.map((st) => {
            const body = (
              <>
                <span className="font-bold">{st.style}</span>
                <span className="tabular-nums">{fmt(st.pcs)} pcs</span>
                <span className="font-semibold">{st.has_layout ? `layout · ${st.mapped_machines}/${st.machines} machines` : "no layout saved"}</span>
              </>
            );
            const cls = `inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 ring-1 ${st.has_layout ? "bg-indigo-50 text-indigo-900 ring-indigo-100" : "bg-amber-50 text-amber-900 ring-amber-200"}`;
            const tip = st.has_layout
              ? `${st.mapped_machines} of the ${st.machines} machines that sewed this style are placed in its line layout — the others have no process SMV`
              : "Save a line layout for this style to get process SMV, target and efficiency";
            return st.obm_id ? (
              <Link key={st.style} to={`/line-layout?style=${st.obm_id}`} className={`${cls} hover:ring-indigo-300`} title={`${tip} · open the line layout`}>{body}</Link>
            ) : (
              <span key={st.style} className={cls} title={tip}>{body}</span>
            );
          })}
          {peopleStats?.manned ? (
            <>
              <span className="rounded-md bg-slate-100 px-2 py-0.5 font-semibold text-slate-700" title="Stations of the layout where the person working is the one the Operation Bulletin assigns">
                Assigned person on station <span className="font-bold tabular-nums">{peopleStats.same}/{peopleStats.manned}</span>
              </span>
              {peopleStats.noSkill ? (
                <span className="rounded-md bg-rose-50 px-2 py-0.5 font-semibold text-rose-800 ring-1 ring-rose-200" title="Stations where someone working has no skill for the process in the skill matrix">
                  ✕ Working without the skill <span className="font-bold tabular-nums">{peopleStats.noSkill}</span>
                </span>
              ) : null}
              {peopleStats.absent ? (
                <span className="rounded-md bg-amber-50 px-2 py-0.5 font-semibold text-amber-900 ring-1 ring-amber-200" title="Assigned people who have not punched into any machine today">
                  Assigned but not punched in <span className="font-bold tabular-nums">{peopleStats.absent}</span>
                </span>
              ) : null}
            </>
          ) : peopleLoading ? (
            <span className="text-slate-400">loading people &amp; skills…</span>
          ) : null}
          {summary.eff_pct != null ? (
            <span className="ml-auto rounded-md bg-slate-800 px-2 py-0.5 font-bold tabular-nums text-white" title={`Earned ${fmt(summary.earned_min)} min ÷ worked ${fmt(summary.worked_min)} min over the ${summary.machines} machines that have a layout process`}>
              Machine efficiency {summary.eff_pct}%
            </span>
          ) : null}
        </div>
      ) : null}

      <div className="overflow-auto" style={{ maxHeight: "70vh" }}>
        <table className="min-w-full border-separate border-spacing-0 text-center tabular-nums">
          <thead className="sticky top-0 z-20">
            <tr className={`${cellText} font-bold uppercase tracking-wide text-slate-500`}>
              <th className="sticky left-0 z-30 border-b border-slate-200 bg-slate-50 px-2 py-1 text-left">Station · process</th>
              <th className="border-b border-slate-200 bg-slate-50 px-2 py-1 text-left" title="Who the Operation Bulletin assigns to the process, who is working on the machine today, and whether each has the skill">Assigned / working · skill</th>
              <th className="border-b border-slate-200 bg-slate-100 px-2 py-1" title="Pieces today">Total</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1" title="Target for the time worked so far = hour target (line layout) × worked hours">Target</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1" title="Total − target so far: behind (−) or ahead (+)">Behind / ahead</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1" title="Actual efficiency = pieces × process SMV ÷ worked minutes">Eff%</th>
              {visibleHours.map((h) => (
                <th key={h.hour} className={`border-b border-slate-200 bg-slate-50 px-1 py-1 ${hourState(h.hour) === "now" ? "text-blue-700" : ""}`}>
                  {h.label}
                  {hourState(h.hour) === "now" ? <span className="ml-0.5 animate-pulse text-[8px] text-blue-600">●live</span> : null}
                </th>
              ))}
              {!showFuture && futureCount > 0 ? (
                <th className="cursor-pointer border-b border-slate-200 bg-slate-50 px-1 py-1 text-slate-400 hover:text-slate-600" onClick={() => setShowFuture(true)} title="Show future hours">
                  +{futureCount}h ▸
                </th>
              ) : null}
              {showFuture ? (
                <th className="cursor-pointer border-b border-slate-200 bg-slate-50 px-1 py-1 text-slate-400" onClick={() => setShowFuture(false)}>◂</th>
              ) : null}
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1">Trend</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1">Status</th>
              <th className="border-b border-slate-200 bg-slate-50 px-2 py-1 text-left">Action</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => {
              if (item.kind === "head") {
                const st = item.plan.stations || [];
                const empty = st.filter((x) => x.machine_no == null).length;
                return (
                  <tr key={item.key} className={cellText}>
                    <td colSpan={colCount} className="border-b border-slate-200 bg-indigo-50/70 px-2 py-1 text-left">
                      <span className="sticky left-2 inline-flex flex-wrap items-center gap-x-2 text-[10.5px] font-bold text-indigo-900">
                        <span className="uppercase tracking-wide">In line layout order</span>
                        <span>{item.plan.style}</span>
                        <span className="font-semibold tabular-nums text-indigo-700">{st.length} stations · target {Math.round(item.plan.target_per_hour)}/hr{empty ? ` · ${empty} without a machine` : ""}</span>
                      </span>
                    </td>
                  </tr>
                );
              }
              if (item.kind === "rest") {
                return (
                  <tr key={item.key} className={cellText}>
                    <td colSpan={colCount} className="border-b border-slate-200 bg-amber-50 px-2 py-1 text-left">
                      <span className="sticky left-2 inline-block text-[10.5px] font-bold uppercase tracking-wide text-amber-800">
                        Not placed in the line layout · {item.count} machine{item.count > 1 ? "s" : ""}
                      </span>
                    </td>
                  </tr>
                );
              }
              if (item.kind === "empty") {
                const slot = item.slot;
                return (
                  <tr key={item.key} className={`${rowH} ${cellText}`}>
                    <td className="sticky left-0 z-10 border-b border-slate-100 bg-slate-50 px-2 py-0.5 text-left align-middle">
                      <div className="flex items-center gap-1.5">
                        <StationBadge no={slot.station_no} />
                        {item.dupOf ? (
                          <span className="text-[10px] font-semibold text-slate-500">M{item.dupOf} — listed above</span>
                        ) : (
                          <span className="rounded bg-amber-100 px-1 text-[10px] font-bold text-amber-800">no machine</span>
                        )}
                        {slot.machine_type ? <span className="text-[9.5px] font-semibold text-slate-400">{slot.machine_type}</span> : null}
                      </div>
                      <ProcessLine row={{ ...slot, style: item.plan.style, mapped: true, pcs: 0, current: false }} showStyle={false} showStation={false} />
                    </td>
                    <td className="border-b border-slate-100 bg-slate-50/60 px-2 py-0.5 text-left align-middle">
                      <PeopleCell info={infoFor(item)} staffRows={[]} staffLoaded={!!staffMap} live={live} hasMachine={false} />
                    </td>
                    <td className="border-b border-slate-100 bg-slate-50 px-2 text-slate-300">—</td>
                    <td className="border-b border-slate-100 px-1 text-slate-500">{slot.target_per_hour ? <span className="text-[10px]">{Math.round(slot.target_per_hour)}/hr</span> : "—"}</td>
                    <td className="border-b border-slate-100 px-1 text-slate-300">—</td>
                    <td className="border-b border-slate-100 px-1 text-slate-300">—</td>
                    {visibleHours.map((h) => (
                      <td key={h.hour} className="border-b border-slate-100 bg-slate-50/60 text-slate-300">·</td>
                    ))}
                    {(!showFuture && futureCount > 0) || showFuture ? <td className="border-b border-slate-100 bg-slate-50/60" /> : null}
                    <td className="border-b border-slate-100 px-1" />
                    <td className="border-b border-slate-100 px-1">
                      <span className="whitespace-nowrap rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] font-bold text-slate-500">{item.dupOf ? "Same machine" : "No machine"}</span>
                    </td>
                    <td className="max-w-[230px] truncate border-b border-slate-100 px-2 text-left text-[10.5px] font-medium text-slate-500">
                      {item.dupOf ? "Machine is placed on two stations" : "Assign a machine in Line Layout"}
                    </td>
                  </tr>
                );
              }
              const m = item.m;
              const slot = item.slot || null;
              const staffRows = staff?.machines?.[String(m.mid)] || [];
              const mh = staff?.machine_hours?.[String(m.mid)] || null;
              // nobody punched in right now (a machine that is down stays "Down")
              const inactive = isInactive(m) && m.status !== "down";
              const pill = inactive ? { label: "Inactive", cls: "bg-slate-200 text-slate-700" } : STATUS_PILL[m.status] || STATUS_PILL.running;
              const action = !inactive
                ? m.action
                : staffRows.length
                  ? `Signed out${mh?.out_time && mh.out_time !== "—" ? ` ${mh.out_time}` : ""} · made ${fmt(m.total)} pcs while active`
                  : "No punch today → check operator";
              const info = infoFor(item);
              const others = slot ? null : othersFor(m.mid);
              const styleRows = m.layout?.styles || [];
              const fromLayout = m.targetBasis === "layout";
              // in station order the station's own process leads, then the
              // other styles this machine sewed today
              let procLines = styleRows;
              if (slot) {
                const own = styleRows.find((r) => r.mapped && sameStyle(r.style, item.plan.style));
                procLines = [
                  own || { ...slot, style: item.plan.style, mapped: true, pcs: 0, current: false },
                  ...styleRows.filter((r) => r !== own),
                ];
              }
              return (
                <tr key={m.mid} className={`${rowH} ${cellText}`}>
                  <td className="sticky left-0 z-10 border-b border-slate-100 bg-white px-2 py-0.5 text-left align-middle">
                    {/* line 1: station + machine number */}
                    <button type="button" onClick={() => setDrawer({ machine: m, info, others })} className="flex min-w-0 items-center gap-1.5 hover:text-blue-700">
                      {slot ? <StationBadge no={slot.station_no} /> : null}
                      <span className="font-bold text-slate-800">M{m.mid}</span>
                      {live ? (
                        isInactive(m) ? (
                          <span className="rounded bg-slate-200 px-1 text-[9px] font-bold uppercase tracking-wide text-slate-600" title={staffRows.length ? "Everyone signed out of this machine" : "No one punched into this machine today"}>Inactive</span>
                        ) : (
                          <span className="inline-flex items-center gap-0.5 rounded bg-emerald-50 px-1 text-[9px] font-bold uppercase tracking-wide text-emerald-700" title="Someone is punched into this machine now">
                            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />Active
                          </span>
                        )
                      ) : null}
                      <ChevronRight className="h-3 w-3 shrink-0 text-slate-300" />
                    </button>
                    {/* what the line layout has this machine sewing: process + SMV, per style */}
                    {procLines.slice(0, 2).map((row) => (
                      <ProcessLine key={row.style} row={row} showStyle={manyStyles || procLines.length > 1} showStation={!slot} />
                    ))}
                    {procLines.length > 2 ? (
                      <button type="button" onClick={() => setDrawer({ machine: m, info, others })} className="text-[9.5px] font-semibold text-blue-600 hover:underline">
                        +{procLines.length - 2} more style{procLines.length > 3 ? "s" : ""}
                      </button>
                    ) : null}
                  </td>
                  {/* who is assigned, who is working, and their skill */}
                  <td className="border-b border-slate-100 px-2 py-0.5 text-left align-middle">
                    <PeopleCell info={info} others={others} staffRows={staffRows} staffLoaded={!!staffMap} live={live} mh={mh} />
                  </td>
                  <td className="border-b border-slate-100 bg-slate-50 px-2 font-bold text-slate-800" title={`${Math.round(m.avg)} pcs/hr on average`}>{fmt(m.total)}</td>
                  <td className={`border-b border-slate-100 px-1 leading-tight ${fromLayout ? "text-slate-700" : "italic text-slate-400"}`} title={`${fromLayout ? "Hour target from the line layout" : "Line hour target — this machine is not in a saved line layout"}: ${Math.round(m.machineHourTarget)}/hr × ${m.workedHrs.toFixed(1)} h worked`}>
                    {m.targetSoFar ? fmt(Math.round(m.targetSoFar)) : "—"}
                    {m.machineHourTarget ? <div className="text-[9px] font-normal text-slate-400">{Math.round(m.machineHourTarget)}/hr</div> : null}
                  </td>
                  <td className={`border-b border-slate-100 px-1 font-bold leading-tight ${m.gap == null ? "text-slate-300" : m.gap < 0 ? "text-rose-700" : "text-emerald-700"}`} title={m.gap == null ? "No target" : `${fmt(m.total)} pcs against a target of ${fmt(Math.round(m.targetSoFar))} so far`}>
                    {m.gap == null ? "—" : `${m.gap < 0 ? "−" : "+"}${fmt(Math.abs(Math.round(m.gap)))}`}
                    {m.gap != null ? <div className="text-[9px] font-semibold">{m.gap < 0 ? "behind" : "ahead"} · {Math.round((m.total / m.targetSoFar) * 100)}%</div> : null}
                  </td>
                  <td className={`border-b border-slate-100 px-1 font-semibold ${m.eff != null ? effTone(m.eff) : "text-slate-300"}`} title={effTitle(m)}>
                    {m.eff != null ? `${m.layout?.eff_partial ? "~" : ""}${Math.round(m.eff)}` : "—"}
                  </td>
                  {visibleHours.map((h) => {
                    const v = Number(m.byHour[String(h.hour)]) || 0;
                    const st = hourState(h.hour);
                    const npt = m.nptHourBadges[h.hour];
                    const tgt = targetAt(m, h.hour);
                    return (
                      <td
                        key={h.hour}
                        onClick={() => setDrawer({ machine: m, hour: h, info, others })}
                        className={`relative cursor-pointer border-b border-slate-100 px-1 ${st === "now" ? "outline outline-1 outline-blue-400" : ""}`}
                        style={cellStyle(v, tgt, st, lineRunning)}
                        title={`M${m.mid} ${h.label}: ${v} pcs${tgt ? ` / ${Math.round(tgt)} ${fromLayout ? "layout target" : "line target"} (${Math.round((v / tgt) * 100)}%)` : ""}${npt ? ` · NPT ${npt}m` : ""}${m.operator ? ` · ${m.operator}` : ""}`}
                      >
                        {st === "future" ? "" : v || "0"}
                        {npt ? <span className="absolute right-0 top-0 text-[8px]">⏸</span> : null}
                        {mach.bottleneck[h.hour] === m.mid && st !== "future" ? <span className="absolute bottom-0 left-0 text-[8px]" title="Bottleneck this hour">▾</span> : null}
                      </td>
                    );
                  })}
                  {!showFuture && futureCount > 0 ? <td className="border-b border-slate-100 bg-slate-50/60 text-slate-300">·</td> : null}
                  {showFuture ? <td className="border-b border-slate-100" /> : null}
                  <td className="border-b border-slate-100 px-1">
                    <span className="inline-flex items-center gap-0.5">
                      <Spark values={m.spark} width={compact ? 42 : 56} height={compact ? 14 : 18} />
                      {m.trend > 0 ? <ArrowUp className="h-3 w-3 text-emerald-600" /> : m.trend < 0 ? <ArrowDown className="h-3 w-3 text-rose-600" /> : <Minus className="h-3 w-3 text-slate-300" />}
                    </span>
                  </td>
                  <td className="border-b border-slate-100 px-1">
                    <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-bold ${pill.cls}`}>{pill.label}</span>
                  </td>
                  <td className="max-w-[200px] truncate border-b border-slate-100 px-2 text-left text-[10.5px] font-medium text-slate-600" title={action}>
                    {action}
                  </td>
                </tr>
              );
            })}
          </tbody>
          <tfoot className="sticky bottom-0 z-20">
            <tr className={`${cellText} font-bold`}>
              <td className="sticky left-0 z-30 border-t-2 border-slate-300 bg-slate-100 px-2 text-left text-slate-700">LINE TOTAL</td>
              <td className="border-t-2 border-slate-300 bg-slate-100" />
              <td className="border-t-2 border-slate-300 bg-slate-200 px-2 text-slate-900">{fmt(rows.reduce((a, m) => a + m.total, 0))}</td>
              <td className="border-t-2 border-slate-300 bg-slate-100 px-1 text-slate-700" title="Sum of the targets so far of the machines listed">{lineTarget ? fmt(Math.round(lineTarget)) : "—"}</td>
              <td className={`border-t-2 border-slate-300 bg-slate-100 px-1 ${lineGap < 0 ? "text-rose-700" : "text-emerald-700"}`}>{lineTarget ? `${lineGap < 0 ? "−" : "+"}${fmt(Math.abs(Math.round(lineGap)))}` : "—"}</td>
              <td className={`border-t-2 border-slate-300 bg-slate-100 px-1 ${summary?.eff_pct != null ? effTone(summary.eff_pct) : "text-slate-300"}`} title="Earned minutes ÷ worked minutes over the machines that have a layout process">
                {summary?.eff_pct != null ? Math.round(summary.eff_pct) : "—"}
              </td>
              {visibleHours.map((h, i) => (
                <td key={h.hour} className="border-t-2 border-slate-300 bg-slate-100 px-1 text-slate-800">{hourTotals[i] || "·"}</td>
              ))}
              {!showFuture && futureCount > 0 ? <td className="border-t-2 border-slate-300 bg-slate-100" /> : null}
              {showFuture ? <td className="border-t-2 border-slate-300 bg-slate-100" /> : null}
              <td colSpan={2} className="border-t-2 border-slate-300 bg-slate-100" />
              <td className="border-t-2 border-slate-300 bg-slate-100 px-2 text-left text-[10px] font-semibold text-slate-400">▾ = bottleneck of that hour</td>
            </tr>
          </tfoot>
        </table>
      </div>

      <p className="mt-1.5 text-[10px] leading-snug text-slate-400">
        Listed in the station order of the saved line layout (<span className="font-semibold text-slate-500">St</span> = station), each with its process and SMV; machines that are not in the layout follow below.{" "}
        <span className="font-semibold text-slate-500">Assigned</span> = the person the Operation Bulletin puts on the process, <span className="font-semibold text-slate-500">Active</span> = punched into the machine now, <span className="font-semibold text-slate-500">Left</span> = signed out (in → out time, worked time and own pieces stay listed; shown once when it is the assigned person); a machine nobody is punched into is <span className="font-semibold text-slate-500">Inactive</span>; the skill badge is from the skill matrix for that process.{" "}
        <span className="font-semibold text-slate-500">Target</span> = hour target × hours worked so far; <span className="font-semibold text-slate-500">Behind / ahead</span> = total − target.{" "}
        <span className="font-semibold text-slate-500">Eff%</span> = pieces × process SMV ÷ worked minutes, with the process, SMV and hour target of each machine taken from the saved line layout of the style it sewed.
        When a line sews more than one style, each style's pieces use that style's own layout. <span className="font-semibold">~</span> = part of the pieces have no layout SMV (estimate) ·
        <span className="italic"> italic target</span> = line hour target (machine not in a layout) · <span className="inline-block h-1.5 w-1.5 rounded-full bg-blue-500 align-middle" /> = style sewn now.
      </p>

      {drawer ? <MachineDrawer drawer={drawer} D={D} onClose={() => setDrawer(null)} hours={hours} staffRows={staff?.machines?.[String(drawer.machine.mid)] || []} staffLoaded={!!staffMap} live={live} mh={staff?.machine_hours?.[String(drawer.machine.mid)] || null} /> : null}
    </Panel>
  );
}

/** Side drawer: hour details, NPT events, quality summary for one machine. */
function MachineDrawer({ drawer, D, onClose, hours, staffRows = [], staffLoaded = false, live = false, mh = null }) {
  const m = drawer.machine;
  const nptRows = (D.npt?.rows || []).filter((r) => Number(r.machin_id) === m.mid);
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/40" onClick={onClose}>
      <div className="h-full w-full max-w-sm overflow-auto bg-white p-4 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center justify-between">
          <div>
            <div className="text-lg font-bold text-slate-900">M{m.mid}</div>
            <div className="text-[12px] text-slate-500">{m.operator || "operator unknown"}{m.operation ? ` · ${m.operation}` : ""}</div>
          </div>
          <button type="button" onClick={onClose} className="rounded-lg bg-slate-100 p-1.5 text-slate-500 hover:bg-slate-200"><X className="h-4 w-4" /></button>
        </div>
        <div className="mb-3 grid grid-cols-3 gap-2 text-center">
          <div className="rounded-lg bg-slate-50 py-1.5"><div className="text-[9px] font-bold uppercase text-slate-400">Total</div><div className="text-[16px] font-bold tabular-nums">{m.total}</div></div>
          <div className="rounded-lg bg-amber-50 py-1.5"><div className="text-[9px] font-bold uppercase text-amber-600">Defect</div><div className="text-[16px] font-bold tabular-nums text-amber-700">{m.defect}</div></div>
          <div className="rounded-lg bg-violet-50 py-1.5"><div className="text-[9px] font-bold uppercase text-violet-600">NPT</div><div className="text-[16px] font-bold tabular-nums text-violet-700">{m.nptMin}m</div></div>
        </div>
        {drawer.info || drawer.others ? (
          <>
            <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-slate-500">Assigned / working · skill</div>
            <div className="mb-3 overflow-x-auto rounded-lg bg-slate-50 px-2 py-1">
              <PeopleCell info={drawer.info} others={drawer.others} staffRows={staffRows} staffLoaded={staffLoaded} live={live} mh={mh} />
            </div>
          </>
        ) : null}
        {m.gap != null ? (
          <div className={`mb-3 rounded-lg px-2.5 py-1.5 text-[12px] font-semibold ${m.gap < 0 ? "bg-rose-50 text-rose-800" : "bg-emerald-50 text-emerald-800"}`}>
            {m.gap < 0 ? "Behind" : "Ahead of"} target by {Math.abs(Math.round(m.gap))} pcs
            <span className="ml-1 font-normal opacity-80">— {m.total} made against {Math.round(m.targetSoFar)} ({Math.round(m.machineHourTarget)}/hr × {m.workedHrs.toFixed(1)} h worked)</span>
          </div>
        ) : null}
        {staffRows.length ? (
          <>
            <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-slate-500">Staff today</div>
            <ul className="mb-3 space-y-1 text-[12px]">
              {staffRows.map((s) => (
                <li key={s.operator_id} className="rounded-lg bg-slate-50 px-2.5 py-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-semibold text-slate-800">{s.name}</span>
                    <span className="flex shrink-0 items-center gap-1">
                      {s.designation && s.designation !== "—" ? (
                        <span className="rounded-full bg-rose-100 px-1.5 text-[10px] font-bold text-rose-700">{s.designation}</span>
                      ) : null}
                      {s.still_in ? (
                        <span className="rounded-full bg-emerald-100 px-1.5 text-[10px] font-bold text-emerald-700">ACTIVE</span>
                      ) : live ? (
                        <span className="rounded-full bg-slate-200 px-1.5 text-[10px] font-bold text-slate-600">LEFT</span>
                      ) : null}
                    </span>
                  </div>
                  <div className="mt-0.5 flex flex-wrap gap-x-3 text-[11px] tabular-nums text-slate-500">
                    <span>In {s.in_time}</span>
                    <span>Out {s.out_time}</span>
                    <span>Working {s.working_display}</span>
                    <span>Actual {s.actual_display}</span>
                    {s.pcs != null ? <span className="font-bold text-slate-700">{fmt(s.pcs)} pcs</span> : null}
                  </div>
                  {/* this person's own output, hour by hour */}
                  {Object.keys(s.pcs_by_hour || {}).length ? (
                    <div className="mt-1 flex flex-wrap gap-1">
                      {Object.entries(s.pcs_by_hour).map(([h, v]) => (
                        <span key={h} className="rounded bg-white px-1 text-[10px] tabular-nums text-slate-600 ring-1 ring-slate-200">
                          {hourLabel(h)} <span className="font-bold text-slate-800">{v}</span>
                        </span>
                      ))}
                    </div>
                  ) : null}
                </li>
              ))}
            </ul>
          </>
        ) : null}
        {(m.layout?.styles || []).length ? (
          <>
            <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-slate-500">Process &amp; efficiency · line layout</div>
            <ul className="mb-2 space-y-1 text-[12px]">
              {m.layout.styles.map((row) => (
                <li key={row.style} className={`rounded-lg px-2.5 py-1.5 ${row.mapped ? "bg-indigo-50/70" : "bg-amber-50"}`}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-semibold text-slate-800">{row.style}</span>
                    <span className="flex shrink-0 items-center gap-1">
                      {row.current ? <span className="rounded-full bg-blue-100 px-1.5 text-[10px] font-bold text-blue-700">NOW</span> : null}
                      <span className="text-[11px] font-bold tabular-nums text-slate-700">{row.pcs} pcs</span>
                    </span>
                  </div>
                  {row.mapped ? (
                    <>
                      {row.operations.map((o, i) => (
                        <div key={i} className="mt-0.5 flex items-center justify-between gap-2 text-[11px] text-indigo-900">
                          <span className="truncate">{o.name}</span>
                          <span className="shrink-0 tabular-nums">SMV {smv2(o.smv)}</span>
                        </div>
                      ))}
                      <div className="mt-0.5 flex flex-wrap gap-x-3 text-[11px] tabular-nums text-slate-500">
                        <span>Station {row.station_no ?? "—"}</span>
                        <span>SMV {smv2(row.smv)}</span>
                        <span>Target {Math.round(row.target_per_hour)}/hr</span>
                        <span>Earned {row.earned_min} min</span>
                      </div>
                    </>
                  ) : (
                    <div className="mt-0.5 text-[11px] italic text-amber-800">{WHY_NOT[row.reason] || "no process SMV"} — not counted in the efficiency</div>
                  )}
                </li>
              ))}
            </ul>
            <div className={`mb-3 rounded-lg px-2.5 py-1.5 text-[12px] font-semibold ${m.eff != null ? "bg-slate-800 text-white" : "bg-slate-100 text-slate-500"}`}>
              {m.eff != null ? (
                <>
                  Efficiency {m.layout.eff_partial ? "≈ " : ""}{m.eff}%
                  <span className="ml-1 font-normal opacity-80">
                    = {m.layout.earned_min} earned min ÷ {m.layout.valued_min} worked min ({m.layout.worked_basis === "punch" ? "punch" : "clock, no punch"})
                  </span>
                  {m.layout.eff_partial ? <div className="font-normal opacity-80">{m.layout.unmapped_pcs} pcs have no layout SMV — worked time is shared by pieces, so this is an estimate.</div> : null}
                </>
              ) : (
                effTitle(m)
              )}
            </div>
          </>
        ) : null}
        <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-slate-500">Hour by hour</div>
        <table className="mb-3 w-full text-[12px] tabular-nums">
          <tbody>
            {hours.map((h) => {
              const v = Number(m.byHour[String(h.hour)]) || 0;
              const sel = drawer.hour?.hour === h.hour;
              return (
                <tr key={h.hour} className={sel ? "bg-blue-50 font-bold" : ""}>
                  <td className="border-b border-slate-100 py-1 text-slate-500">{h.label}</td>
                  <td className="border-b border-slate-100 py-1 text-right font-semibold text-slate-800">{v}</td>
                  <td className="border-b border-slate-100 py-1 pl-2 text-right text-slate-400">
                    {targetAt(m, h.hour) ? `${Math.round((v / targetAt(m, h.hour)) * 100)}%` : ""}
                    {m.nptHourBadges[h.hour] ? ` · ⏸${m.nptHourBadges[h.hour]}m` : ""}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-slate-500">NPT events</div>
        {nptRows.length ? (
          <ul className="space-y-1 text-[12px]">
            {nptRows.map((r, i) => (
              <li key={i} className={`rounded-lg px-2 py-1 ${r.is_open ? "bg-rose-50 text-rose-700" : "bg-slate-50 text-slate-600"}`}>
                {r.category} · {r.start_at?.slice(0, 5)}{r.stop_at ? `–${r.stop_at.slice(0, 5)}` : " (running)"} · {r.is_open ? `${hhmm(minutesSince(r.start_at))} so far` : hhmm(r.minutes)}
                {r.reason ? ` — ${r.reason}` : ""}
              </li>
            ))}
          </ul>
        ) : (
          <div className="text-[12px] text-slate-400">No NPT today.</div>
        )}
        <div className="mt-3 rounded-lg bg-slate-50 px-2.5 py-2 text-[12px] font-semibold text-slate-700">Action: {m.action}</div>
      </div>
    </div>
  );
}
