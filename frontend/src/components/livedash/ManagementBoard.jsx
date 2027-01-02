import { useState, useRef } from "react";
import { ArrowUpRight, Gauge, Timer, ShieldCheck, PackageCheck } from "lucide-react";
import { DASH } from "./config";
import { fmt } from "./ui";
import HourlyChart from "./HourlyChart";
import QualityPanel from "./QualityPanel";
import NptPanel from "./NptPanel";
import ActionAlerts from "./ActionAlerts";
import PerformersPanel from "./PerformersPanel";
import InsightsPanel from "./InsightsPanel";

const panel = "min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm";
const sub = "text-xs leading-5 text-slate-600";
const percent = (value, digits = 1) => value == null ? "—" : Number(value).toFixed(digits) + "%";

function Metric({ icon: Icon, title, value, note, children, onClick, tone = "text-slate-900" }) {
  return (
    <button type="button" onClick={onClick} className={panel + " flex flex-col text-left transition hover:border-teal-500"}>
      <span className="flex w-full items-center gap-2 text-xs font-semibold text-slate-600">
        <Icon size={17} />{title}<ArrowUpRight size={15} className="ml-auto" />
      </span>
      <strong className={"mt-2 text-3xl tracking-tight " + tone}>{value}</strong>
      <span className={sub}>{note}</span>
      <span className="mt-auto w-full pt-3 text-xs font-semibold text-slate-700">{children}</span>
    </button>
  );
}

function Records({ headers, rows }) {
  return (
    <div className="mt-3 max-h-80 overflow-auto">
      <table className="w-full whitespace-nowrap text-left text-xs text-slate-700">
        <thead className="sticky top-0 bg-slate-100"><tr>{headers.map(h => <th className="p-2" key={h}>{h}</th>)}</tr></thead>
        <tbody>{rows.map((row, i) => <tr key={i} className="border-b border-slate-100 hover:bg-teal-50">
          {row.map((cell, j) => <td key={j} className="p-2">{cell || (cell === 0 ? 0 : "—")}</td>)}
        </tr>)}</tbody>
      </table>
    </div>
  );
}

export default function ManagementBoard({ D, shift, rates, mach, alerts, insights, defects, chartRef, children }) {
  const [section, setSection] = useState("Stations");
  const [selected, setSelected] = useState("");
  const detail = useRef(null);
  const t = D.totals || {};
  const e = D.efficiency;
  const n = D.npt;
  const types = defects.data?.types || [];
  const rows = defects.data?.rows || [];
  const filtered = selected ? rows.filter(r => r.defect_name === selected) : rows;
  const gap = rates.output - rates.target;
  const ongoing = shift.isToday && rates.remainingHours > 0;
  const paceGap = rates.output - rates.expectedByNow;
  const high = t.checked > 0 && t.dhu_pct > DASH.DHU_LIMIT;
  const empty = defects.isError ? "Defect details unavailable" : defects.isLoading ? "Loading defects…" :
    t.defect > 0 ? "No type breakdown available" : "No defects recorded";
  function open(name, type = "") {
    setSelected(type);
    setSection(name);
    requestAnimationFrame(() => detail.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
  }
  return (
    <div className="space-y-3 tabular-nums">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-[1.35fr_1fr_1fr_1fr]">
        <button type="button" onClick={() => document.getElementById("sec-hourly")?.scrollIntoView({behavior:"smooth"})}
          className="rounded-2xl bg-slate-900 p-4 text-left text-white shadow-sm hover:bg-slate-800">
          <span className="flex items-center gap-2 text-xs font-semibold text-slate-200"><PackageCheck size={17}/>Production · QC passed<ArrowUpRight size={15} className="ml-auto"/></span>
          <span className="mt-2 flex flex-wrap items-baseline gap-2">
            <strong className="text-3xl tracking-tight">{fmt(t.output)}</strong>
            <span className="text-sm text-slate-300">/ {t.target > 0 ? fmt(t.target) : "—"} target</span>
            <b className="ml-auto text-lg text-teal-300">{t.target > 0 ? percent(t.ach_pct) : "—"}</b>
          </span>
          <span className="my-3 block h-1.5 overflow-hidden rounded bg-slate-700"><span className="block h-full rounded bg-teal-400" style={{width: Math.min(100, t.ach_pct || 0) + "%"}}/></span>
          <span className="text-xs text-slate-200">{ongoing && rates.expectedByNow > 0
            ? paceGap === 0 ? "On pace" : fmt(Math.abs(paceGap)) + (paceGap > 0 ? " pcs ahead of pace" : " pcs behind pace")
            : !rates.target ? "No daily target" : gap === 0 ? "Target met" :
            fmt(Math.abs(gap)) + (gap > 0 ? " pcs above target" : " pcs to target")}</span>
        </button>
        <Metric icon={ShieldCheck} title="Quality · DHU" value={t.checked ? percent(t.dhu_pct, 2) : "—"}
          tone={!t.checked ? "text-slate-500" : high ? "text-rose-700" : "text-emerald-700"}
          note={(t.checked ? high ? "Above" : "Within" : "No checks ·") + " " + DASH.DHU_LIMIT + "% limit"}
          onClick={() => open("Quality")}>
          {fmt(t.defect)} defects · {fmt(t.checked)} checked
        </Metric>
        <Metric icon={Gauge} title="Line efficiency" value={e?.avail_min > 0 ? percent(e.pct) : "—"}
          note={e?.avail_min > 0 ? fmt(e.earned_min) + " earned · " + fmt(e.avail_min) + " available min" : "No available minutes"}
          onClick={() => open("Stations")}>
          Machine efficiency · {percent(D.machine_eff_summary?.eff_pct)}
        </Metric>
        <Metric icon={Timer} title="Non-productive time" value={n ? fmt(n.total_minutes) + " min" : "—"}
          tone={n?.open_events ? "text-rose-700" : "text-slate-900"}
          note={n ? n.events + (n.events === 1 ? " event" : " events") + " · " + n.open_events + " running" : "NPT unavailable"}
          onClick={() => open("NPT")}>
          {n?.categories?.[0]?.category || (n ? "No recorded stops" : "—")}
        </Metric>
      </div>
      <div className="grid gap-3 lg:grid-cols-[minmax(0,2fr)_minmax(285px,1fr)]">
        <div className={panel}>
          <HourlyChart management D={D} shift={shift} rates={rates} chartRef={chartRef}/>
          <div className={"flex flex-wrap justify-between gap-x-3 border-t pt-2 " + sub}>
            <span>Target <b>{rates.hourTarget ? fmt(rates.hourTarget) + " pcs/hr" : "—"}</b></span>
            <span>Average <b>{fmt(rates.currentAvgRate)} pcs/hr</b></span>
            {ongoing && rates.target > 0 && <><span>Required <b>{fmt(rates.requiredRate)} pcs/hr</b></span><span>Projected <b>{fmt(rates.projectedEOD)} pcs</b></span></>}
            <span>{shift.elapsedHrs.toFixed(1)} of {shift.totalHrs} planned hours</span>
          </div>
        </div>
        <section className={panel + " flex flex-col"}>
          <div className="flex items-center justify-between gap-2">
            <h2 className="font-bold text-slate-900">Defect breakdown</h2>
            <button className="text-xs font-bold text-teal-700 hover:underline" onClick={() => open("Quality")}>View all →</button>
          </div>
          <div className={"mb-3 " + sub}>{fmt(t.passed)} passed · {fmt(t.reject)} rejected · RFT {t.checked ? percent(t.rft_pct) : "—"}</div>
          {types.slice(0,5).map(({name, pcs}) => (
            <button key={name} className="mb-2.5 text-left text-xs hover:text-teal-800" onClick={() => open("Quality", name)}>
              <span className="flex justify-between gap-3"><span className="truncate" title={name}>{name}</span><b>{fmt(pcs)}</b></span>
              <span className="mt-1 block h-1.5 rounded bg-slate-100"><span className="block h-full rounded bg-rose-500" style={{width: (100 * pcs / Math.max(1,types[0].pcs)) + "%"}}/></span>
            </button>
          ))}
          {!types.length && <p className={sub}>{empty}</p>}
          <div className={"mt-auto border-t pt-2 " + sub}>DHU = defects per 100 units checked</div>
        </section>
      </div>
      <div ref={detail} className="scroll-mt-4 space-y-3">
        <div className="no-print flex flex-wrap gap-1 rounded-xl border bg-white p-1.5">
          {["Stations", "Quality", "NPT", "Alerts", "People & insights"].map(name =>
            <button key={name} type="button" aria-pressed={section === name} onClick={() => { setSection(name); setSelected(""); }}
              className={"rounded-lg px-3 py-2 text-xs font-bold " + (section === name ? "bg-teal-700 text-white" : "text-slate-600 hover:bg-slate-100")}>
              {name === "Stations" ? "Stations & machines" : name}
              {name === "Alerts" && " (" + alerts.length + ")"}
            </button>)}
          <span className="ml-auto self-center px-2 text-xs text-slate-600">{fmt(t.active_stations)} / {fmt(t.station_count)} active stations</span>
        </div>
        <div className={section === "Stations" ? "" : "hidden print:block"}>{children}</div>
        {section === "Quality" && <>
          <section className={panel}>
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="font-bold">Defect details</h2>
              <select aria-label="Defect type" value={selected} className="max-w-full rounded-lg border p-2 text-xs" onChange={event => setSelected(event.target.value)}>
                <option value="">All types</option>{types.map(t => <option key={t.name}>{t.name}</option>)}
              </select>
              <span className={sub}>{fmt(filtered.reduce((sum,r) => sum + Number(r.pcs),0))} pcs listed · RFT target {DASH.RFT_TARGET}% · Reject {t.checked ? percent(t.reject_pct,2) : "—"}</span>
            </div>
            {filtered.length ? <Records headers={["Defect","Pcs","Process","Style","Bundle","First hour","Machine","Operator ID"]}
              rows={filtered.map(r => [r.defect_name,r.pcs,r.process,r.style,r.bundle_id,r.hour,r.machin_code || r.machin_id,r.operator_id])}/> : <p className={sub}>{selected ? "No matching records" : empty}</p>}
          </section>
          <QualityPanel D={D} defectTypes={types}/>
        </>}
        {section === "NPT" && <><NptPanel D={D}/>
          {!!n?.rows?.length && <section className={panel}><h2 className="font-bold">Stop details</h2>
            <Records headers={["Machine","Category","Reason","Start","End","Minutes"]} rows={n.rows.map(r => [r.machin_id,r.category,r.reason,r.start_at,r.is_open ? "Running" : r.stop_at,r.minutes])}/>
          </section>}
        </>}
        <div className={section === "Alerts" ? "" : "hidden"}><ActionAlerts alerts={alerts}/></div>
        {section === "People & insights" && <div className="grid gap-3 lg:grid-cols-2"><PerformersPanel mach={mach}/><InsightsPanel insights={insights}/></div>}
      </div>
    </div>
  );
}
