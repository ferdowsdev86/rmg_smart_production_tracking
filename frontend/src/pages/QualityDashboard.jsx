import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import ReactECharts from "echarts-for-react";
import {
  AlertOctagon,
  AlertTriangle,
  ArrowLeft,
  BadgeCheck,
  ChevronDown,
  ClipboardCheck,
  FileBarChart,
  Info,
  Printer,
  Route,
  ShieldCheck,
  UserRound,
  Wrench,
  X,
} from "lucide-react";

import api from "../lib/api";
import { useAuthStore } from "../store/useAuthStore";
import { BRAND_BLUE, RAG_COLORS } from "../components/livedash/config";
import { Card, Panel, RagPill, fmt } from "../components/livedash/ui";

/**
 * Quality Dashboard — the quality manager's view of the day: QC pass against
 * the hourly target, pass rate and DHU, which defects, who made them and the
 * likely reason — click a number in the operator × defect table for the cause
 * and the steps to take.
 */

const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

// 4M cause groups — fixed colour per group (identity), always shown with its label
const CAUSE = {
  operator: { color: "#257de0", short: "Operator" },
  machine: { color: "#f47230", short: "Machine" },
  method: { color: "#00b894", short: "Method" },
  material: { color: "#f2a600", short: "Material" },
  unknown: { color: "#94a3b8", short: "Not recorded" },
  station: { color: "#00b894", short: "Station" },
  time: { color: "#6a4ce2", short: "Timing" },
  info: { color: "#94a3b8", short: "Note" },
};
const INK = "#0f172a";
const MUTED = "#64748b";
const GRID = "#eef2f7";
const AXIS = {
  axisLine: { lineStyle: { color: "#cbd5e1" } },
  axisTick: { show: false },
  axisLabel: { color: MUTED, fontSize: 10 },
  splitLine: { lineStyle: { color: GRID } },
};
const PRIORITY = {
  high: { rag: "red", label: "High", Icon: AlertOctagon },
  medium: { rag: "amber", label: "Medium", Icon: AlertTriangle },
  low: { rag: "grey", label: "Low", Icon: Info },
};
const pct = (v, d = 1) => `${Number(v || 0).toFixed(d)}%`;

function CauseChip({ kind, label }) {
  const c = CAUSE[kind] || CAUSE.info;
  return (
    <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-700">
      <span className="h-2 w-2 rounded-full" style={{ background: c.color }} />
      {label || c.short}
    </span>
  );
}

export default function QualityDashboard() {
  const token = useAuthStore((s) => s.accessToken);
  const unitId = useAuthStore((s) => s.unitId);
  const [date, setDate] = useState(today());
  const [line, setLine] = useState("all");
  const [causePick, setCausePick] = useState(null); // 4M group opened in "Where the cause sits"

  const q = useQuery({
    queryKey: ["quality-dashboard", String(unitId), date, line],
    queryFn: () =>
      api.get("/automation/quality/dashboard/", { params: { date, line, days: 14 } }).then((r) => r.data),
    enabled: !!token,
    refetchInterval: date === today() ? 30000 : false,
    placeholderData: keepPreviousData,
  });
  const D = q.data;

  if (q.isLoading) {
    return <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">Loading the quality dashboard…</div>;
  }
  if (q.isError || !D) {
    return <div className="rounded-xl bg-rose-50 p-6 text-sm text-rose-700 ring-1 ring-rose-200">Could not load the quality dashboard.</div>;
  }

  const K = D.kpi;
  const L = D.limits;
  const empty = !K.checked;
  const verdict =
    empty ? { rag: "grey", label: "No QC data" }
    : K.dhu_rag === "red" ? { rag: "red", label: "Critical" }
    : K.dhu_rag === "amber" || K.pass_rag !== "green" ? { rag: "amber", label: "Needs attention" }
    : { rag: "green", label: "On target" };

  return (
    <div className="space-y-3">
      <style>{`@media print {
        @page { size: A4 landscape; margin: 8mm; }
        body { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
        aside, nav, .no-print { display: none !important; }
      }`}</style>

      {/* header */}
      <div className="flex flex-wrap items-center gap-2">
        <Link to="/" className="no-print inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[12px] font-semibold text-slate-700 hover:bg-slate-50">
          <ArrowLeft className="h-3.5 w-3.5" /> Floor Dashboard
        </Link>
        <Link to="/sewing-line" className="no-print inline-flex items-center gap-1 rounded-lg border border-blue-600 bg-blue-600 px-2 py-1.5 text-[12px] font-semibold text-white hover:bg-blue-700" title="Line monitoring: every machine's hour target, achieved, WIP and NPT, and where the bottleneck is">
          <Route className="h-3.5 w-3.5" /> Line Monitoring
        </Link>
        <h1 className="flex items-center gap-1.5 text-base font-bold leading-tight text-slate-900 sm:text-lg">
          <ShieldCheck className="h-5 w-5 text-primary" /> Quality Dashboard
        </h1>
        <span className="rounded-md bg-slate-800 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-white">Line {D.line_label}</span>
        {D.is_today ? (
          <span className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-500">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" /> Live · 30s
          </span>
        ) : null}
        <div className="no-print ml-auto flex flex-wrap items-center gap-1.5">
          {D.lines.length > 1 ? (
            <select value={line} onChange={(e) => setLine(e.target.value)} className="rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[12px]">
              <option value="all">All lines</option>
              {D.lines.map((l) => <option key={l.line} value={l.line}>Line {l.label}</option>)}
            </select>
          ) : null}
          <input type="date" value={date} max={today()} onChange={(e) => setDate(e.target.value || today())} className="rounded-lg border border-slate-200 px-2 py-1.5 text-[12px]" />
          <Link to="/quality-check" className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[12px] font-semibold text-slate-700 hover:bg-slate-50">
            <ClipboardCheck className="h-3.5 w-3.5" /> Quality Check
          </Link>
          <Link to="/reports" className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[12px] font-semibold text-slate-700 hover:bg-slate-50">
            <FileBarChart className="h-3.5 w-3.5" /> Reports
          </Link>
          <button type="button" onClick={() => window.print()} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[12px] font-semibold text-slate-700 hover:bg-slate-50">
            <Printer className="h-3.5 w-3.5" /> Print
          </button>
        </div>
      </div>

      {/* verdict */}
      <Card rag={verdict.rag}>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <RagPill rag={verdict.rag}>{verdict.label}</RagPill>
          {empty ? (
            <span className="text-[13px] text-slate-600">No piece has been quality-checked on this date yet.</span>
          ) : (
            <span className="text-[13px] text-slate-700">
              DHU <b>{pct(K.dhu_pct, 2)}</b> against a {L.dhu_limit}% target · pass rate <b>{pct(K.pass_pct)}</b> against {L.pass_target}% ·{" "}
              <b>{fmt(K.passed)}</b> pcs passed{K.expected_by_now ? <> of {fmt(K.expected_by_now)} expected {D.is_today ? "by now" : "for the day"}</> : null}
              {K.pending ? <> · <b>{fmt(K.pending)}</b> pcs waiting for repair</> : null}
            </span>
          )}
          {D.styles_planned?.length ? <span className="ml-auto text-[11px] text-slate-500">Style: {D.styles_planned.join(", ")}</span> : null}
        </div>
      </Card>

      {/* KPI tiles */}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Kpi
          label="QC pass vs target"
          value={fmt(K.passed)}
          rag={!K.expected_by_now ? "grey" : K.ach_pct >= 95 ? "green" : K.ach_pct >= 80 ? "amber" : "red"}
          sub={K.expected_by_now ? `${pct(K.ach_pct, 0)} of ${fmt(K.expected_by_now)} expected` : "No ERP target for this date"}
          foot={K.target_qty ? `Day target ${fmt(K.target_qty)} · ${fmt(K.hour_target)}/hr` : ""}
        />
        <Kpi label="Pass rate" value={empty ? "—" : pct(K.pass_pct)} rag={K.pass_rag} sub={`Target ${L.pass_target}%`} foot={prev(K.prev_days, `${pct(K.prev_pass_pct)} over the previous ${K.prev_days} days`)} />
        <Kpi label="DHU" value={empty ? "—" : pct(K.dhu_pct, 2)} rag={K.dhu_rag} sub={`Target ≤ ${L.dhu_limit}% · red above ${L.dhu_amber}%`} foot={prev(K.prev_days, `${pct(K.prev_dhu_pct, 2)} over the previous ${K.prev_days} days`)} />
        <Kpi label="Defects found" value={fmt(K.defect)} rag={!K.defect ? "green" : K.pending ? "amber" : "grey"} sub={`${fmt(K.repaired)} repaired · ${fmt(K.pending)} pending`} foot={K.defect ? `${pct(K.repair_pct, 0)} repaired` : ""} />
        <Kpi label="Reject" value={fmt(K.reject)} rag={K.reject ? "red" : "green"} sub={`${pct(K.reject_pct, 2)} of checked`} />
        <Kpi label="Checked" value={fmt(K.checked)} rag="grey" sub="Pieces inspected (re-checks included)" />
      </div>

      {empty ? null : (
        <>
          <HourlyPanel D={D} />

          <div className="grid gap-3 xl:grid-cols-3">
            <div className="xl:col-span-2"><DefectPareto D={D} picked={causePick} /></div>
            <CauseSplit D={D} picked={causePick} onPick={setCausePick} />
          </div>

          <DefectMatrix D={D} />

          <div className="grid gap-3 xl:grid-cols-3">
            <MachinePanel D={D} />
            <StylePanel D={D} />
            <TrendPanel D={D} />
          </div>
        </>
      )}
    </div>
  );
}

const prev = (days, text) => (days ? text : "No earlier QC data");

function Kpi({ label, value, sub, foot, rag }) {
  return (
    <Card rag={rag}>
      <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">{label}</div>
      <div className="mt-0.5 text-2xl font-bold tabular-nums text-slate-900">{value}</div>
      <div className="text-[11px] text-slate-600">{sub}</div>
      {foot ? <div className="mt-0.5 text-[10px] text-slate-400">{foot}</div> : null}
    </Card>
  );
}

// ------------------------------------------------------------------ hourly

function HourlyPanel({ D }) {
  const H = D.hourly;
  const L = D.limits;
  const passOpt = useMemo(
    () => ({
      grid: { left: 40, right: 16, top: 28, bottom: 22 },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
      legend: { top: 0, right: 0, itemWidth: 12, itemHeight: 8, textStyle: { fontSize: 10, color: MUTED } },
      xAxis: { type: "category", data: H.map((h) => h.label), ...AXIS, splitLine: { show: false } },
      yAxis: { type: "value", name: "pcs", nameTextStyle: { color: MUTED, fontSize: 10 }, ...AXIS },
      series: [
        { name: "QC passed", type: "bar", barMaxWidth: 26, itemStyle: { color: BRAND_BLUE, borderRadius: [4, 4, 0, 0] }, data: H.map((h) => h.passed) },
        { name: "Hour target", type: "line", step: "middle", symbol: "none", lineStyle: { color: INK, width: 2, type: "dashed" }, itemStyle: { color: INK }, data: H.map((h) => h.target || null) },
      ],
    }),
    [H],
  );
  const dhuOpt = useMemo(
    () => ({
      grid: { left: 40, right: 16, top: 14, bottom: 22 },
      tooltip: { trigger: "axis", valueFormatter: (v) => (v == null ? "—" : `${Number(v).toFixed(2)}%`) },
      xAxis: { type: "category", data: H.map((h) => h.label), ...AXIS, splitLine: { show: false } },
      yAxis: { type: "value", ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: "{value}%" } },
      series: [
        {
          name: "DHU",
          type: "line",
          connectNulls: false,
          symbol: "circle",
          symbolSize: 8,
          lineStyle: { color: BRAND_BLUE, width: 2 },
          itemStyle: { color: BRAND_BLUE, borderColor: "#fff", borderWidth: 2 },
          data: H.map((h) => (h.checked ? h.dhu_pct : null)),
          markLine: {
            symbol: "none",
            silent: true,
            label: { fontSize: 10, color: MUTED, position: "insideEndTop" },
            data: [
              { yAxis: L.dhu_limit, name: "target", lineStyle: { color: RAG_COLORS.green.dot, type: "dashed" }, label: { formatter: `Target ${L.dhu_limit}%` } },
              { yAxis: L.dhu_amber, name: "red", lineStyle: { color: RAG_COLORS.red.dot, type: "dashed" }, label: { formatter: `Red limit ${L.dhu_amber}%` } },
            ],
          },
        },
      ],
    }),
    [H, L],
  );

  return (
    <Panel title="Hour by hour — QC pass against target, and DHU">
      <div className="grid gap-3 xl:grid-cols-2">
        <div>
          <div className="text-[11px] font-semibold text-slate-500">Pieces passed by QC each hour vs the line&apos;s hour target</div>
          <ReactECharts option={passOpt} style={{ height: 210 }} notMerge />
        </div>
        <div>
          <div className="text-[11px] font-semibold text-slate-500">DHU % each hour (defects per 100 checked)</div>
          <ReactECharts option={dhuOpt} style={{ height: 210 }} notMerge />
        </div>
      </div>
      <div className="mt-1 overflow-x-auto">
        <table className="min-w-full text-center text-[12px] tabular-nums">
          <thead>
            <tr className="text-[10px] uppercase tracking-wide text-slate-500">
              <th className="px-2 py-1 text-left">Hour</th>
              {H.map((h) => <th key={h.hour} className="px-2 py-1 font-semibold">{h.label}{h.overtime ? " OT" : ""}</th>)}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            <HourRow label="Target" H={H} cell={(h) => (h.target ? fmt(h.target) : "—")} />
            <HourRow label="QC passed" H={H} cell={(h) => fmt(h.passed)} bold />
            <HourRow
              label="Gap"
              H={H}
              cell={(h) => (!h.target || !h.complete ? "—" : h.gap >= 0 ? `+${h.gap}` : h.gap)}
              cls={(h) => (!h.target || !h.complete ? "text-slate-400" : h.gap >= 0 ? "text-emerald-700" : "text-rose-700 font-semibold")}
            />
            <HourRow label="Checked" H={H} cell={(h) => fmt(h.checked)} />
            <HourRow label="Defects" H={H} cell={(h) => fmt(h.defect)} />
            <HourRow
              label="DHU %"
              H={H}
              cell={(h) => (h.checked ? h.dhu_pct.toFixed(1) : "—")}
              cls={(h) => (!h.checked ? "text-slate-400" : h.dhu_pct > L.dhu_amber ? "bg-rose-50 font-semibold text-rose-700" : h.dhu_pct > L.dhu_limit ? "bg-amber-50 text-amber-700" : "text-emerald-700")}
            />
            <HourRow label="Pass %" H={H} cell={(h) => (h.checked ? h.pass_pct.toFixed(0) : "—")} />
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function HourRow({ label, H, cell, cls, bold }) {
  return (
    <tr>
      <td className="whitespace-nowrap px-2 py-1 text-left text-[11px] font-semibold text-slate-600">{label}</td>
      {H.map((h) => (
        <td key={h.hour} className={`px-2 py-1 ${cls ? cls(h) : bold ? "font-semibold text-slate-900" : "text-slate-700"}`}>{cell(h)}</td>
      ))}
    </tr>
  );
}

// ------------------------------------------------------------------ defects

function DefectPareto({ D, picked }) {
  const types = D.defect_types;
  // a cause group opened on the right keeps its defect types and fades the rest
  const focus = picked && types.some((t) => t.category === picked) ? picked : null;
  const max = Math.max(...types.map((t) => t.qty), 1);
  return (
    <Panel title="Defects — which types make most of the problem" right={<span className="text-[11px] text-slate-500">Largest first · running total on the right</span>}>
      {types.length === 0 ? (
        <p className="py-4 text-center text-sm text-slate-500">No defect type recorded.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="min-w-full text-[12px]">
            <thead>
              <tr className="text-left text-[10px] uppercase tracking-wide text-slate-500">
                <th className="px-2 py-1">Defect</th>
                <th className="px-2 py-1">Cause group</th>
                <th className="w-[34%] px-2 py-1">Pieces</th>
                <th className="px-2 py-1 text-right">Share</th>
                <th className="px-2 py-1 text-right">Running</th>
                <th className="px-2 py-1 text-right" title="Defects of this type per 100 checked pieces: today, and over the previous days">Per 100 (prev.)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {types.map((t) => {
                const vital = t.cum_pct - t.share_pct < 80;
                const up = t.prev_per_100 > 0 && t.per_100 > t.prev_per_100 * 1.3;
                return (
                  <tr key={`${t.sl}-${t.code}`} title={`Usual cause: ${t.cause}. First step: ${t.action}.`} className={focus && t.category !== focus ? "opacity-35" : ""}>
                    <td className="px-2 py-1.5">
                      <span className="mr-1.5 rounded bg-slate-100 px-1 py-0.5 text-[10px] font-semibold text-slate-600">{t.code || "—"}</span>
                      <span className={vital ? "font-semibold text-slate-900" : "text-slate-700"}>{t.name}</span>
                    </td>
                    <td className="px-2 py-1.5"><CauseChip kind={t.category} label={t.category_label} /></td>
                    <td className="px-2 py-1.5">
                      <div className="flex items-center gap-2">
                        <div className="h-3 flex-1 rounded bg-slate-100">
                          <div className="h-3 rounded" style={{ width: `${(t.qty / max) * 100}%`, background: vital ? BRAND_BLUE : "#b6c8e6" }} />
                        </div>
                        <span className="w-8 text-right font-semibold tabular-nums text-slate-900">{t.qty}</span>
                      </div>
                    </td>
                    <td className="px-2 py-1.5 text-right tabular-nums text-slate-700">{pct(t.share_pct, 0)}</td>
                    <td className="px-2 py-1.5 text-right tabular-nums text-slate-500">{pct(t.cum_pct, 0)}</td>
                    <td className={`px-2 py-1.5 text-right tabular-nums ${up ? "font-semibold text-rose-700" : "text-slate-700"}`}>
                      {t.per_100.toFixed(2)} <span className="font-normal text-slate-400">({t.prev_per_100.toFixed(2)})</span>{up ? " ↑" : ""}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-1 text-[11px] text-slate-500">Dark bars are the few types that add up to about 80% of all defects — fix these first. ↑ = clearly higher than the previous days.</p>
        </div>
      )}
    </Panel>
  );
}

function CauseSplit({ D, picked, onPick }) {
  const rows = D.cause_split.filter((c) => c.qty > 0);
  const total = rows.reduce((a, c) => a + c.qty, 0);
  const open = rows.some((c) => c.category === picked) ? picked : null;
  const toggle = (cat) => onPick(open === cat ? null : cat);
  return (
    <Panel title="Where the cause sits (4M)" right={<span className="text-[11px] text-slate-500">Click a group to see its defects</span>}>
      {!total ? (
        <p className="py-4 text-center text-sm text-slate-500">No defect type recorded.</p>
      ) : (
        <>
          <div className="flex h-5 w-full gap-0.5 overflow-hidden rounded">
            {rows.map((c) => (
              <button
                key={c.category}
                type="button"
                onClick={() => toggle(c.category)}
                aria-label={`${c.label}: ${c.qty} defects, ${pct(c.share_pct, 0)}`}
                title={`${c.label}: ${c.qty} (${pct(c.share_pct, 0)})`}
                className={`h-full transition-opacity ${open && open !== c.category ? "opacity-30" : ""}`}
                style={{ width: `${c.share_pct}%`, background: CAUSE[c.category].color }}
              />
            ))}
          </div>
          <ul className="mt-2 space-y-1">
            {D.cause_split.map((c) => {
              const isOpen = open === c.category;
              const head = (
                <>
                  <span className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: CAUSE[c.category].color }} />
                  <span className="flex-1 text-slate-700">
                    <span className="font-semibold text-slate-900">{c.label}</span>
                    <span className="block text-[10px] text-slate-500">Owner: {c.owner}</span>
                  </span>
                  <span className="tabular-nums text-slate-500">{c.qty}</span>
                  <span className="w-10 text-right font-bold tabular-nums text-slate-900">{pct(c.share_pct, 0)}</span>
                </>
              );
              return (
                <li key={c.category} className={`rounded-lg ${isOpen ? "bg-slate-50 ring-1 ring-slate-200" : ""}`}>
                  {c.qty ? (
                    <button
                      type="button"
                      onClick={() => toggle(c.category)}
                      aria-expanded={isOpen}
                      className="flex w-full items-center gap-2 rounded-lg px-1.5 py-1 text-left text-[12px] hover:bg-slate-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                    >
                      {head}
                      <ChevronDown className={`h-4 w-4 shrink-0 text-slate-400 transition-transform ${isOpen ? "rotate-180" : ""}`} />
                    </button>
                  ) : (
                    <div className="flex items-center gap-2 px-1.5 py-1 text-[12px] opacity-60">
                      {head}
                      <span className="h-4 w-4 shrink-0" />
                    </div>
                  )}
                  {isOpen ? <CauseDefects D={D} c={c} /> : null}
                </li>
              );
            })}
          </ul>
          {D.untyped_defects ? <p className="mt-2 text-[11px] text-amber-700">{D.untyped_defects} defects were saved without a defect type and are not in this split.</p> : null}
          <p className="mt-2 text-[11px] text-slate-500">Each defect type is placed in the group that usually causes it (standard sewing-defect reference).</p>
        </>
      )}
    </Panel>
  );
}

// The defect types behind one 4M group: how many, their share of the group,
// what usually causes each and the first step to take.
function CauseDefects({ D, c }) {
  const types = D.defect_types.filter((t) => t.category === c.category);
  const max = Math.max(...types.map((t) => t.qty), 1);
  return (
    <div className="border-t border-slate-200 px-2 pb-2 pt-1.5">
      <p className="text-[11px] text-slate-600">
        <b className="text-slate-900">{types.length}</b> defect type{types.length === 1 ? "" : "s"} · <b className="text-slate-900">{c.qty}</b> defects · % is the share inside this group
      </p>
      <ul className="mt-1.5 space-y-2">
        {types.map((t) => (
          <li key={`${t.sl}-${t.code}`} className="text-[12px]">
            <div className="flex items-center gap-2">
              <span className="shrink-0 rounded bg-white px-1 py-0.5 text-[10px] font-semibold text-slate-600 ring-1 ring-slate-200">{t.code || "—"}</span>
              <span className="min-w-0 flex-1 font-semibold text-slate-900">{t.name}</span>
              <span className="tabular-nums font-semibold text-slate-900">{t.qty}</span>
              <span className="w-9 text-right tabular-nums text-slate-500">{pct((t.qty / c.qty) * 100, 0)}</span>
            </div>
            <div className="mt-1 h-1.5 rounded bg-slate-200">
              <div className="h-1.5 rounded" style={{ width: `${(t.qty / max) * 100}%`, background: CAUSE[c.category].color }} />
            </div>
            <p className="mt-1 text-[11px] leading-snug text-slate-600">
              <span className="font-semibold text-slate-700">Usual cause:</span> {t.cause}.{" "}
              <span className="font-semibold text-slate-700">First step:</span> {t.action}.
            </p>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ------------------------------------------------------------------ operator x defect

function DefectMatrix({ D }) {
  const types = D.defect_types.slice(0, 12);
  const rows = D.operators.filter((o) => o.defect_types_qty > 0);
  const [picked, setPicked] = useState(null); // {key, sl}
  const max = Math.max(1, ...rows.flatMap((o) => types.map((t) => o.types[String(t.sl)] || 0)));
  // one hue, light to dark, for the count in each cell
  const tint = (v) => `rgba(42, 102, 196, ${0.12 + 0.78 * (v / max)})`;

  const operator = picked ? rows.find((o) => o.key === picked.key) : null;
  const cell = operator ? operator.cells[picked.sl] : null;

  return (
    <Panel
      title="Operator × defect type — who made which mistake"
      right={<span className="text-[11px] font-semibold text-slate-600">Click a number to see why and exactly what to do</span>}
    >
      {!types.length || !rows.length ? (
        <p className="py-4 text-center text-sm text-slate-500">No defect type recorded.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="min-w-full border-separate border-spacing-0.5 text-[11px]">
            <thead>
              <tr>
                <th className="px-2 py-1 text-left text-[10px] uppercase tracking-wide text-slate-500">Operator · station</th>
                {types.map((t) => (
                  <th key={t.sl} title={t.name} className="max-w-[92px] px-1 py-1 text-center align-bottom text-[10px] font-semibold leading-tight text-slate-600">
                    {t.name.length > 22 ? `${t.name.slice(0, 20)}…` : t.name}
                  </th>
                ))}
                <th className="px-2 py-1 text-right text-[10px] uppercase tracking-wide text-slate-500">Total</th>
                <th className="px-2 py-1 text-right text-[10px] uppercase tracking-wide text-slate-500">Checked</th>
                <th className="px-2 py-1 text-right text-[10px] uppercase tracking-wide text-slate-500">DHU</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((o) => (
                <tr key={o.key}>
                  <td className="whitespace-nowrap px-2 py-1 text-slate-800">
                    <span className="font-semibold">{o.operator_name || "Not identified"}</span>
                    <span className="text-slate-500"> · {o.machin_id || "—"}</span>
                  </td>
                  {types.map((t) => {
                    const sl = String(t.sl);
                    const v = o.types[sl] || 0;
                    const on = picked && picked.key === o.key && picked.sl === sl;
                    return (
                      <td key={t.sl} className="p-0 text-center">
                        {v ? (
                          <button
                            type="button"
                            onClick={() => setPicked(on ? null : { key: o.key, sl })}
                            title={`${o.operator_name || "Station " + o.machin_id}: ${t.name} — ${v}. Click for the cause and the action.`}
                            className={`h-7 w-full min-w-[44px] rounded font-semibold tabular-nums transition hover:ring-2 hover:ring-slate-400 ${on ? "ring-2 ring-slate-900" : ""}`}
                            style={{ background: tint(v), color: v / max > 0.55 ? "#fff" : INK }}
                          >
                            {v}
                          </button>
                        ) : null}
                      </td>
                    );
                  })}
                  <td className="px-2 py-1 text-right font-bold tabular-nums text-slate-900">{o.defect_types_qty}</td>
                  <td className="px-2 py-1 text-right tabular-nums text-slate-600">{fmt(o.checked)}</td>
                  <td className={`px-2 py-1 text-right font-semibold tabular-nums ${RAG_COLORS[o.dhu_rag]?.text || "text-slate-600"}`}>{pct(o.dhu_pct, 1)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-1 text-[11px] text-slate-500">
            Darker = more pieces. A defect is counted on the station where the bundle was scanned.
          </p>
        </div>
      )}
      {operator && cell ? <CellAction D={D} o={operator} c={cell} onClose={() => setPicked(null)} /> : null}
    </Panel>
  );
}

/** What to do about one operator's one defect type — opened from the matrix. */
function CellAction({ D, o, c, onClose }) {
  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const p = PRIORITY[c.priority] || PRIORITY.low;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-900/50 p-3 sm:p-6" onClick={onClose}>
      <div role="dialog" aria-modal="true" className="w-full max-w-3xl rounded-xl bg-white shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between gap-3 border-b border-slate-200 px-4 py-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-semibold text-slate-600">{c.code || "—"}</span>
              <h3 className="text-base font-bold text-slate-900">{c.name}</h3>
              <span className="text-base font-bold tabular-nums text-slate-900">× {c.qty}</span>
              <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold ${RAG_COLORS[p.rag].bg} ${RAG_COLORS[p.rag].text}`}>
                <p.Icon className="h-3 w-3" /> {p.label} priority
              </span>
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[12px] text-slate-600">
              <span className="inline-flex items-center gap-1 font-semibold text-slate-900">
                <UserRound className="h-3.5 w-3.5 text-slate-400" /> {o.operator_name || "Operator not identified"}
              </span>
              {o.operator_id ? <span>ID {o.operator_id}</span> : null}
              {o.designation ? <span>{o.designation}</span> : null}
              <span>Station {o.machin_id || "—"} {o.machine_type}</span>
            </div>
          </div>
          <button type="button" onClick={onClose} title="Close" className="rounded-lg border border-slate-200 p-1.5 text-slate-600 hover:bg-slate-50">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-3 p-4">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Fact label="Of this operator's defects" value={pct(c.share_of_operator_pct, 0)} />
            <Fact label={`Of the line's ${c.name}`} value={`${pct(c.share_of_line_type_pct, 0)} (${c.qty} of ${c.line_type_qty})`} />
            <Fact label="Operator DHU today" value={`${pct(o.dhu_pct, 1)} on ${fmt(o.checked)} checked`} />
            <Fact label="Found at QC in" value={c.hours.map((h) => `${h.label} (${h.qty})`).join(", ") || "—"} />
          </div>

          <div>
            <div className="mb-1 flex items-center gap-2 text-[11px] font-bold uppercase tracking-wide text-slate-500">
              Why it most likely happened <CauseChip kind={c.category} label={c.category_label} />
            </div>
            <ul className="space-y-1 rounded-lg bg-slate-50 p-2.5">
              {c.why.map((w, i) => (
                <li key={i} className="flex items-start gap-1.5 text-[12.5px] text-slate-800">
                  <CauseChip kind={w.kind} />
                  <span>{w.text}</span>
                </li>
              ))}
            </ul>
          </div>

          <div>
            <div className="mb-1 flex items-center justify-between gap-2">
              <span className="text-[11px] font-bold uppercase tracking-wide text-slate-500">What to do — in this order</span>
              <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-slate-600">
                <BadgeCheck className="h-3.5 w-3.5" /> Owner: {c.owner}
              </span>
            </div>
            <ol className="divide-y divide-slate-100 rounded-lg border border-slate-200">
              {c.steps.map((s) => (
                <li key={s.no} className="flex items-start gap-2.5 px-2.5 py-2">
                  <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-slate-800 text-[11px] font-bold text-white">{s.no}</span>
                  <div className="min-w-0 flex-1 text-[12.5px] text-slate-900">{s.text}</div>
                  <span className="shrink-0 whitespace-nowrap rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-700">{s.who}</span>
                </li>
              ))}
            </ol>
          </div>

          <p className="text-[11px] text-slate-500">
            The reason is an indication from the defect type and the patterns in today&apos;s and the previous {D.days - 1} days&apos; QC records — confirm it at the machine before acting.
          </p>
        </div>
      </div>
    </div>
  );
}

function Fact({ label, value }) {
  return (
    <div className="rounded-lg border border-slate-200 px-2.5 py-1.5">
      <div className="text-[10px] uppercase tracking-wide text-slate-500">{label}</div>
      <div className="text-[12.5px] font-semibold text-slate-900">{value}</div>
    </div>
  );
}

// ------------------------------------------------------------------ machines / styles / trend

function MachinePanel({ D }) {
  return (
    <Panel title="Machines to check" right={<Wrench className="h-4 w-4 text-slate-400" />}>
      {D.machines.length === 0 ? (
        <p className="py-4 text-center text-sm text-slate-500">No machine-type defect today.</p>
      ) : (
        <ul className="divide-y divide-slate-100">
          {D.machines.slice(0, 6).map((m) => (
            <li key={m.machin_id} className="py-1.5 text-[12px]">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-slate-900">Machine {m.machin_id} <span className="font-normal text-slate-500">{m.machine_type}</span></span>
                <span className="tabular-nums text-slate-700"><b className="text-slate-900">{m.machine_defect}</b> of {m.defect} defects</span>
              </div>
              <div className="text-[11px] text-slate-500">
                {m.top_types.map((t) => `${t.name} (${t.qty})`).join(", ")}
                {m.npt_minutes ? ` · ${m.npt_minutes} min NPT today` : ""}
                {m.repeat_days ? ` · also on ${m.repeat_days} earlier day${m.repeat_days > 1 ? "s" : ""}` : ""}
              </div>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-1 text-[11px] text-slate-500">Stations with defects that usually come from the machine (stitch, tension, needle, SPI, oil).</p>
    </Panel>
  );
}

function StylePanel({ D }) {
  return (
    <Panel title="By style">
      <table className="min-w-full text-[12px]">
        <thead>
          <tr className="text-left text-[10px] uppercase tracking-wide text-slate-500">
            <th className="py-1">Style</th>
            <th className="py-1 text-right">Checked</th>
            <th className="py-1 text-right">Defects</th>
            <th className="py-1 text-right">DHU</th>
            <th className="py-1 text-right">Pass</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {D.styles.map((s) => (
            <tr key={s.style}>
              <td className="py-1 pr-2">
                <div className="font-semibold text-slate-900">{s.style}</div>
                <div className="text-[10px] text-slate-500">{s.buyer}</div>
              </td>
              <td className="py-1 text-right tabular-nums text-slate-700">{fmt(s.checked)}</td>
              <td className="py-1 text-right tabular-nums text-slate-700">{fmt(s.defect)}</td>
              <td className={`py-1 text-right font-semibold tabular-nums ${RAG_COLORS[s.dhu_pct <= D.limits.dhu_limit ? "green" : s.dhu_pct <= D.limits.dhu_amber ? "amber" : "red"].text}`}>{pct(s.dhu_pct, 2)}</td>
              <td className="py-1 text-right tabular-nums text-slate-700">{pct(s.pass_pct, 0)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}

function TrendPanel({ D }) {
  const T = D.trend;
  const L = D.limits;
  const opt = useMemo(
    () => ({
      grid: { left: 40, right: 14, top: 14, bottom: 22 },
      tooltip: {
        trigger: "axis",
        formatter: (ps) => {
          const t = T[ps[0].dataIndex];
          return t.checked
            ? `<b>${t.label}</b><br/>DHU ${t.dhu_pct.toFixed(2)}%<br/>Pass rate ${t.pass_pct.toFixed(1)}%<br/>${t.defect} defects in ${t.checked} checked`
            : `<b>${t.label}</b><br/>No QC data`;
        },
      },
      xAxis: { type: "category", data: T.map((t) => t.label), ...AXIS, splitLine: { show: false }, axisLabel: { ...AXIS.axisLabel, interval: "auto" } },
      yAxis: { type: "value", ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: "{value}%" } },
      series: [
        {
          name: "DHU",
          type: "line",
          connectNulls: false,
          symbol: "circle",
          symbolSize: 8,
          lineStyle: { color: BRAND_BLUE, width: 2 },
          itemStyle: { color: BRAND_BLUE, borderColor: "#fff", borderWidth: 2 },
          data: T.map((t) => (t.checked ? t.dhu_pct : null)),
          markLine: {
            symbol: "none",
            silent: true,
            label: { fontSize: 10, color: MUTED, position: "insideEndTop" },
            data: [{ yAxis: L.dhu_limit, lineStyle: { color: RAG_COLORS.green.dot, type: "dashed" }, label: { formatter: `Target ${L.dhu_limit}%` } }],
          },
        },
      ],
    }),
    [T, L],
  );
  return (
    <Panel title={`DHU trend — last ${D.days} days`}>
      <ReactECharts option={opt} style={{ height: 200 }} notMerge />
      <p className="text-[11px] text-slate-500">Days without a point had no QC data.</p>
    </Panel>
  );
}
