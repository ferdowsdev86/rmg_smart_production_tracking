import { hourEfficiency } from "./hourlyMetrics";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowDown, ArrowUp, Check, ChevronDown, ClipboardCheck, ExternalLink, Fingerprint, Search, X } from "lucide-react";

import { resolveHrPhotoUrl } from "../../lib/hrPhoto";
import { DASH } from "./config";
import { hhmm, minutesSince, sameStyle, stationStyles, stationView, styleLabel } from "./derive";
import { Panel, STATUS_PILL, fmt } from "./ui";

/* cell background by % of this machine's hourly target */
function cellStyle(v, target, state, lineRunning) {
  if (state === "future") return { background: "#f8fafc", color: "#cbd5e1" };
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

/* an hour in which the machine made pieces of another style only */
const OTHER_STYLE_CELL = { background: "#f1f5f9", color: "#94a3b8" };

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
    return `Cannot be valued: ${WHY_NOT[s?.reason] || "no process SMV"}${s ? ` (${styleLabel(s)})` : ""}`;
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
    ? `${styleLabel(row)} · station ${row.station_no ?? "—"} · ${ops.map((o) => `${o.name} (SMV ${smv2(o.smv)})`).join(" + ")} · target ${Math.round(row.target_per_hour)}/hr${row.pcs ? ` · ${row.pcs} pcs` : ""}`
    : `${styleLabel(row)} · ${row.pcs} pcs · ${WHY_NOT[row.reason] || ""}`;
  const dot = row.current ? <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-blue-500" title="Sewing this style now" /> : <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-slate-200" />;
  const nameW = showStyle ? "max-w-[130px] md:max-w-[150px]" : "min-w-0";
  if (!row.mapped) {
    return (
      <div className="flex items-center gap-1 whitespace-nowrap text-[10px] leading-tight" title={title}>
        {dot}
        {showStyle ? <span className="hidden max-w-[104px] truncate font-semibold text-slate-500 md:inline">{styleLabel(row)}</span> : null}
        <span className="max-w-[190px] truncate italic text-amber-700">{row.reason === "no_layout" ? "no layout saved" : "not in line layout"}</span>
        {showStyle && row.pcs ? <span className="hidden tabular-nums text-slate-400 md:inline">{row.pcs} pcs</span> : null}
      </div>
    );
  }
  return (
    <div title={title}>
      {(ops.length ? ops : [{ name: "—", smv: row.smv }]).map((o, i) => (
        <div key={i} className="flex min-w-0 items-center gap-1 whitespace-nowrap text-[10.5px] leading-tight">
          {i === 0 ? dot : <span className="h-1.5 w-1.5 shrink-0" />}
          {i === 0 && showStyle ? <span className="hidden max-w-[104px] truncate font-semibold text-slate-500 md:inline">{styleLabel(row)}</span> : null}
          {i === 0 && showStation && row.station_no != null ? <span className="font-bold tabular-nums text-slate-500">St {row.station_no}</span> : null}
          <span className={`truncate font-semibold text-indigo-800 ${nameW}`}>{o.name || "—"}</span>
          <span className="shrink-0 rounded bg-indigo-50 px-1 font-bold tabular-nums text-indigo-700">SMV {smv2(o.smv)}</span>
          {i === 0 && showStyle && row.pcs ? <span className="hidden tabular-nums text-slate-400 md:inline">{row.pcs} pcs</span> : null}
        </div>
      ))}
    </div>
  );
}

/** A station's process on the station line itself — the roomy table. */
function ProcessInline({ row }) {
  const o = (row.operations || [])[0] || { name: "—", smv: row.smv };
  return (
    <span
      className="flex min-w-0 flex-1 items-center gap-1 whitespace-nowrap text-[10.5px] leading-tight"
      title={`${o.name || "—"} · SMV ${smv2(o.smv)}${row.target_per_hour ? ` · target ${Math.round(row.target_per_hour)}/hr` : ""}${row.pcs ? ` · ${row.pcs} pcs` : ""}`}
    >
      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${row.current ? "bg-blue-500" : "bg-slate-200"}`} title={row.current ? "Sewing this style now" : undefined} />
      <span className="min-w-0 truncate font-semibold text-indigo-800">{o.name || "—"}</span>
      <span className="shrink-0 rounded bg-indigo-50 px-1 font-bold tabular-nums text-indigo-700">SMV {smv2(o.smv)}</span>
    </span>
  );
}

function StationBadge({ no }) {
  return (
    <span className="shrink-0 rounded bg-slate-800 px-1 text-[10px] font-bold tabular-nums text-white" title="Station in the line layout">
      St {no ?? "—"}
    </span>
  );
}

/* One figure of the head: what it is, the number, and what it counts. */
function Stat({ label, value, sub, title, strong = false, dark = false }) {
  return (
    <div className={`min-w-[112px] flex-1 px-3 py-1.5 ${dark ? "bg-slate-800" : "bg-white"}`} title={title}>
      <div className={`text-[9.5px] font-bold uppercase tracking-wide ${dark ? "text-slate-300" : "text-slate-500"}`}>{label}</div>
      <div className={`text-[16px] leading-tight tabular-nums ${dark ? "font-bold text-white" : strong ? "font-extrabold text-slate-900" : "font-bold text-slate-800"}`}>{value}</div>
      {sub ? <div className={`truncate text-[10px] font-medium ${dark ? "text-slate-400" : "text-slate-500"}`}>{sub}</div> : null}
    </div>
  );
}

/* The count on a style card: the machines that are on the style right now. */
function NowCount({ n, live, on }) {
  return (
    <span className={`flex shrink-0 flex-col items-center rounded-md px-1.5 py-0.5 leading-none ${on ? "bg-white/15" : "bg-slate-100"}`}>
      <span className={`text-[15px] font-extrabold tabular-nums ${on ? "text-white" : "text-slate-900"}`}>{n}</span>
      <span className={`mt-0.5 text-[8.5px] font-bold uppercase tracking-wide ${on ? "text-white/80" : "text-slate-500"}`}>{live ? "now" : "m/c"}</span>
    </span>
  );
}

/* One band of the head: its name at the left, its chips beside it. */
function HeadRow({ label, hint, children }) {
  return (
    <div className="flex flex-col gap-1 border-t border-slate-200 bg-slate-50/70 px-2.5 py-1.5 sm:flex-row sm:items-center sm:gap-2.5">
      <div className="shrink-0 leading-tight sm:w-[116px]">
        <div className="text-[10px] font-bold uppercase tracking-wide text-slate-600">{label}</div>
        {hint ? <div className="hidden text-[9.5px] font-medium text-slate-400 sm:block">{hint}</div> : null}
      </div>
      <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">{children}</div>
    </div>
  );
}

/* A machine's numbers over everything it sewed — the machine lists. */
function machineNumbers(m) {
  return {
    processRows: m.layout?.styles,
    pcs: m.total,
    byHour: m.byHour,
    hourTarget: m.machineHourTarget,
    targetAt: (hour) => targetAt(m, hour),
    fromLayout: m.targetBasis === "layout",
    workedHrs: m.workedHrs,
    targetSoFar: m.targetSoFar,
    gap: m.gap,
    eff: m.eff,
    approx: !!m.layout?.eff_partial,
    effTitle: effTitle(m),
    trend: m.trend,
    mixed: false,
    otherPcs: 0,
    others: [],
  };
}

/* A machine's numbers for the style(s) the station view shows: only the
   pieces of that style, against the hour target its layout gives the station
   (the line hour target for a machine outside the layout). A machine that
   also sewed another style shares its worked time between them by pieces. */
function styleNumbers(m, styles, slot, lineTarget) {
  const all = m.layout?.styles || [];
  const mine = all.filter((r) => styles.some((st) => sameStyle(r.style, st)));
  const sum = (rows) => rows.reduce((a, r) => a + (Number(r.pcs) || 0), 0);
  const pcs = sum(mine);
  const allPcs = sum(all);
  const byHour = {};
  for (const r of mine) for (const [h, v] of Object.entries(r.by_hour || {})) byHour[h] = (byHour[h] || 0) + (Number(v) || 0);
  const own = mine.find((r) => r.mapped) || null;
  const layoutTarget = Number(own?.target_per_hour) || Number(slot?.target_per_hour) || 0;
  const hourTarget = layoutTarget || lineTarget || 0;
  const share = allPcs > 0 ? pcs / allPcs : 1;
  const workedHrs = (m.workedHrs || 0) * share;
  const targetSoFar = hourTarget > 0 && workedHrs > 0 ? hourTarget * workedHrs : 0;
  const earned = mine.reduce((a, r) => a + (r.mapped ? Number(r.earned_min) || 0 : 0), 0);
  const workedMin = (Number(m.layout?.worked_min) || 0) * share;
  const eff = own && pcs > 0 && workedMin > 0 ? Math.round((earned / workedMin) * 1000) / 10 : null;
  const mixed = allPcs > pcs;
  const basis = m.layout?.worked_basis === "punch" ? "punch" : "clock, no punch";
  return {
    processRows: mine,
    pcs,
    byHour,
    hourTarget,
    targetAt: () => hourTarget,
    fromLayout: layoutTarget > 0,
    workedHrs,
    targetSoFar,
    gap: targetSoFar > 0 ? pcs - targetSoFar : null,
    eff,
    earned,
    workedMin,
    approx: mixed && eff != null,
    effTitle:
      eff != null
        ? `Earned ${Math.round(earned)} min (pcs × process SMV) ÷ worked ${Math.round(workedMin)} min (${basis}) = ${eff}%${mixed ? " · the machine also sewed another style — its worked time is shared by pieces (estimate)" : ""}`
        : !pcs
          ? "No pieces of this style"
          : `Cannot be valued: ${WHY_NOT[mine[0]?.reason] || "no process SMV"}`,
    trend: mixed ? 0 : m.trend,
    mixed,
    otherPcs: allPcs - pcs,
    others: all.filter((r) => !mine.includes(r) && r.pcs > 0),
  };
}

/* ---------- people: who is assigned, who is working, do they have the skill ---------- */

function Avatar({ url, name, size = 24, dot = null }) {
  const [bad, setBad] = useState(false);
  const src = bad ? null : resolveHrPhotoUrl(url);
  const box = { width: size, height: size };
  return (
    <span className="relative shrink-0" style={box}>
      {src ? (
        <img src={src} alt="" loading="lazy" onError={() => setBad(true)} style={box} className="rounded-full object-cover ring-1 ring-slate-200" />
      ) : (
        <span style={box} className="grid place-items-center rounded-full bg-slate-200 text-[10px] font-bold text-slate-600">{(name || "?").trim().charAt(0)}</span>
      )}
      {/* presence: green = on the machine now, grey = signed out */}
      {dot ? <span className={`absolute -bottom-0.5 -right-0.5 rounded-full ring-white ${size < 18 ? "h-1.5 w-1.5 ring-1" : "h-2 w-2 ring-2"} ${dot === "active" ? "bg-emerald-500" : "bg-slate-400"}`} /> : null}
    </span>
  );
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

const SKILL_SHORT = { top: "Top skill", has: "Skilled", similar: "Similar", none: "No skill", ungraded: "Ungraded" };

/** Does this person have the skill for the station's process? */
function SkillBadge({ skill, short = false, bare = false }) {
  if (!skill) return null;
  const showEff = !bare && skill.efficiency != null && skill.reason !== "none" && skill.reason !== "ungraded";
  // short = icon and % only, bare = the icon alone (the words are in the tooltip)
  const words = short || bare ? "" : ` ${SKILL_SHORT[skill.reason] || skill.label}`;
  return (
    <span className={`shrink-0 whitespace-nowrap rounded px-1 text-[9px] font-bold ring-1 ${SKILL_TONE[skill.level] || "bg-slate-100 text-slate-500 ring-slate-200"}`} title={`${SKILL_SHORT[skill.reason] || skill.label} — ${skillTitle(skill)}`}>
      {SKILL_ICON[skill.reason] || "?"}
      {words || showEff ? <span className="hidden md:inline">{words}{showEff ? ` ${skill.efficiency}%` : ""}</span> : null}
    </span>
  );
}

/* The two kinds of people on a station, kept apart under their own heading:
   who the Operation Bulletin ASSIGNS to the process, and who PUNCHED into the
   machine that day. One person who is both is shown once. */
const GROUP = {
  assigned: {
    label: "Assigned",
    sub: "bulletin",
    tone: "text-indigo-700",
    rail: "border-indigo-300",
    tip: "The person the Operation Bulletin assigns to this process",
  },
  punched: {
    label: "Machine punch",
    tone: "text-emerald-700",
    rail: "border-emerald-300",
    tip: "Everyone who punched into this machine that day",
  },
  both: {
    label: "Assigned",
    sub: "punched in here",
    tone: "text-indigo-700",
    rail: "border-indigo-300",
    tip: "The person the Operation Bulletin assigns to this process punched into this machine",
  },
};
const GROUP_ICONS = { assigned: [ClipboardCheck], punched: [Fingerprint], both: [ClipboardCheck, Fingerprint] };

/** The icon(s) of a group: clipboard = assigned in the bulletin, fingerprint =
    punched into the machine. */
function GroupIcons({ kind, className = "h-3 w-3" }) {
  return GROUP_ICONS[kind].map((Icon, i) => (
    <Icon key={i} className={`${className} shrink-0 ${Icon === Fingerprint ? "text-emerald-600" : "text-indigo-600"}`} aria-hidden="true" />
  ));
}

/** A headed group of people. In the dense table the heading is dropped and
    each person carries the group's icon instead. */
function PeopleGroup({ kind, count = 0, extra = null, compact = false, className = "[&+&]:mt-1", children }) {
  const g = GROUP[kind];
  return (
    <div className={`min-w-0 border-l-2 pl-1.5 ${g.rail} ${className}`} data-group={kind}>
      {compact ? null : (
        <div className={`flex items-center gap-1 whitespace-nowrap text-[9px] font-bold uppercase leading-[14px] tracking-wide ${g.tone}`} title={g.tip}>
          <GroupIcons kind={kind} />
          <span className="shrink-0">{g.label}</span>
          {g.sub ? <span className="truncate font-semibold normal-case tracking-normal opacity-70">· {g.sub}</span> : null}
          {count > 1 ? <span className="rounded-full bg-emerald-100 px-1 text-[8px] leading-[11px] text-emerald-800">{count}</span> : null}
          {extra}
        </div>
      )}
      {children}
    </div>
  );
}

/* someone who punched into the machine: are they on it right now? */
const STATE = {
  active: ["Active", "bg-emerald-100 text-emerald-900 ring-emerald-300", "Punched in — working on this machine now"],
  left: ["Left", "bg-slate-200 text-slate-700 ring-slate-300", "Signed out of this machine"],
};

const hourLabel = (h) => `${String(h).padStart(2, "0")}–${String(Number(h) + 1).padStart(2, "0")}`;
const pcsHistory = (byHour) =>
  Object.entries(byHour || {})
    .map(([h, v]) => `${hourLabel(h)}: ${v}`)
    .join(" · ");

/** One person, two short lines: (state,) name, skill, own pieces · card no.,
    in → out time and worked time. ``kind`` is the group the person stands in;
    the dense table has no group headings, so there the line starts with the
    group's icon. */
function PersonLine({ kind, state, p, note, compact = false, dense = false, plain = false, trail = null, tail = null }) {
  const st = STATE[state];
  const out = p.out_time && p.out_time !== "—" ? p.out_time : null;
  const pcs =
    p.pcs != null ? (
      <span className="hidden shrink-0 rounded bg-slate-800 px-1 text-[9px] font-bold tabular-nums text-white md:inline" title={p.pcs ? `Own output on this machine · ${pcsHistory(p.pcs_by_hour)}` : "No bundle scanned by this person on this machine"}>
        {fmt(p.pcs)} pcs
      </span>
    ) : null;
  // card no. · in / out time · worked time · note. The dense cell has one
  // short line for it: someone who left shows the out time only (the in
  // time is in the tooltip).
  const facts = (
    <>
      {p.card_no ? <span className="font-semibold tabular-nums text-slate-600" title="Card / employee ID">{p.card_no}</span> : null}{" "}
      {p.in_time ? (
        <span className="tabular-nums" title={`In ${p.in_time}${out ? ` · out ${out}` : " · still in"} · worked ${p.working_display || "—"}${p.actual_display ? ` (${p.actual_display} without break)` : ""}`}>
          · {out ? (dense ? `out ${out}` : `${p.in_time} → ${out}`) : `In ${p.in_time}`} · <span className={`font-bold ${p.still_in ? "text-emerald-700" : "text-slate-600"}`}>{p.working_display}</span>
        </span>
      ) : null}{" "}
      {note}
    </>
  );
  return (
    <div className={`flex items-center gap-1.5 py-[1px] ${state === "left" ? "opacity-75" : ""}`}>
      <Avatar url={p.photo_url} name={p.name} size={compact ? 18 : 24} dot={state === "active" ? "active" : state === "left" ? "left" : null} />
      <div className="min-w-0 flex-1 text-[10px] leading-tight">
        <div className="flex items-center gap-1 whitespace-nowrap">
          {compact && !plain ? <span className="flex items-center gap-px" title={GROUP[kind].tip}><GroupIcons kind={kind} /></span> : null}
          {st ? <span className={`shrink-0 rounded px-1 text-[8px] font-bold uppercase tracking-wide ring-1 ${st[1]}`} title={st[2]}>{st[0]}</span> : null}
          <span className="min-w-0 flex-1 truncate text-[11px] font-bold text-slate-900" title={`${p.name}${p.designation && p.designation !== "—" ? ` · ${p.designation}` : ""}`}>{p.name}</span>
          <SkillBadge skill={p.skill} short={dense} />
          {trail}
          {compact ? tail : null}
          {dense && !compact ? null : pcs}
        </div>
        {compact ? null : dense ? (
          <div className="hidden items-center gap-1 text-slate-600 md:flex">
            <div className="min-w-0 flex-1 truncate">{facts}</div>
            {tail}
            {pcs}
          </div>
        ) : (
          <div className="hidden flex-wrap items-center gap-x-1 whitespace-nowrap text-slate-600 md:flex">{facts}</div>
        )}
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

/** The people of one row, in two headed groups: ASSIGNED (the bulletin's
    person for the process) and MACHINE PUNCH (everyone who punched into the
    machine that day). The assigned person who punched in here is shown once,
    under "Assigned · punched in here".
    ``info`` = a layout station ({assigned, working}); ``others`` = people on a
    machine outside the layout; ``staffRows`` = the live punch rows of the
    machine. ``live`` = the day shown is today, so a person is either ACTIVE
    (punched in) or has LEFT (signed out). */
function PeopleCell({ info, others, staffRows = [], staffLoaded = false, live = false, hasMachine = true, compact = false }) {
  const working = mergeWorking(staffRows, info ? info.working : others, staffLoaded);
  const stateOf = (w) => (live ? (w.still_in ? "active" : "left") : null);
  const same = info ? working.find((w) => w.is_assigned) : null;
  const rest = working.filter((w) => w !== same);
  const a = info?.assigned;
  const empty = "text-[9.5px] italic leading-tight text-slate-400";
  return (
    <>
      {same ? (
        <PeopleGroup kind="both" compact={compact}>
          <PersonLine kind="both" state={stateOf(same)} p={same} compact={compact} />
        </PeopleGroup>
      ) : info ? (
        <PeopleGroup kind="assigned" compact={compact}>
          {a ? (
            <PersonLine
              kind="assigned"
              p={a}
              compact={compact}
              note={
                !a.present ? (
                  <span className="font-bold text-rose-700">· not punched in today</span>
                ) : a.at_machines?.length ? (
                  <span className="font-bold text-amber-700">· {live ? "now at" : "was at"} {a.at_machines.map((x) => `M${x}`).join(", ")}</span>
                ) : null
              }
            />
          ) : (
            <div className={empty}>No one assigned in the bulletin</div>
          )}
        </PeopleGroup>
      ) : null}
      {rest.length || (hasMachine && !same) ? (
        <PeopleGroup kind="punched" count={rest.length} compact={compact}>
          {rest.map((w) => (
            <PersonLine
              key={w.uid}
              kind="punched"
              state={stateOf(w)}
              p={w}
              compact={compact}
              note={
                info ? null : w.assigned_station != null ? (
                  <span className="font-bold text-indigo-700" title={`The bulletin assigns this person to station ${w.assigned_station}: ${w.assigned_process || ""} — the skill shown is for that process`}>· assigned to St {w.assigned_station}</span>
                ) : others ? (
                  <span className="text-slate-400">· not in the bulletin</span>
                ) : null
              }
            />
          ))}
          {rest.length ? null : <div className={empty}>{live ? "No one punched into this machine today" : "No punch on this machine that day"}</div>}
        </PeopleGroup>
      ) : null}
    </>
  );
}

const NAME_PREFIX = /^(mst|md|mrs|mr|miss|most|mosammat|sree|sri)\.?$/i;
/** The word a person is called by: "MST. MITU AKTER" → "MITU". */
const shortName = (name) => {
  const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
  return parts.find((x) => !NAME_PREFIX.test(x)) || parts[0] || "?";
};

/** Someone else who punched into the machine, as a small face and a name
    (``bare`` = the face alone, ringed red when they have no skill). */
function MiniPerson({ w, state, bare = false }) {
  const noSkill = w.skill?.reason === "none";
  const tip = [
    w.name,
    state === "active" ? "active now" : state === "left" ? "signed out" : null,
    w.pcs != null ? `${fmt(w.pcs)} pcs` : null,
    w.in_time ? `in ${w.in_time}${w.out_time && w.out_time !== "—" ? ` → ${w.out_time}` : ""}` : null,
    w.working_display ? `worked ${w.working_display}` : null,
    w.skill ? SKILL_SHORT[w.skill.reason] || w.skill.label : null,
  ].filter(Boolean).join(" · ");
  return (
    <span className={`flex min-w-0 items-center gap-0.5 ${state === "left" ? "opacity-70" : ""}`} title={tip}>
      <span className={`flex shrink-0 rounded-full ${bare && noSkill ? "ring-2 ring-rose-400" : ""}`}>
        <Avatar url={w.photo_url} name={w.name} size={14} dot={state} />
      </span>
      {bare ? null : (
        <span className={`max-w-[46px] truncate text-[9px] font-bold normal-case tracking-normal ${noSkill ? "text-rose-700" : "text-slate-600"}`}>
          {shortName(w.name)}{noSkill ? " ✕" : ""}
        </span>
      )}
    </span>
  );
}

/** The bulletin's person of a station on one short line, for the narrow
    cell: "✓ Same person" when they lead the machine, else a small face, the
    name they are called by, their skill and where they are instead.
    ``bare`` = icons and face only (the Compact table). */
function AssignedTag({ a, same, sameLeads, live, state, bare = false, className = "ml-auto" }) {
  const icon = <ClipboardCheck className="h-3 w-3 shrink-0 text-indigo-600" aria-hidden="true" />;
  const base = `${className} flex min-w-0 items-center gap-1 whitespace-nowrap text-[9px] font-bold normal-case leading-[14px] tracking-normal`;
  if (sameLeads) {
    return (
      <span className={`${base} text-emerald-700`} data-assigned="same" title={`Assigned: ${same.name} — the person the Operation Bulletin assigns to this process — is the one punched into the machine`}>
        {icon}
        <Check className="h-3 w-3 shrink-0" aria-hidden="true" />
        {bare ? null : <span className="truncate">Same person</span>}
      </span>
    );
  }
  const p = same || a;
  if (!p) {
    return (
      <span className={`${base} font-semibold italic text-slate-400`} data-assigned="none" title="No one is assigned to this process in the Operation Bulletin">
        {icon}
        {bare ? "—" : <span className="truncate">not assigned</span>}
      </span>
    );
  }
  // where the assigned person is, when not leading this machine
  const at = !same && p.present ? (p.at_machines || []).map((x) => `M${x}`) : [];
  const absent = !same && !p.present;
  const where = same ? null : absent ? "no punch" : at.length ? `${live ? "at" : "was at"} ${at[0]}${at.length > 1 ? ` +${at.length - 1}` : ""}` : null;
  const tip = [
    `Assigned in the bulletin: ${p.name}`,
    p.card_no,
    p.skill ? SKILL_SHORT[p.skill.reason] || p.skill.label : null,
    same ? "also punched into this machine" : absent ? (live ? "has not punched into any machine today" : "no punch that day") : at.length ? `${live ? "is" : "was"} punched into ${at.join(", ")}, not this station` : null,
  ].filter(Boolean).join(" · ");
  const ring = absent ? "ring-2 ring-rose-400" : at.length ? "ring-2 ring-amber-400" : "";
  return (
    <span className={`${base} text-slate-700`} data-assigned={same ? "here" : absent ? "absent" : at.length ? "elsewhere" : "listed"} title={tip}>
      {icon}
      <span className={`flex shrink-0 rounded-full ${ring}`}>
        <Avatar url={p.photo_url} name={p.name} size={bare ? 12 : 14} dot={same ? state : null} />
      </span>
      {bare ? null : <span className="min-w-0 truncate">{shortName(p.name)}</span>}
      {bare ? null : <SkillBadge skill={p.skill} bare />}
      {bare || !where ? null : <span className={`shrink-0 ${absent ? "text-rose-700" : "text-amber-700"}`}>· {where}</span>}
    </span>
  );
}

/** Who is on a row. ``working`` = everyone who punched into the machine,
    ``lead`` = the one leading it (punched in now, most pieces), ``extras`` =
    the others; ``a`` = the person the Operation Bulletin assigns to the
    station, ``same`` = that person when they punched in here, ``sameLeads``
    when they lead the machine. */
function rowPeople(info, others, staffRows, staffLoaded) {
  const working = mergeWorking(staffRows || [], info ? info.working : others, staffLoaded);
  const ranked = [...working].sort((x, y) => Number(!!y.still_in) - Number(!!x.still_in) || (Number(y.pcs) || 0) - (Number(x.pcs) || 0));
  const lead = ranked[0] || null;
  const same = info ? working.find((w) => w.is_assigned) || null : null;
  return { working, lead, extras: ranked.slice(1), same, sameLeads: !!same && same === lead, a: info?.assigned || null };
}

/* a machine outside the layout: where the bulletin has the person on it */
const outsideNote = (lead, info, others) =>
  info || !lead
    ? null
    : lead.assigned_station != null
      ? { text: `assigned to St ${lead.assigned_station}`, cls: "font-bold text-indigo-700", tip: `The bulletin assigns this person to station ${lead.assigned_station}: ${lead.assigned_process || ""} — the skill shown is for that process` }
      : others
        ? { text: "not in the bulletin", cls: "font-semibold text-slate-400", tip: "This person is not assigned to a process in the Operation Bulletin" }
        : null;

/** The person on the machine, on two short lines: the one leading it (punched
    in now, most pieces) with state, name, skill, card no., in time, worked
    time and own pieces. The others who punched in are small faces at the end
    of the name line (``onMore`` opens the drawer, with everyone in full). The
    person the bulletin assigns is not listed here: the row opens for that
    (``RowDetails``). ``tail`` stands at the end of the last line. */
function PeopleRow({ pp, live = false, compact = false, wide = false, onMore, tail = null }) {
  const { lead, extras } = pp;
  const stateOf = (w) => (live ? (w.still_in ? "active" : "left") : null);
  if (!lead) {
    return (
      <div className="flex items-center gap-1 py-[1px] text-[10px] italic leading-tight text-slate-400">
        <span className="min-w-0 flex-1 truncate">{live ? "No one punched in today" : "No punch that day"}</span>
        {tail}
      </div>
    );
  }
  const shown = compact ? [] : extras.slice(0, wide ? 3 : 2);
  const more = extras.length ? (
    <button type="button" onClick={onMore} className="flex shrink-0 items-center gap-0.5 hover:opacity-80" aria-label={`${extras.length} more ${extras.length > 1 ? "people" : "person"} punched into this machine`}>
      {shown.map((w) => <MiniPerson key={w.uid} w={w} state={stateOf(w)} bare />)}
      {extras.length > shown.length ? (
        <span className="shrink-0 rounded-full bg-slate-200 px-1 text-[8px] font-bold leading-[12px] text-slate-700" title={extras.map((w) => w.name).join(", ")}>
          +{extras.length - shown.length}
        </span>
      ) : null}
    </button>
  ) : null;
  return <PersonLine kind="punched" plain state={stateOf(lead)} p={lead} compact={compact} dense trail={more} tail={tail} />;
}

/** The button at the end of a station's first line that opens the row: a
    glance at the bulletin's person (✓ = the one on the machine, a face ringed
    amber = at another machine, ringed red = no punch, — = nobody assigned). */
function AssignedToggle({ pp, live = false, open = false, onToggle, label }) {
  const { a, same, sameLeads } = pp;
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      aria-label={`${label}: ${open ? "hide" : "show"} the assigned person`}
      className={`hidden h-4 shrink-0 items-center gap-0.5 rounded border px-1 md:inline-flex ${open ? "border-indigo-400 bg-indigo-50" : "border-slate-300 bg-white hover:border-indigo-400 hover:bg-indigo-50"}`}
    >
      <AssignedTag a={a} same={same} sameLeads={sameLeads} live={live} state={same && live ? (same.still_in ? "active" : "left") : null} bare className="" />
      <ChevronDown className={`h-3 w-3 shrink-0 text-slate-500 transition-transform ${open ? "rotate-180" : ""}`} aria-hidden="true" />
    </button>
  );
}

/** What an opened row adds: the person the Operation Bulletin assigns to the
    station, in full — with where they are instead when they are not on it —
    and the other styles the machine sewed. */
function RowDetails({ pp, info, live = false, otherStyles = [] }) {
  const { a, same, sameLeads } = pp;
  return (
    <div className="mt-1 rounded-md border border-indigo-200 bg-indigo-50/60 px-1.5 py-1" data-row-details>
      {info ? (
        <PeopleGroup kind="assigned" className="">
          {sameLeads ? (
            <div className="flex items-center gap-1 py-[1px] text-[10.5px] font-bold leading-tight text-emerald-700" title="The person the Operation Bulletin assigns to this process is the one punched into the machine">
              <Check className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span className="min-w-0 truncate">Same person<span className="font-semibold text-slate-500"> · {same.name} is on the station</span></span>
            </div>
          ) : same ? (
            <PersonLine kind="both" state={live ? (same.still_in ? "active" : "left") : null} p={same} />
          ) : a ? (
            <PersonLine
              kind="assigned"
              p={a}
              note={
                !a.present ? (
                  <span className="font-bold text-rose-700">· {live ? "no punch today" : "no punch that day"}</span>
                ) : a.at_machines?.length ? (
                  <span className="font-bold text-amber-700" title={`${a.name} is punched into ${a.at_machines.map((x) => `M${x}`).join(", ")}, not this station`}>· {live ? "now at" : "was at"} {a.at_machines.map((x) => `M${x}`).join(", ")}</span>
                ) : null
              }
            />
          ) : (
            <div className="py-[1px] text-[10px] italic leading-tight text-slate-500">No one assigned in the bulletin</div>
          )}
        </PeopleGroup>
      ) : null}
      {otherStyles.length ? (
        <div className={info ? "mt-1 border-t border-dashed border-indigo-200 pt-1" : ""}>
          <div className="text-[9px] font-bold uppercase leading-[14px] tracking-wide text-slate-500">Also sewed on this machine</div>
          {otherStyles.map((r) => (
            <div key={r.style} className="flex min-w-0 items-center gap-1 whitespace-nowrap text-[10px] leading-tight" title={r.mapped ? (r.operations || []).map((o) => `${o.name} (SMV ${smv2(o.smv)})`).join(" + ") : WHY_NOT[r.reason] || ""}>
              <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${r.current ? "bg-blue-500" : "bg-slate-300"}`} title={r.current ? "Sewing this style now" : undefined} />
              <span className="min-w-0 truncate font-semibold text-slate-700">{styleLabel(r)}</span>
              {r.mapped ? null : <span className="shrink-0 italic text-amber-700">{r.reason === "no_layout" ? "no layout saved" : "not in line layout"}</span>}
              <span className="ml-auto shrink-0 font-bold tabular-nums text-slate-700">{fmt(r.pcs || 0)} pcs</span>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/** Phone width: the same two groups as faces only, each behind its icon
    (names are in the drawer). */
function PeopleAvatars({ info, others, staffRows = [], staffLoaded = false, live = false }) {
  const working = mergeWorking(staffRows, info ? info.working : others, staffLoaded);
  const same = info ? working.find((w) => w.is_assigned) : null;
  const rest = working.filter((w) => w !== same);
  const lead = same || info?.assigned || null;
  if (!lead && !rest.length) return null;
  const dotOf = (w) => (live ? (w.still_in ? "active" : "left") : null);
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 py-0.5">
      {lead ? (
        <span className="flex items-center gap-0.5" title={`${GROUP[same ? "both" : "assigned"].tip}: ${lead.name}`}>
          <GroupIcons kind={same ? "both" : "assigned"} />
          <span className="rounded-full ring-2 ring-indigo-300">
            <Avatar url={lead.photo_url} name={lead.name} size={22} dot={same ? dotOf(same) : null} />
          </span>
        </span>
      ) : null}
      {rest.length ? (
        <span className="flex items-center gap-1">
          <GroupIcons kind="punched" />
          {rest.map((w) => (
            <span key={w.uid} title={`${w.name}${w.pcs != null ? ` · ${w.pcs} pcs` : ""}`}>
              <Avatar url={w.photo_url} name={w.name} size={22} dot={dotOf(w)} />
            </span>
          ))}
        </span>
      ) : null}
    </div>
  );
}

/* How the table shares its width (px). The hour columns come first: the
   sticky station cell takes what they leave, between LEFT.min and LEFT.max,
   and puts its people side by side from LEFT.roomy. */
const HOUR_W = 36; // an hour column
const SIDE_W = 306; // total, target, ± target, eff% and status
const FOLD_W = { open: 10, folded: 38 }; // the "◂" / "+N h ▸" column
const LEFT_PAD = 17; // padding and border of the station cell
const LEFT = { min: 264, roomy: 440, max: 460 };

const stationKey = (plan, slot) => `${plan.floor}-${plan.line}-${slot.slot_no ?? slot.station_no}`;

const FILTERS = [
  { id: "active", label: "Active now", liveOnly: true, tip: "Machines someone is punched into right now" },
  { id: "all", label: "All", tip: "Every machine that had a punch today — and, in a style's station list, its stations without a machine" },
  { id: "running", label: "Running" },
  { id: "slow", label: "Below target" },
  { id: "idle", label: "Idle now" },
  { id: "down", label: "Down (NPT)" },
  { id: "notstarted", label: "Not started" },
  { id: "inactive", label: "Inactive", liveOnly: true },
  { id: "defects", label: "Has defects" },
];

export default function MachineHeatmap({ management = false, D, shift, mach, staff, people, peopleLoading = false, compactDefault = false, styleSel = null, onStyleSel }) {
  const [metric, setMetric] = useState("Output");
  const [filterSel, setFilter] = useState(null); // null = the default of the day shown
  const [q, setQ] = useState("");
  // "line" = the machines of the line, each with its station and style;
  // "station" = the stations of one style's layout; the rest are rankings
  const [sortBy, setSortBy] = useState("line");
  // the line list narrowed to the machines without a scan today
  const [noStyleOnly, setNoStyleOnly] = useState(false);
  const [compact, setCompact] = useState(compactDefault);
  const [showFuture, setShowFuture] = useState(null); // null = shown when the whole day fits
  const [showNoPunch, setShowNoPunch] = useState(false);
  // a machine is listed under the style it scanned, placed in its layout or not
  const [showOutside, setShowOutside] = useState(true); // machines that sewed the style outside its layout
  const [drawer, setDrawer] = useState(null); // {machine, hour?}
  // rows opened to show the assigned person (openAll flips every row)
  const [openRows, setOpenRows] = useState(() => new Set());
  const [openAll, setOpenAll] = useState(false);
  const isOpen = (key) => openAll !== openRows.has(key);
  const toggleRow = (key) =>
    setOpenRows((prev) => {
      const next = new Set(prev);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  // the columns are laid out by the width of the table itself, not the
  // window's: the sidebar may be open
  const wrapRef = useRef(null);
  const [wrapW, setWrapW] = useState(0);
  useLayoutEffect(() => {
    const el = wrapRef.current;
    if (!el) return undefined;
    const measure = () => setWrapW(el.clientWidth);
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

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
  // today the table opens on the machines that are active now; another day
  // has no "now", so it lists every machine
  const filter = filterSel && (live || !FILTERS.find((f) => f.id === filterSel)?.liveOnly) ? filterSel : live && (!management || shift.elapsedHrs < shift.totalHrs) ? "active" : "all";

  const hours = (D.hourly || []).map((s) => ({ hour: s.hour, label: s.label }));
  const nowH = shift.nowH;
  const hourState = (h) => (!shift.isToday ? "past" : h < nowH ? "past" : h === nowH ? "now" : "future");
  const futureCount = hours.length - hours.filter((h) => hourState(h.hour) !== "future").length;
  // the whole day's hour scale is on screen whenever it fits beside the
  // narrowest station cell; the header toggle folds the hours to come away
  const dayFits = wrapW >= LEFT.min + LEFT_PAD + hours.length * HOUR_W + FOLD_W.open + SIDE_W;
  const allHours = showFuture ?? dayFits;
  const visibleHours = allHours ? hours : hours.filter((h) => hourState(h.hour) !== "future");
  const foldCol = futureCount > 0; // the column of the "+N h" / "◂" toggle
  // what the hour columns leave is the station cell's
  const foldW = foldCol ? (allHours ? FOLD_W.open : FOLD_W.folded) : 0;
  const leftPx = Math.round(Math.max(LEFT.min, Math.min(LEFT.max, wrapW - LEFT_PAD - visibleHours.length * HOUR_W - foldW - SIDE_W)));
  const wide = leftPx >= LEFT.roomy;

  // Station order shows ONE style at a time: the stations of its saved line
  // layout (each line's default layout until a style is picked). A style
  // without a saved layout lists the machines that sewed it instead.
  const view = useMemo(() => stationView(D, styleSel), [D, styleSel]);
  const styleTabs = useMemo(() => stationStyles(D), [D]);
  const plans = view.plans;
  const viewStyles = useMemo(() => (view.style ? [view.style] : [...new Set(plans.map((p) => p.style))]), [view, plans]);
  const byStation = sortBy === "station" && (plans.length > 0 || view.picked);
  const lineMode = sortBy === "line";

  // A machine belongs to the style it SCANNED: the one of its latest scan.
  // Being placed in a style's layout does not put it there — with no piece
  // scanned today it has no style, station or process yet. Only a line that
  // sews a single style lists every machine by that style's layout.
  const sewnTabs = useMemo(() => styleTabs.filter((st) => (Number(st.pcs) || 0) > 0), [styleTabs]);
  const oneStyle = sewnTabs.length <= 1;
  const homeOf = (m) => {
    const rows = (m.layout?.styles || []).filter((r) => (Number(r.pcs) || 0) > 0);
    return rows.find((r) => r.current) || rows[0] || null;
  };
  const scanned = (m, style) => (m.layout?.styles || []).some((r) => (Number(r.pcs) || 0) > 0 && sameStyle(r.style, style));
  // is the machine on this style now
  const onStyle = (m, style) => {
    const home = homeOf(m);
    if (home) return sameStyle(home.style, style);
    return oneStyle && (!sewnTabs.length || sameStyle(sewnTabs[0].style, style));
  };

  const { items, pool, outsideCount } = useMemo(() => {
    const k = q.trim().toLowerCase();
    const matches = (m) => {
      if (filter === "defects" ? !(m.defect > 0) : filter === "inactive" ? !isInactive(m) : filter === "active" ? isInactive(m) : filter !== "all" && m.status !== filter) return false;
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
    if (lineMode) {
      // every machine of the line with the station it holds in the layout of
      // the style it is sewing — in the order of the styles, then the stations
      const allPlans = (D.line_station_plans || []).filter((p) => p.stations?.length);
      const place = (m) => {
        const cur = homeOf(m);
        // nothing scanned today on a line with several styles: no style yet
        if (!cur && !oneStyle) return { cur: null, plan: null, slot: null, styleName: "", noStyle: true, rank: 1000 };
        const slotOf = (p) => p.stations.find((st) => st.machine_no === m.mid) || null;
        const only = cur ? null : sewnTabs[0] || null; // the line's single style
        const wanted = cur?.style || only?.style;
        let plan;
        if (wanted) {
          const same = allPlans.filter((p) => sameStyle(p.style, wanted));
          plan = same.find(slotOf) || (same.length === 1 ? same[0] : null);
        } else plan = allPlans.find((p) => p.default !== false && slotOf(p)) || allPlans.find(slotOf) || null;
        // one name per style: the one its card in the head carries
        const rank = styleTabs.findIndex((st) => sameStyle(st.style, wanted || plan?.style));
        const styleName = rank >= 0 ? styleLabel(styleTabs[rank]) : cur ? styleLabel(cur) : plan ? styleLabel(plan) : "";
        return { cur, plan, slot: plan ? slotOf(plan) : null, styleName, rank: rank < 0 ? 999 : rank };
      };
      const list = baseMachines
        .filter(matches)
        .map((m) => ({ kind: "machine", line: true, m, n: machineNumbers(m), ...place(m) }))
        .filter((i) => !noStyleOnly || i.noStyle)
        .sort((a, b) => a.rank - b.rank || (a.slot?.station_no ?? 9999) - (b.slot?.station_no ?? 9999) || a.m.mid - b.m.mid);
      return { items: list, pool: noStyleOnly ? baseMachines.filter((m) => !homeOf(m)) : baseMachines, outsideCount: 0 };
    }
    if (!byStation) {
      const list = baseMachines.filter(matches).sort(sorters[sortBy] || sorters.total);
      return { items: list.map((m) => ({ kind: "machine", m, n: machineNumbers(m) })), pool: baseMachines, outsideCount: 0 };
    }

    // Every station of the layout is a row — with its machine once that
    // machine scanned the style, as an empty station otherwise.
    // "Active now" keeps the machines that are on this style at this moment.
    const nowHere = (m) => filter !== "active" || viewStyles.some((v) => onStyle(m, v));
    const byMid = new Map(mach.machines.map((m) => [m.mid, m]));
    const used = new Set();
    const out = [];
    const placed = [];
    for (const plan of plans) {
      const stations = plan.stations || [];
      out.push({ kind: "head", plan, key: `head-${plan.floor}-${plan.line}-${plan.obm_id ?? plan.style}` });
      for (const slot of stations) {
        const key = `st-${plan.floor}-${plan.line}-${slot.slot_no ?? slot.station_no}-${slot.machine_no ?? "x"}`;
        const m = slot.machine_no != null ? byMid.get(slot.machine_no) : null;
        // the station's machine is listed here once it scanned this style
        const here = !!m && (oneStyle || scanned(m, plan.style));
        if (m && here && !used.has(m.mid)) {
          used.add(m.mid);
          placed.push(m);
          if (matches(m) && nowHere(m)) out.push({ kind: "machine", m, slot, plan, n: styleNumbers(m, [plan.style], slot, 0) });
          continue;
        }
        const slotHit = !k || String(slot.station_no ?? "").includes(k) || (slot.operations || []).some((o) => (o.name || "").toLowerCase().includes(k));
        if (filter === "all" && slotHit)
          out.push({ kind: "empty", slot, plan, key, dupOf: m && here ? m.mid : null, away: m && !here ? { mid: m.mid, on: homeOf(m) } : null });
      }
    }
    // machines that sewed the style without being placed in its layout:
    // all there is to list for a style without a layout, else kept behind
    // the "outside layout" toggle
    const outside = baseMachines
      .filter((m) => !used.has(m.mid))
      .map((m) => ({ kind: "machine", m, n: styleNumbers(m, viewStyles, null, mach.machineHourTarget) }))
      .filter((x) => x.n.pcs > 0)
      .sort((a, b) => b.n.pcs - a.n.pcs);
    const listed = !plans.length || showOutside;
    if (listed && (outside.length || !plans.length)) {
      out.push({ kind: plans.length ? "rest" : "nolayout", count: outside.length, key: "rest" });
      for (const x of outside) if (matches(x.m) && nowHere(x.m)) out.push(x);
    }
    return { items: out, pool: listed ? [...placed, ...outside.map((x) => x.m)] : placed, outsideCount: outside.length };
  }, [baseMachines, mach.machines, mach.machineHourTarget, plans, viewStyles, byStation, lineMode, noStyleOnly, styleTabs, sewnTabs, D.line_station_plans, showOutside, filter, q, sortBy, staffMap, live]);

  // the filter chips count the machines the table can list
  const counts = useMemo(() => {
    const c = { all: pool.length, defects: pool.filter((m) => m.defect > 0).length };
    for (const f of ["running", "slow", "idle", "down", "notstarted"]) c[f] = pool.filter((m) => m.status === f).length;
    c.inactive = pool.filter((m) => isInactive(m)).length;
    // of one style: the machines that are on it now
    c.active = pool.filter((m) => !isInactive(m) && (!byStation || viewStyles.some((v) => onStyle(m, v)))).length;
    return c;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pool, staffMap, live, byStation, viewStyles, sewnTabs]);

  // the style cards: how many machines are on each style at this moment
  // (on another day: how many ended the day on it)
  const styleNow = useMemo(() => {
    const on = baseMachines.filter((m) => !isInactive(m));
    return {
      all: on.length,
      none: on.filter((m) => !homeOf(m)).length,
      noneAll: baseMachines.filter((m) => !homeOf(m)).length,
      of: (style) => on.filter((m) => onStyle(m, style)).length,
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [baseMachines, staffMap, live, sewnTabs]);

  const cellText = compact ? "text-[10.5px]" : "text-[11.5px]";
  const lineRunning = (D.totals?.active_stations || 0) > 0;

  // columns of the table, for the full-width group rows
  const colCount = 1 + visibleHours.length + (foldCol ? 1 : 0) + 5;
  // the hourly cells are the focus: station, process and people share the
  // one sticky column on the left so the hours stay on screen
  const leftW = "w-[150px] md:w-[var(--station-w)]";
  const pillH = compact ? "h-[20px]" : "h-[26px]";

  // people of a row: a layout station, or a machine outside the layout
  // (the line's machine list has each machine in the layout of its own style)
  const peopleOf = (item) => (item.line ? (item.plan ? people?.by_plan?.[`${item.plan.floor}:${item.plan.line}:${item.plan.obm_id}`] : null) || null : people);
  const infoFor = (item) => (item.slot ? peopleOf(item)?.stations?.[stationKey(item.plan, item.slot)] || null : null);
  // a machine of the line list that stands in no layout (no scan yet, or a
  // style without one): its people from whichever layout answer has them
  const looseFor = (mid) => {
    for (const bp of Object.values(people?.by_plan || {})) {
      const rows = bp?.machines?.[String(mid)];
      if (rows) return rows;
    }
    for (const p of D.line_station_plans || []) {
      const slot = (p.stations || []).find((st) => st.machine_no === mid);
      const rows = slot ? people?.by_plan?.[`${p.floor}:${p.line}:${p.obm_id}`]?.stations?.[stationKey(p, slot)]?.working : null;
      if (rows?.length) return rows.map((w) => ({ ...w, is_assigned: false, skill: null }));
    }
    return people?.machines?.[String(mid)] || null;
  };
  const othersFor = (item) => (item.line && !item.plan ? looseFor(item.m.mid) : peopleOf(item)?.machines?.[String(item.m.mid)] || null);
  const peopleStats = useMemo(() => {
    const seen = lineMode
      ? (people?.by_plan ? items.filter((i) => i.kind === "machine" && i.slot).map(infoFor).filter(Boolean) : null)
      : people?.stations
        ? items.filter((i) => (i.kind === "machine" && i.slot) || (i.kind === "empty" && !i.dupOf)).map(infoFor).filter(Boolean)
        : null;
    if (!seen) return null;
    const c = { manned: 0, same: 0, noSkill: 0, absent: 0 };
    for (const v of seen) {
      if (v.working?.length) {
        c.manned += 1;
        if (v.working.some((w) => w.is_assigned)) c.same += 1;
        if (v.working.some((w) => w.skill?.reason === "none")) c.noSkill += 1;
      }
      if (v.assigned && !v.assigned.present) c.absent += 1;
    }
    return c;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [people, lineMode, items]);

  const summary = D.machine_eff_summary || null;
  const manyStyles = (summary?.styles?.length || 0) > 1;

  // the foot adds up the rows listed — in station order, the style shown
  const listedRows = items.filter((i) => i.kind === "machine");
  const lineTotal = listedRows.reduce((a, i) => a + (i.n.pcs || 0), 0);
  const lineTarget = listedRows.reduce((a, i) => a + (i.n.targetSoFar || 0), 0);
  const lineGap = listedRows.reduce((a, i) => a + (i.n.gap || 0), 0);
  const hourTotals = visibleHours.map((h) => listedRows.reduce((a, i) => a + (Number(i.n.byHour[String(h.hour)]) || 0), 0));
  const valued = byStation ? listedRows.filter((i) => i.n.eff != null) : [];
  const footWorked = valued.reduce((a, i) => a + i.n.workedMin, 0);
  const footEff = byStation
    ? footWorked > 0 ? Math.round((valued.reduce((a, i) => a + i.n.earned, 0) / footWorked) * 1000) / 10 : null
    : summary?.eff_pct ?? null;
  // the style shown, by the name its bundles carry
  const viewTab = view.style ? styleTabs.find((x) => sameStyle(x.style, view.style)) : null;
  const viewLabel = styleLabel(viewTab) || view.style || "the style shown";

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
            <option value="line">Line · all styles</option>
            <option value="station">Stations of one style</option>
            <option value="total">Total ▼</option>
            <option value="gap">Most behind target</option>
            <option value="eff">Efficiency</option>
            <option value="last">Last hour</option>
            <option value="problems">Problems first</option>
            <option value="machine">Machine no</option>
          </select>
          <button
            type="button"
            aria-pressed={openAll}
            onClick={() => {
              setOpenAll(!openAll);
              setOpenRows(new Set());
            }}
            className={`hidden items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] font-semibold md:inline-flex ${openAll ? "border-indigo-400 bg-indigo-50 text-indigo-800" : "border-slate-200 text-slate-600 hover:bg-slate-50"}`}
            title="The person the Operation Bulletin assigns to each station — open on every row, or click the button at the end of one station's line"
          >
            <ClipboardCheck className="h-3 w-3" aria-hidden="true" />
            {openAll ? "Hide assigned" : "Show assigned"}
          </button>
          <button type="button" onClick={() => setCompact(!compact)} className="rounded-md border border-slate-200 px-1.5 py-0.5 text-[11px] font-semibold text-slate-600 hover:bg-slate-50">
            {compact ? "Comfort" : "Compact"}
          </button>
        </div>
      }
    >
      {/* The head, one kind of information per band: the day's figures, then
          which machines are listed, the styles sewn, and the people. */}
      <div className="mb-2 overflow-hidden rounded-lg ring-1 ring-slate-200">
        <div className="flex flex-wrap gap-px bg-slate-200">
          <Stat
            label={live ? "Machines active" : "Machines"}
            value={live ? counts.active : counts.all}
            sub={live ? `of ${counts.all} punched today` : "punched that day"}
            title={live ? "Machines someone is punched into right now, of the machines that had a punch today" : "Machines that had a punch that day"}
          />
          {staff?.totals?.staff ? (
            <>
              <Stat label="Staff" value={staff.totals.staff} sub={staff.totals.machines ? `${staff.totals.machines} active work stations` : null} title="People who punched in today, and the work stations (machines) they are on" />
              <Stat label="Working" value={staff.totals.working_display} sub="punch in → out" title="Time between punch in and punch out, all staff together" />
              <Stat label="Break" value={staff.totals.break_display} sub="1h per work station" title="Break taken off the working time: one hour for each work station" />
              <Stat label="Man hour" value={staff.totals.actual_display} sub="working − break" title="Working time less the break" strong />
            </>
          ) : null}
          {summary?.eff_pct != null ? (
            <Stat
              label="Machine efficiency"
              value={`${summary.eff_pct}%`}
              sub={`${summary.machines} machines with a process`}
              title={`Earned ${fmt(summary.earned_min)} min ÷ worked ${fmt(summary.worked_min)} min over the ${summary.machines} machines that have a layout process`}
              dark
            />
          ) : null}
        </div>

        <HeadRow label="Machines" hint="which ones are listed">
          {FILTERS.filter((f) => !f.liveOnly || live).map((f) => (
            <button
              key={f.id}
              type="button"
              aria-pressed={filter === f.id}
              onClick={() => setFilter(f.id)}
              title={f.tip}
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold transition ${filter === f.id ? "bg-slate-800 text-white" : "bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"}`}
            >
              {f.label} <span className="tabular-nums">{counts[f.id] ?? 0}</span>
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
          {byStation && plans.length > 0 && outsideCount > 0 ? (
            <button
              type="button"
              onClick={() => setShowOutside(!showOutside)}
              className={`rounded-full border border-dashed px-2.5 py-0.5 text-[11px] font-bold transition ${showOutside ? "border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100" : "border-amber-300 bg-white text-amber-700 hover:bg-amber-50"}`}
              title={`${outsideCount} machine${outsideCount > 1 ? "s" : ""} sewed ${viewLabel} without being placed in its line layout — ${showOutside ? "hide them" : "list them below the stations"}`}
            >
              {showOutside ? "Hide" : "+"} {outsideCount} outside layout
            </button>
          ) : null}
        </HeadRow>

        {styleTabs.length ? (
          <HeadRow label={`${styleTabs.length > 1 ? "Styles" : "Style"} ${shift.isToday ? "today" : "that day"}${styleTabs.length > 1 ? ` · ${styleTabs.length}` : ""}`} hint={live ? "machines on each now · click to select" : "machines on each · click to select"}>
            <button
              type="button"
              aria-pressed={lineMode && !noStyleOnly}
              onClick={() => {
                setSortBy("line");
                setNoStyleOnly(false);
              }}
              className={`flex items-center gap-2.5 rounded-lg px-2 py-1 text-left leading-tight ring-1 ${lineMode && !noStyleOnly ? "bg-slate-800 text-white ring-slate-800" : "bg-white text-slate-700 ring-slate-200 hover:ring-slate-400"}`}
              title="Every machine of the line, each under the style it scanned"
            >
              <span>
                <span className="block text-[11.5px] font-bold">All styles</span>
                <span className={`block text-[10px] font-semibold tabular-nums ${lineMode && !noStyleOnly ? "text-slate-300" : "text-slate-500"}`}>
                  {fmt(styleTabs.reduce((a, st) => a + (Number(st.pcs) || 0), 0))} pcs · the line&apos;s machines
                </span>
              </span>
              <NowCount n={styleNow.all} live={live} on={lineMode && !noStyleOnly} />
            </button>
            {styleTabs.map((st) => {
              const on = byStation && viewStyles.some((v) => sameStyle(v, st.style));
              const tone = on
                ? "bg-indigo-600 text-white ring-indigo-600"
                : st.has_layout
                  ? "bg-white text-indigo-900 ring-indigo-200 hover:ring-indigo-400"
                  : "bg-amber-50 text-amber-900 ring-amber-200 hover:ring-amber-400";
              // the layout was saved under another name of the same garment
              const viaOther = st.has_layout && st.sewn_as?.length ? st.style : null;
              const tip = st.has_layout
                ? `${st.mapped_machines} of the ${st.machines} machines that sewed this style are placed in its line layout — the others have no process SMV${viaOther ? ` · valued with the layout saved for ${viaOther}${st.match === "colour" ? " — the same article in another colour" : " — the same style under another name"}` : ""}`
                : "No line layout saved for this style — save one to get process SMV, target and efficiency";
              return (
                <span key={st.style} className={`inline-flex items-stretch overflow-hidden rounded-lg ring-1 ${tone}`}>
                  <button
                    type="button"
                    aria-pressed={on}
                    onClick={() => {
                      setSortBy("station");
                      setNoStyleOnly(false);
                      onStyleSel?.(st.style);
                    }}
                    className="flex items-center gap-2.5 px-2 py-1 text-left leading-tight"
                    title={`${live ? `${styleNow.of(st.style)} machine(s) are on this style right now` : `${styleNow.of(st.style)} machine(s) ended the day on this style`} · ${tip} · click to list ${st.has_layout ? "the stations of this style" : "the machines that sewed it"}`}
                  >
                    <span>
                      <span className="block text-[11.5px] font-bold">{styleLabel(st)}</span>
                      <span className={`block text-[10px] font-semibold tabular-nums ${on ? "text-indigo-100" : st.has_layout ? "text-slate-500" : "text-amber-800"}`}>
                        {fmt(st.pcs)} pcs · {st.has_layout ? `${viaOther && st.match === "colour" ? "layout of another colour" : "layout"} · ${st.mapped_machines}/${st.machines} machines` : "no layout saved"}
                      </span>
                    </span>
                    <NowCount n={styleNow.of(st.style)} live={live} on={on} />
                  </button>
                  {st.obm_id ? (
                    <Link to={`/line-layout?style=${st.obm_id}`} className={`inline-flex items-center border-l px-1.5 ${on ? "border-indigo-400 hover:bg-indigo-700" : st.has_layout ? "border-indigo-200 hover:bg-indigo-50" : "border-amber-300 hover:bg-white"}`} title="Open the line layout of this style" aria-label={`Open the line layout of ${styleLabel(st)}`}>
                      <ExternalLink className="h-3 w-3" />
                    </Link>
                  ) : null}
                </span>
              );
            })}
            {/* machines without a scan today — not on a line with one style, where they follow its layout */}
            {!oneStyle && (styleNow.noneAll > 0 || (lineMode && noStyleOnly)) ? (
              <button
                type="button"
                aria-pressed={lineMode && noStyleOnly}
                onClick={() => {
                  setSortBy("line");
                  setNoStyleOnly(true);
                }}
                className={`flex items-center gap-2.5 rounded-lg border border-dashed px-2 py-1 text-left leading-tight ${lineMode && noStyleOnly ? "border-slate-700 bg-slate-700 text-white" : "border-slate-300 bg-white text-slate-600 hover:border-slate-500"}`}
                title="Machines with no piece scanned today: no style, station or process yet — each moves under its style with the first scan"
              >
                <span>
                  <span className="block text-[11.5px] font-bold">No style</span>
                  <span className={`block text-[10px] font-semibold tabular-nums ${lineMode && noStyleOnly ? "text-slate-300" : "text-slate-500"}`}>
                    no scan today · {styleNow.noneAll} machine{styleNow.noneAll === 1 ? "" : "s"}
                  </span>
                </span>
                <NowCount n={styleNow.none} live={live} on={lineMode && noStyleOnly} />
              </button>
            ) : null}
          </HeadRow>
        ) : null}

        {peopleStats?.manned || peopleLoading ? (
          <HeadRow label="People" hint="against the bulletin">
            {peopleStats?.manned ? (
              <>
                <span className="rounded-md bg-white px-2 py-0.5 text-[11px] font-semibold text-slate-700 ring-1 ring-slate-200" title="Stations of the layout where the person working is the one the Operation Bulletin assigns">
                  Assigned person on station <span className="font-bold tabular-nums">{peopleStats.same}/{peopleStats.manned}</span>
                </span>
                {peopleStats.noSkill ? (
                  <span className="rounded-md bg-rose-50 px-2 py-0.5 text-[11px] font-semibold text-rose-800 ring-1 ring-rose-200" title="Stations where someone working has no skill for the process in the skill matrix">
                    ✕ Working without the skill <span className="font-bold tabular-nums">{peopleStats.noSkill}</span>
                  </span>
                ) : null}
                {peopleStats.absent ? (
                  <span className="rounded-md bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-900 ring-1 ring-amber-200" title="Assigned people who have not punched into any machine today">
                    Assigned but not punched in <span className="font-bold tabular-nums">{peopleStats.absent}</span>
                  </span>
                ) : null}
              </>
            ) : (
              <span className="text-[11px] text-slate-400">loading people &amp; skills…</span>
            )}
          </HeadRow>
        ) : null}
      </div>

      {management && (
        <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
          <b>Hourly view</b>
          {["Output", "Target", "Achieved %", "Efficiency %", "NPT min"].map(name => (
            <button type="button" key={name} aria-pressed={name === metric} onClick={() => setMetric(name)}
              className={"rounded-md px-2.5 py-1.5 font-semibold " + (name === metric ? "bg-slate-800 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200")}>{name}</button>
          ))}
          <span className="text-slate-600">{{
            Output: "Pieces per operation · select a cell for details",
            Target: "Pieces per hour · layout target, then line rate if unavailable",
            "Achieved %": "Output ÷ hourly target · 100% meets target",
            "Efficiency %": "Estimated from SMV and punch time · lunch allocated to 13–14 · mixed time split by pieces · — unavailable",
            "NPT min": "Minutes stopped per machine, across styles",
          }[metric]}</span>
        </div>
      )}

      <div ref={wrapRef} className="overflow-auto rounded-lg ring-1 ring-slate-200" style={{ maxHeight: "72vh", "--station-w": `${leftPx}px` }}>
        <table className="min-w-full border-separate border-spacing-0 text-center tabular-nums">
          <thead className="sticky top-0 z-20">
            <tr className="whitespace-nowrap text-[10px] font-bold uppercase text-slate-500">
              <th className="sticky left-0 z-30 border-b border-r border-slate-200 bg-slate-50 px-2 py-1.5 text-left" title="Station and machine, the process the line layout puts there, who the bulletin assigns and who is working — with their skill">
                {lineMode ? "Station · machine · style · process · people" : "Station · process · people"}
              </th>
              {visibleHours.map((h) => (
                <th key={h.hour} className={`border-b border-slate-200 px-0.5 py-1.5 ${hourState(h.hour) === "now" ? "bg-blue-50 text-blue-700" : hourState(h.hour) === "future" ? "bg-slate-50 text-slate-400" : "bg-slate-50"}`}>
                  {h.label}
                  {hourState(h.hour) === "now" ? <div className="animate-pulse text-[8px] leading-none text-blue-600">● live</div> : null}
                </th>
              ))}
              {foldCol ? (
                <th
                  className="cursor-pointer border-b border-slate-200 bg-slate-50 px-0.5 py-1 text-slate-400 hover:text-slate-600"
                  onClick={() => setShowFuture(!allHours)}
                  title={allHours ? "Hide the hours to come" : "Show the whole day's hours"}
                >
                  {allHours ? "◂" : `+${futureCount}h ▸`}
                </th>
              ) : null}
              <th className="border-b border-l border-slate-200 bg-slate-100 px-1.5 py-1.5" title="Pieces today">Total</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1.5" title="Target for the time worked so far = hour target (line layout) × worked hours">Target</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1.5" title="Total − target so far: behind (−) or ahead (+)">± Target</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1 py-1.5" title="Actual efficiency = pieces × process SMV ÷ worked minutes">Eff%</th>
              <th className="border-b border-slate-200 bg-slate-50 px-1.5 py-1.5 text-left">Status</th>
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
                        <span className="uppercase tracking-wide">Stations of the line layout</span>
                        <span>{item.plan.style}</span>
                        {item.plan.sewn_as?.length ? (
                          <span className="rounded bg-white px-1.5 font-semibold text-indigo-700 ring-1 ring-indigo-200" title="The bundles carry this style name; the layout was saved for the style named before it — the same garment under another name or colour">
                            sewn as {item.plan.sewn_as.join(", ")}
                          </span>
                        ) : null}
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
                        Sewed {viewLabel} outside its line layout · {item.count} machine{item.count > 1 ? "s" : ""}
                      </span>
                    </td>
                  </tr>
                );
              }
              if (item.kind === "nolayout") {
                const tab = styleTabs.find((x) => sameStyle(x.style, view.style));
                return (
                  <tr key={item.key} className={cellText}>
                    <td colSpan={colCount} className="border-b border-slate-200 bg-amber-50 px-2 py-1 text-left">
                      <span className="sticky left-2 inline-flex flex-wrap items-center gap-x-2 text-[10.5px] font-bold text-amber-900">
                        <span className="uppercase tracking-wide">No line layout saved</span>
                        <span>{viewLabel}</span>
                        <span className="font-semibold">no stations to list · {item.count ? `${item.count} machine${item.count > 1 ? "s" : ""} sewed it` : "no machine sewed it"}</span>
                        {tab?.obm_id ? <Link to={`/line-layout?style=${tab.obm_id}`} className="font-bold text-blue-700 underline">Save its line layout</Link> : null}
                      </span>
                    </td>
                  </tr>
                );
              }
              if (item.kind === "empty") {
                const slot = item.slot;
                const info = item.dupOf ? null : infoFor(item);
                const pp = rowPeople(info, null, [], !!staffMap);
                const opened = !!info && isOpen(item.key);
                const procRow = { ...slot, style: item.plan.style, mapped: true, pcs: 0, current: false };
                const inline = wide && (slot.operations || []).length <= 1;
                return (
                  <tr key={item.key} className={cellText}>
                    <td className="sticky left-0 z-10 border-b border-r border-slate-200 bg-slate-50 px-2 py-1 text-left align-middle">
                      <div className={leftW}>
                        <div className="flex min-h-[18px] min-w-0 items-center gap-1 leading-[16px]">
                          <span className="flex min-w-0 shrink-0 items-center gap-1.5">
                            <StationBadge no={slot.station_no} />
                            {item.dupOf ? (
                              <span className="text-[10px] font-semibold text-slate-500">M{item.dupOf} — listed above</span>
                            ) : item.away ? (
                              <span
                                className="truncate text-[10px] font-semibold text-slate-500"
                                title={item.away.on ? `M${item.away.mid} is placed on this station, but today it scanned ${styleLabel(item.away.on)} — it is listed under that style` : `M${item.away.mid} is placed on this station, but no piece was scanned on it today`}
                              >
                                M{item.away.mid} · {item.away.on ? `on ${styleLabel(item.away.on)}` : "no scan today"}
                              </span>
                            ) : (
                              <span className="rounded bg-amber-100 px-1 text-[10px] font-bold text-amber-800">no machine</span>
                            )}
                            {slot.machine_type ? <span className="text-[9.5px] font-semibold text-slate-500">{slot.machine_type}</span> : null}
                          </span>
                          {inline ? <ProcessInline row={procRow} /> : <span className="min-w-0 flex-1" />}
                          {info ? <AssignedToggle pp={pp} live={live} open={opened} onToggle={() => toggleRow(item.key)} label={`Station ${slot.station_no}`} /> : null}
                        </div>
                        {inline ? null : <ProcessLine row={procRow} showStyle={false} showStation={false} />}
                        {opened ? (
                          <div className="hidden md:block">
                            <RowDetails pp={pp} info={info} live={live} />
                          </div>
                        ) : null}
                        {item.dupOf ? null : (
                          <div className="md:hidden">
                            <PeopleAvatars info={info} staffRows={[]} staffLoaded={!!staffMap} live={live} />
                          </div>
                        )}
                      </div>
                    </td>
                    {visibleHours.map((h) => (
                      <td key={h.hour} className="border-b border-slate-200 bg-slate-50/60 text-slate-300">·</td>
                    ))}
                    {foldCol ? <td className="border-b border-slate-200 bg-slate-50/60" /> : null}
                    <td className="border-b border-l border-slate-200 bg-slate-50 px-1.5 text-slate-300">—</td>
                    <td className="border-b border-slate-200 px-1 text-slate-500">{slot.target_per_hour ? <span className="text-[10px]">{Math.round(slot.target_per_hour)}/hr</span> : "—"}</td>
                    <td className="border-b border-slate-200 px-1 text-slate-300">—</td>
                    <td className="border-b border-slate-200 px-1 text-slate-300">—</td>
                    <td className="border-b border-slate-200 px-1.5 text-left">
                      <span className="whitespace-nowrap rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] font-bold text-slate-500">{item.dupOf ? "Same machine" : "No machine"}</span>
                      <div className="mt-0.5 line-clamp-3 w-[88px] whitespace-normal text-[9.5px] font-medium leading-[11px] text-slate-500">{item.dupOf ? "Placed on two stations" : "Assign in Line Layout"}</div>
                    </td>
                  </tr>
                );
              }
              const m = item.m;
              const n = item.n;
              const slot = item.slot || null;
              const staffRows = staff?.machines?.[String(m.mid)] || [];
              const mh = staff?.machine_hours?.[String(m.mid)] || null;
              // nobody punched in right now (a machine that is down stays "Down")
              const idleNow = isInactive(m);
              const inactive = idleNow && m.status !== "down";
              const lastOut = mh?.out_time && mh.out_time !== "—" ? mh.out_time : null;
              // on the station, but every piece it made is of another style
              const elsewhere = !inactive && m.status !== "down" && n.pcs === 0 && n.otherPcs > 0;
              const pill = inactive
                ? { label: "Inactive", cls: "bg-slate-200 text-slate-700" }
                : elsewhere
                  ? { label: "Other style", cls: "bg-slate-100 text-slate-600" }
                  : STATUS_PILL[m.status] || STATUS_PILL.running;
              const action = elsewhere
                ? `${styleLabel(n.others[0]) || "Another style"} · ${fmt(n.otherPcs)} pcs`
                : !inactive
                ? m.action
                : staffRows.length
                  ? `Signed out${lastOut ? ` ${lastOut}` : ""} · made ${fmt(m.total)} pcs while active`
                  : "No punch today → check operator";
              const info = infoFor(item);
              const others = slot ? null : othersFor(item);
              const styleRows = m.layout?.styles || [];
              const fromLayout = n.fromLayout;
              // in station order the station's own process leads, then the
              // other styles this machine sewed today
              let procLines = styleRows;
              if (byStation && !slot) {
                // outside the layout: the style shown leads here too
                const mine = styleRows.filter((r) => viewStyles.some((v) => sameStyle(v, r.style)));
                procLines = [...mine, ...styleRows.filter((r) => !mine.includes(r))];
              }
              if (slot) {
                const own = styleRows.find((r) => r.mapped && sameStyle(r.style, item.plan.style));
                procLines = [
                  own || { ...slot, style: item.plan.style, mapped: true, pcs: 0, current: false },
                  ...styleRows.filter((r) => r !== own && !sameStyle(r.style, item.plan.style)),
                ];
              }
              if (item.noStyle) procLines = []; // no scan yet: no station, no process
              const open = () => setDrawer({ machine: m, info, others });
              const pp = rowPeople(info, others, staffRows, !!staffMap);
              const rowKey = `m-${m.mid}`;
              const otherStyles = procLines.slice(1);
              // the row opens for the assigned person and the other styles
              const canOpen = !!info || (!!slot && otherStyles.length > 0);
              const opened = canOpen && isOpen(rowKey);
              // the roomy table has the process on the station line itself
              const inline = wide && !!slot && !item.line && (procLines[0]?.operations || []).length <= 1;
              const outside = outsideNote(pp.lead, info, others);
              // the other styles this machine sewed today: a count on the row, the
              // styles in the opened row (the phone lists them below instead)
              const stylesChip = otherStyles.length ? (
                <button
                  type="button"
                  onClick={canOpen ? () => toggleRow(rowKey) : open}
                  className={`hidden shrink-0 items-center gap-1 whitespace-nowrap rounded px-1 text-[9px] font-bold leading-[12px] ring-1 md:inline-flex ${otherStyles.every((r) => r.mapped) ? "bg-slate-100 text-slate-600 ring-slate-200" : "bg-amber-50 text-amber-800 ring-amber-200"}`}
                  title={`Also sewed on this machine:\n${otherStyles.map((r) => `${styleLabel(r)} · ${fmt(r.pcs || 0)} pcs${r.mapped ? "" : ` · ${WHY_NOT[r.reason] || "no process SMV"}`}${r.current ? " · sewing it now" : ""}`).join("\n")}`}
                >
                  <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${otherStyles.some((r) => r.current) ? "bg-blue-500" : "bg-slate-300"}`} />
                  +{otherStyles.length} style{otherStyles.length > 1 ? "s" : ""}
                </button>
              ) : null;
              const outsideEl = outside ? (
                <span className={`hidden min-w-0 items-center gap-1 whitespace-nowrap text-[9px] leading-[14px] md:flex ${outside.cls}`} title={outside.tip}>
                  <ClipboardCheck className="h-3 w-3 shrink-0" aria-hidden="true" />
                  <span className="truncate">{outside.text}</span>
                </span>
              ) : null;
              // the line list keeps line one for station · machine · style: where
              // the bulletin has the person stands beside the process instead
              const besideProcess = item.line && !!outsideEl;
              return (
                <tr key={m.mid} className={cellText}>
                  <td className={`sticky left-0 z-10 border-b border-r border-slate-200 px-2 py-1 text-left align-middle ${idleNow ? "bg-slate-50" : "bg-white"}`}>
                    <div className={leftW}>
                      {/* station · machine · is anyone on it now · (process) · other styles · the assigned person's opener */}
                      <div className="flex min-w-0 items-center gap-1 leading-[16px]">
                        <button type="button" onClick={open} className={`flex min-w-0 items-center hover:text-blue-700 ${item.line ? "gap-1" : "gap-1.5"} ${inline ? "shrink-0" : ""}`} title="Open the machine: every hour and everyone who punched in">
                          {slot ? (
                            <StationBadge no={slot.station_no} />
                          ) : item.line && !item.noStyle ? (
                            <span className="shrink-0 rounded bg-amber-100 px-1 text-[10px] font-bold text-amber-800" title={item.plan ? `M${m.mid} is not placed on a station in the line layout of ${item.styleName}` : "No saved line layout holds this machine for the style it is sewing"}>
                              St —
                            </span>
                          ) : null}
                          <span className="shrink-0 text-[12px] font-bold text-slate-800">M{m.mid}</span>
                          {item.line ? (
                            <span
                              className={`min-w-0 truncate rounded px-0.5 text-[9.5px] font-bold leading-[15px] tracking-tight ring-1 2xl:px-1 2xl:text-[10px] 2xl:tracking-normal ${item.cur ? "bg-indigo-50 text-indigo-800 ring-indigo-100" : "bg-slate-50 text-slate-500 ring-slate-200"}`}
                              title={item.cur ? `Sewing ${item.styleName} now${item.plan && !sameStyle(item.plan.style, item.styleName) ? ` — station from the layout saved for ${item.plan.style}` : ""}` : item.noStyle ? "No piece scanned on this machine today — it gets its style, station and process with the first scan" : item.styleName ? `No piece scanned today — the line sews ${item.styleName} only, so the machine stands in its layout` : "No piece scanned today"}
                            >
                              {item.noStyle ? "No style" : item.styleName || "no style scanned"}
                            </span>
                          ) : null}
                          {live ? (
                            idleNow ? (
                              <span className="truncate rounded bg-slate-200 px-1 text-[9px] font-bold uppercase tracking-wide text-slate-600" title={staffRows.length ? "Everyone signed out of this machine" : "No one punched into this machine today"}>
                                Inactive{staffRows.length ? (lastOut ? ` · out ${lastOut}` : "") : " · no punch"}
                              </span>
                            ) : item.line ? (
                              <span className="inline-flex shrink-0 items-center" title="Active — someone is punched into this machine now">
                                <span className="h-2 w-2 animate-pulse rounded-full bg-emerald-500" />
                                <span className="sr-only">Active</span>
                              </span>
                            ) : (
                              <span className="inline-flex shrink-0 items-center gap-0.5 rounded bg-emerald-50 px-1 text-[9px] font-bold uppercase tracking-wide text-emerald-700" title="Someone is punched into this machine now">
                                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />Active
                              </span>
                            )
                          ) : null}
                        </button>
                        {inline ? <ProcessInline row={procLines[0]} /> : <span className="min-w-0 flex-1" />}
                        {item.line ? null : outsideEl}
                        {inline || item.line ? null : stylesChip}
                        {info ? <AssignedToggle pp={pp} live={live} open={opened} onToggle={() => toggleRow(rowKey)} label={slot ? `Station ${slot.station_no}` : `M${m.mid}`} /> : null}
                      </div>
                      {/* what the line layout has this machine sewing: process + SMV */}
                      {inline
                        ? null
                        : procLines.slice(0, 2).map((row, i) => (
                            <div key={row.style} className={i ? "md:hidden" : besideProcess ? "flex min-w-0 items-center gap-1.5" : ""}>
                              <div className={!i && besideProcess ? "min-w-0 flex-1" : "contents"}>
                                <ProcessLine row={row} showStyle={i > 0 || (!slot && !item.line && (manyStyles || procLines.length > 1))} showStation={!slot && !item.line} />
                              </div>
                              {!i && besideProcess ? outsideEl : null}
                            </div>
                          ))}
                      {item.noStyle ? (
                        <div className="flex min-w-0 items-center gap-1.5 text-[10px] leading-tight">
                          <span className="min-w-0 flex-1 truncate italic text-slate-400">no piece scanned today</span>
                          {outsideEl}
                        </div>
                      ) : besideProcess && !procLines.length ? (
                        <div className="flex min-w-0">{outsideEl}</div>
                      ) : null}
                      {procLines.length > 2 ? (
                        <button type="button" onClick={open} className="text-[9.5px] font-semibold text-blue-600 hover:underline md:hidden">
                          +{procLines.length - 2} more style{procLines.length > 3 ? "s" : ""}
                        </button>
                      ) : null}
                      {/* who is on the machine; the assigned person is in the opened row */}
                      <div className="mt-0.5 hidden md:block">
                        <PeopleRow pp={pp} live={live} compact={compact} wide={wide} onMore={open} tail={inline || item.line ? stylesChip : null} />
                        {opened ? <RowDetails pp={pp} info={info} live={live} otherStyles={otherStyles} /> : null}
                      </div>
                      <button type="button" onClick={open} className="block md:hidden" aria-label="People on this machine">
                        <PeopleAvatars info={info} others={others} staffRows={staffRows} staffLoaded={!!staffMap} live={live} />
                      </button>
                    </div>
                  </td>
                  {visibleHours.map((h) => {
                    const v = Number(n.byHour[String(h.hour)]) || 0;
                    // pieces of another style made on this machine in the hour
                    const other = n.mixed ? Math.max(0, (Number(m.byHour[String(h.hour)]) || 0) - v) : 0;
                    const st = hourState(h.hour);
                    const npt = m.nptHourBadges[h.hour];
                    const tgt = n.targetAt(h.hour);
                    const eff = metric === "Efficiency %" ? hourEfficiency(mh, n.processRows, h.hour, v, m.byHour[h.hour]) : null;
                    const shown = metric === "Target" ? (tgt ? Math.round(tgt) : "—")
                      : metric === "Achieved %" ? (tgt ? Math.round(100 * v / tgt) : "—")
                      : metric === "Efficiency %" ? eff ?? "—"
                      : metric === "NPT min" ? npt || 0 : v;
                    const neutral = { background: "#f1f5f9", color: "#475569" };
                    const paint = st === "future" || shown === "—" || metric === "Target" ? neutral
                      : metric === "NPT min" ? npt ? { background: "#ede9fe", color: "#6d28d9" } : neutral
                      : metric === "Efficiency %" ? { background: "#e0f2fe", color: "#075985" }
                      : v === 0 && other > 0 ? OTHER_STYLE_CELL : cellStyle(v, tgt, st, lineRunning);
                    return (
                      <td
                        key={h.hour}
                        onClick={() => setDrawer({ machine: m, hour: h, info, others })}
                        className={`cursor-pointer border-b border-slate-200 px-[2px] py-1 align-middle ${st === "now" ? "bg-blue-50/60" : ""}`}
                        title={`M${m.mid} ${h.label}: ${v} pcs${byStation ? ` of ${slot ? item.plan.style : viewLabel}` : ""}${tgt ? ` / ${Math.round(tgt)} ${fromLayout ? "layout target" : "line target"} (${Math.round((v / tgt) * 100)}%)` : ""}${other ? ` · ${other} pcs of another style` : ""}${npt ? ` · NPT ${npt}m` : ""}${m.operator ? ` · ${m.operator}` : ""}`}
                      >
                        <div className={`relative mx-auto flex ${pillH} min-w-[32px] items-center justify-center rounded-md ${st === "now" ? "ring-2 ring-blue-400" : ""}`} style={paint}>
                          {st === "future" ? "" : shown}
                          {npt && metric !== "NPT min" ? <span className="absolute right-0.5 top-0 text-[8px]">⏸</span> : null}
                          {metric === "Output" && mach.bottleneck[h.hour] === m.mid && !n.mixed && st !== "future" ? <span className="absolute bottom-0 left-0.5 text-[8px]" title="Bottleneck this hour">▾</span> : null}
                        </div>
                      </td>
                    );
                  })}
                  {foldCol ? <td className="border-b border-slate-200 text-slate-300">{allHours ? "" : "·"}</td> : null}
                  <td className="border-b border-l border-slate-200 bg-slate-50 px-1.5 text-[12.5px] font-bold text-slate-800" title={n.mixed ? `${fmt(n.pcs)} pcs of this style · ${fmt(n.otherPcs)} pcs of another style on this machine` : `${Math.round(m.avg)} pcs/hr on average`}>
                    <span className="inline-flex items-center gap-0.5">
                      {fmt(n.pcs)}
                      {n.trend > 0 ? <ArrowUp className="h-3 w-3 text-emerald-600" /> : n.trend < 0 ? <ArrowDown className="h-3 w-3 text-rose-600" /> : null}
                    </span>
                  </td>
                  <td className={`border-b border-slate-200 px-1 leading-tight ${fromLayout ? "text-slate-700" : "italic text-slate-400"}`} title={`${fromLayout ? "Hour target from the line layout" : "Line hour target — this machine is not in a saved line layout"}: ${Math.round(n.hourTarget)}/hr × ${n.workedHrs.toFixed(1)} h worked${n.mixed ? " on this style (worked time shared by pieces)" : ""}`}>
                    {n.targetSoFar ? fmt(Math.round(n.targetSoFar)) : "—"}
                    {n.hourTarget ? <div className="text-[9px] font-normal text-slate-400">{Math.round(n.hourTarget)}/hr</div> : null}
                  </td>
                  <td className={`border-b border-slate-200 px-1 font-bold leading-tight ${n.gap == null ? "text-slate-300" : n.gap < 0 ? "text-rose-700" : "text-emerald-700"}`} title={n.gap == null ? "No target" : `${fmt(n.pcs)} pcs against a target of ${fmt(Math.round(n.targetSoFar))} so far — ${n.gap < 0 ? "behind" : "ahead"}`}>
                    {n.gap == null ? "—" : `${n.gap < 0 ? "−" : "+"}${fmt(Math.abs(Math.round(n.gap)))}`}
                    {n.gap != null ? <div className="text-[9px] font-semibold">{Math.round((n.pcs / n.targetSoFar) * 100)}%</div> : null}
                  </td>
                  <td className={`border-b border-slate-200 px-1 font-semibold ${n.eff != null ? effTone(n.eff) : "text-slate-300"}`} title={n.effTitle}>
                    {n.eff != null ? `${n.approx ? "~" : ""}${Math.round(n.eff)}` : "—"}
                  </td>
                  <td className="border-b border-slate-200 px-1.5 text-left" title={action}>
                    <span className={`whitespace-nowrap rounded-full px-1.5 py-0.5 text-[10px] font-bold ${pill.cls}`}>{pill.label}</span>
                    <div className="mt-0.5 line-clamp-3 w-[88px] whitespace-normal text-[9.5px] font-medium leading-[11px] text-slate-600">{action}</div>
                  </td>
                </tr>
              );
            })}
          </tbody>
          <tfoot className="sticky bottom-0 z-20">
            <tr className={`${cellText} font-bold`}>
              <td className="sticky left-0 z-30 border-r border-t-2 border-slate-300 bg-slate-100 px-2 py-1 text-left text-slate-700">{byStation ? <span className="block max-w-[var(--station-w)] truncate">TOTAL · {viewLabel}</span> : lineMode ? `TOTAL · ${listedRows.length} machine${listedRows.length === 1 ? "" : "s"} listed` : "LINE TOTAL"}</td>
              {visibleHours.map((h, i) => (
                <td key={h.hour} className="border-t-2 border-slate-300 bg-slate-100 px-0.5 text-slate-800">{metric === "Output" ? hourTotals[i] || "·" : "—"}</td>
              ))}
              {foldCol ? <td className="border-t-2 border-slate-300 bg-slate-100" /> : null}
              <td className="border-t-2 border-slate-300 bg-slate-200 px-1.5 text-slate-900">{fmt(lineTotal)}</td>
              <td className="border-t-2 border-slate-300 bg-slate-100 px-1 text-slate-700" title="Sum of the targets so far of the machines listed">{lineTarget ? fmt(Math.round(lineTarget)) : "—"}</td>
              <td className={`border-t-2 border-slate-300 bg-slate-100 px-1 ${lineGap < 0 ? "text-rose-700" : "text-emerald-700"}`}>{lineTarget ? `${lineGap < 0 ? "−" : "+"}${fmt(Math.abs(Math.round(lineGap)))}` : "—"}</td>
              <td className={`border-t-2 border-slate-300 bg-slate-100 px-1 ${footEff != null ? effTone(footEff) : "text-slate-300"}`} title={byStation ? "Earned minutes ÷ worked minutes of the stations listed, for the style shown" : "Earned minutes ÷ worked minutes over the machines that have a layout process"}>
                {footEff != null ? Math.round(footEff) : "—"}
              </td>
              <td className="border-t-2 border-slate-300 bg-slate-100 px-1.5 text-left text-[9.5px] font-semibold leading-tight text-slate-400"><div className="w-[88px]">▾ bottleneck of the hour</div></td>
            </tr>
          </tfoot>
        </table>
      </div>

      <details className="mt-2 text-xs leading-relaxed text-slate-600">
        <summary className="cursor-pointer font-semibold">How to read station output, targets and efficiency</summary>
        <p>Each row has its station, machine and the style it is sewing on one line, with the pieces of everything it sewed today. A machine stands under the style it <span className="font-semibold text-slate-500">scanned</span>: until its first scan of the day it is <span className="font-semibold text-slate-500">No style</span>, without a station or process (a line that sews one style lists every machine by that style&apos;s layout). The number on a style card is the machines on that style right now; <span className="font-semibold text-slate-500">All</span> adds the machines that signed out. Click a style above for the stations of its layout. That station list shows one style at a time: only the stations of its saved line layout (<span className="font-semibold text-slate-500">St</span> = station), each with its process and SMV, and only that style's pieces — click a style above to switch. A machine that sewed the style without being in its layout stays behind <span className="font-semibold text-slate-500">+ outside layout</span>; a grey 0 = the machine made another style in that hour. The other sort orders list every machine with all its styles.{" "}
        Each station lists who is on the machine — the one leading it (punched in now, most pieces) in full, the others as small faces beside the name (click them for everyone): <span className="font-semibold text-slate-500">Active</span> = punched into the machine now, <span className="font-semibold text-slate-500">Left</span> = signed out (in → out time, worked time and own pieces stay listed); a machine nobody is punched into is <span className="font-semibold text-slate-500">Inactive</span>; the skill badge is from the skill matrix for that process (✓ skilled · ≈ similar skill · ✕ no skill · ? not graded).{" "}
        The button at the end of a station's line <span className="font-semibold text-slate-500"><ClipboardCheck className="inline h-3 w-3 text-indigo-600" /> ▾</span> opens the person the Operation Bulletin assigns to it (<span className="font-semibold text-slate-500">Show assigned</span> opens every row): <span className="font-semibold text-slate-500">✓</span> = the same person is on the machine, a face ringed amber = at another machine, ringed red = no punch; <span className="font-semibold text-slate-500">+1 style</span> = the machine also sewed another style, listed in the opened row.{" "}
        <span className="font-semibold text-slate-500">Target</span> = hour target × hours worked so far; <span className="font-semibold text-slate-500">± Target</span> = total − target (red = behind, green = ahead).{" "}
        <span className="font-semibold text-slate-500">Eff%</span> = pieces × process SMV ÷ worked minutes, with the process, SMV and hour target of each machine taken from the saved line layout of the style it sewed.
        When a line sews more than one style, each style's pieces use that style's own layout. <span className="font-semibold">~</span> = part of the pieces have no layout SMV (estimate) ·
        <span className="italic"> italic target</span> = line hour target (machine not in a layout) · <span className="inline-block h-1.5 w-1.5 rounded-full bg-blue-500 align-middle" /> = style sewn now.{" "}
        The whole day's hours are on screen when they fit; <span className="font-semibold text-slate-500">◂</span> beside the last hour folds the hours to come away and gives the room to the people.
        </p>
      </details>

      {drawer ? <MachineDrawer drawer={drawer} D={D} onClose={() => setDrawer(null)} hours={hours} staffRows={staff?.machines?.[String(drawer.machine.mid)] || []} staffLoaded={!!staffMap} live={live} /> : null}
    </Panel>
  );
}

/** Side drawer: hour details, NPT events, quality summary for one machine. */
function MachineDrawer({ drawer, D, onClose, hours, staffRows = [], staffLoaded = false, live = false }) {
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
            <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-slate-500">Assigned · machine punch · skill</div>
            <div className="mb-3 overflow-x-auto rounded-lg bg-slate-50 px-2 py-1">
              <PeopleCell info={drawer.info} others={drawer.others} staffRows={staffRows} staffLoaded={staffLoaded} live={live} />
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
                    <span className="truncate font-semibold text-slate-800">{styleLabel(row)}</span>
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
