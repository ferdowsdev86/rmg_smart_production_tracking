import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowDown, ArrowUp, ChevronRight, Minus, Search, X } from "lucide-react";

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

const FILTERS = [
  { id: "all", label: "All" },
  { id: "running", label: "Running" },
  { id: "slow", label: "Below target" },
  { id: "idle", label: "Idle now" },
  { id: "down", label: "Down (NPT)" },
  { id: "notstarted", label: "Not started" },
  { id: "defects", label: "Has defects" },
];

export default function MachineHeatmap({ D, shift, mach, staff, compactDefault = false }) {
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
      if (filter === "defects" ? !(m.defect > 0) : filter !== "all" && m.status !== filter) return false;
      if (!k) return true;
      if (String(m.mid).includes(k) || (m.operator || "").toLowerCase().includes(k)) return true;
      return (m.layout?.styles || []).some((r) => (r.operations || []).some((o) => (o.name || "").toLowerCase().includes(k)));
    };
    const sorters = {
      total: (a, b) => b.total - a.total,
      eff: (a, b) => (b.eff ?? -1) - (a.eff ?? -1),
      last: (a, b) => b.lastHourOut - a.lastHourOut,
      problems: (a, b) => (a.status === "running") - (b.status === "running") || b.defect - a.defect,
      machine: (a, b) => a.mid - b.mid,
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
  }, [baseMachines, mach.machines, plans, byStation, filter, q, sortBy]);

  const counts = useMemo(() => {
    const c = { all: baseMachines.length, defects: baseMachines.filter((m) => m.defect > 0).length };
    for (const f of ["running", "slow", "idle", "down", "notstarted"]) c[f] = baseMachines.filter((m) => m.status === f).length;
    return c;
  }, [baseMachines]);

  const rowH = compact ? "h-[22px]" : "h-[30px]";
  const cellText = compact ? "text-[10.5px]" : "text-[11.5px]";
  const lineRunning = (D.totals?.active_stations || 0) > 0;

  // columns of the table, for the full-width group rows
  const colCount = 1 + visibleHours.length + ((!showFuture && futureCount > 0) || showFuture ? 1 : 0) + 8;

  const summary = D.machine_eff_summary || null;
  const manyStyles = (summary?.styles?.length || 0) > 1;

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
        {FILTERS.map((f) => (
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
          {summary.eff_pct != null ? (
            <span className="ml-auto rounded-md bg-slate-800 px-2 py-0.5 font-bold tabular-nums text-white" title={`Earned ${fmt(summary.earned_min)} min ÷ worked ${fmt(summary.worked_min)} min over the ${summary.machines} machines that have a layout process`}>
              Machine efficiency {summary.eff_pct}%
            </span>
          ) : null}
        </div>
      ) : null}

      <div className="overflow-auto" style={{ maxHeight: "60vh" }}>
        <table className="min-w-full border-separate border-spacing-0 text-center tabular-nums">
          <thead className="sticky top-0 z-20">
            <tr className={`${cellText} font-bold uppercase tracking-wide text-slate-500`}>
              <th className="sticky left-0 z-30 border-b border-slate-200 bg-slate-50 px-2 py-1 text-left">Machine</th>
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
              <th className="border-b border-slate-200 bg-slate-100 px-2 py-1">Total</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1">Avg/hr</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1" title="SMV of the process the line layout puts on this machine (style sewn now)">SMV</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1" title="Machine hour target from the line layout (line target × the station's share of its process)">Tgt/hr</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1" title="Actual efficiency = pieces × process SMV ÷ worked minutes">Eff%</th>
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
                    {visibleHours.map((h) => (
                      <td key={h.hour} className="border-b border-slate-100 bg-slate-50/60 text-slate-300">·</td>
                    ))}
                    {(!showFuture && futureCount > 0) || showFuture ? <td className="border-b border-slate-100 bg-slate-50/60" /> : null}
                    <td className="border-b border-slate-100 bg-slate-50 px-2 text-slate-300">—</td>
                    <td className="border-b border-slate-100 px-1 text-slate-300">—</td>
                    <td className="border-b border-slate-100 px-1 text-indigo-800">{smv2(slot.smv)}</td>
                    <td className="border-b border-slate-100 px-1 text-slate-700">{slot.target_per_hour ? Math.round(slot.target_per_hour) : "—"}</td>
                    <td className="border-b border-slate-100 px-1 text-slate-300">—</td>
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
              const pill = STATUS_PILL[m.status] || STATUS_PILL.running;
              const staffRows = staff?.machines?.[String(m.mid)] || [];
              const mh = staff?.machine_hours?.[String(m.mid)] || null;
              const inTime = mh?.in_time || staffRows[0]?.in_time;
              const workDisplay = mh?.working_display || staffRows[0]?.working_display;
              const stillIn = mh ? mh.still_in : staffRows.some((s) => s.still_in);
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
                    {/* line 1: machine number + in-time + working hours */}
                    <button type="button" onClick={() => setDrawer({ machine: m })} className="flex min-w-0 items-center gap-1.5 hover:text-blue-700">
                      {slot ? <StationBadge no={slot.station_no} /> : null}
                      <span className="font-bold text-slate-800">M{m.mid}</span>
                      <ChevronRight className="h-3 w-3 shrink-0 text-slate-300" />
                      {inTime ? (
                        <span className="flex items-center gap-1 whitespace-nowrap text-[9.5px] text-slate-500">
                          <span className="tabular-nums">{inTime}</span>
                          {workDisplay ? (
                            <span className={`rounded px-1 font-bold tabular-nums ${stillIn ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600"}`}>{workDisplay}</span>
                          ) : null}
                        </span>
                      ) : null}
                      {m.operator && !staffRows.length && !inTime ? <span className="max-w-[110px] truncate text-[10px] text-slate-400">{m.operator}</span> : null}
                    </button>
                    {/* line 2+: operator name + designation */}
                    {staffRows.map((s) => (
                      <div key={s.operator_id} className="flex items-center gap-1 whitespace-nowrap text-[9.5px] leading-tight text-slate-500" title={`${s.name} · ${s.designation || "—"} · IN ${s.in_time} · OUT ${s.out_time} · ${s.working_display} (actual ${s.actual_display})`}>
                        <span className="max-w-[120px] truncate font-semibold text-slate-600">{s.name}</span>
                        {s.designation && s.designation !== "—" ? (
                          <span className="max-w-[110px] truncate rounded bg-rose-50 px-1 font-semibold text-rose-700" title={s.designation}>{s.designation}</span>
                        ) : null}
                      </div>
                    ))}
                    {/* what the line layout has this machine sewing: process + SMV, per style */}
                    {procLines.slice(0, 2).map((row) => (
                      <ProcessLine key={row.style} row={row} showStyle={manyStyles || procLines.length > 1} showStation={!slot} />
                    ))}
                    {procLines.length > 2 ? (
                      <button type="button" onClick={() => setDrawer({ machine: m })} className="text-[9.5px] font-semibold text-blue-600 hover:underline">
                        +{procLines.length - 2} more style{procLines.length > 3 ? "s" : ""}
                      </button>
                    ) : null}
                  </td>
                  {visibleHours.map((h) => {
                    const v = Number(m.byHour[String(h.hour)]) || 0;
                    const st = hourState(h.hour);
                    const npt = m.nptHourBadges[h.hour];
                    const tgt = targetAt(m, h.hour);
                    return (
                      <td
                        key={h.hour}
                        onClick={() => setDrawer({ machine: m, hour: h })}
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
                  <td className="border-b border-slate-100 bg-slate-50 px-2 font-bold text-slate-800">{fmt(m.total)}</td>
                  <td className="border-b border-slate-100 px-1 text-slate-600">{Math.round(m.avg)}</td>
                  <td className="border-b border-slate-100 px-1 text-indigo-800" title={m.layout?.smv ? `Process SMV from the line layout${styleRows.filter((r) => r.mapped).length > 1 ? " (style sewn now — open the machine for every style)" : ""}` : "No process SMV — machine is not in a saved line layout"}>
                    {m.layout?.smv ? smv2(m.layout.smv) : <span className="text-slate-300">—</span>}
                  </td>
                  <td className={`border-b border-slate-100 px-1 ${fromLayout ? "text-slate-700" : "italic text-slate-400"}`} title={fromLayout ? "Hour target of this machine from the line layout" : "Line hour target — this machine is not in a saved line layout"}>
                    {m.machineHourTarget ? Math.round(m.machineHourTarget) : "—"}
                  </td>
                  <td className={`border-b border-slate-100 px-1 font-semibold ${m.eff != null ? effTone(m.eff) : "text-slate-300"}`} title={effTitle(m)}>
                    {m.eff != null ? `${m.layout?.eff_partial ? "~" : ""}${Math.round(m.eff)}` : "—"}
                  </td>
                  <td className="border-b border-slate-100 px-1">
                    <span className="inline-flex items-center gap-0.5">
                      <Spark values={m.spark} width={compact ? 42 : 56} height={compact ? 14 : 18} />
                      {m.trend > 0 ? <ArrowUp className="h-3 w-3 text-emerald-600" /> : m.trend < 0 ? <ArrowDown className="h-3 w-3 text-rose-600" /> : <Minus className="h-3 w-3 text-slate-300" />}
                    </span>
                  </td>
                  <td className="border-b border-slate-100 px-1">
                    <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-bold ${pill.cls}`}>{pill.label}</span>
                  </td>
                  <td className="max-w-[230px] truncate border-b border-slate-100 px-2 text-left text-[10.5px] font-medium text-slate-600" title={m.action}>
                    {m.action}
                  </td>
                </tr>
              );
            })}
          </tbody>
          <tfoot className="sticky bottom-0 z-20">
            <tr className={`${cellText} font-bold`}>
              <td className="sticky left-0 z-30 border-t-2 border-slate-300 bg-slate-100 px-2 text-left text-slate-700">LINE TOTAL</td>
              {visibleHours.map((h, i) => (
                <td key={h.hour} className="border-t-2 border-slate-300 bg-slate-100 px-1 text-slate-800">{hourTotals[i] || "·"}</td>
              ))}
              {!showFuture && futureCount > 0 ? <td className="border-t-2 border-slate-300 bg-slate-100" /> : null}
              {showFuture ? <td className="border-t-2 border-slate-300 bg-slate-100" /> : null}
              <td className="border-t-2 border-slate-300 bg-slate-200 px-2 text-slate-900">{fmt(rows.reduce((a, m) => a + m.total, 0))}</td>
              <td colSpan={3} className="border-t-2 border-slate-300 bg-slate-100" />
              <td className={`border-t-2 border-slate-300 bg-slate-100 px-1 ${summary?.eff_pct != null ? effTone(summary.eff_pct) : "text-slate-300"}`} title="Earned minutes ÷ worked minutes over the machines that have a layout process">
                {summary?.eff_pct != null ? Math.round(summary.eff_pct) : "—"}
              </td>
              <td colSpan={2} className="border-t-2 border-slate-300 bg-slate-100" />
              <td className="border-t-2 border-slate-300 bg-slate-100 px-2 text-left text-[10px] font-semibold text-slate-400">▾ = bottleneck of that hour</td>
            </tr>
          </tfoot>
        </table>
      </div>

      <p className="mt-1.5 text-[10px] leading-snug text-slate-400">
        Listed in the station order of the saved line layout (<span className="font-semibold text-slate-500">St</span> = station), each with its process and SMV; machines that are not in the layout follow below.{" "}
        <span className="font-semibold text-slate-500">Eff%</span> = pieces × process SMV ÷ worked minutes, with the process, SMV and hour target of each machine taken from the saved line layout of the style it sewed.
        When a line sews more than one style, each style's pieces use that style's own layout. <span className="font-semibold">~</span> = part of the pieces have no layout SMV (estimate) ·
        <span className="italic"> italic target</span> = line hour target (machine not in a layout) · <span className="inline-block h-1.5 w-1.5 rounded-full bg-blue-500 align-middle" /> = style sewn now.
      </p>

      {drawer ? <MachineDrawer drawer={drawer} D={D} onClose={() => setDrawer(null)} hours={hours} staffRows={staff?.machines?.[String(drawer.machine.mid)] || []} /> : null}
    </Panel>
  );
}

/** Side drawer: hour details, NPT events, quality summary for one machine. */
function MachineDrawer({ drawer, D, onClose, hours, staffRows = [] }) {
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
                      {s.still_in ? <span className="rounded-full bg-emerald-100 px-1.5 text-[10px] font-bold text-emerald-700">IN</span> : null}
                    </span>
                  </div>
                  <div className="mt-0.5 flex flex-wrap gap-x-3 text-[11px] tabular-nums text-slate-500">
                    <span>In {s.in_time}</span>
                    <span>Out {s.out_time}</span>
                    <span>Working {s.working_display}</span>
                    <span>Actual {s.actual_display}</span>
                  </div>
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
