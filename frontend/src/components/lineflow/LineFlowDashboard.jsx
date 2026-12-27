import { useMemo, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Info,
  Lightbulb,
  Package,
  Radio,
  Wrench,
  RefreshCw,
} from "lucide-react";

import api from "../../lib/api";
import { CardSkeleton } from "../LoadingSkeleton";
import HourlyBars from "./HourlyBars";
import StationDetail, { ReasonList, RiskChip, StatusChip } from "./StationDetail";
import StationTable from "./StationTable";
import { RISK, STATUS, fmt, machineLabel, riskOf, stationTitle, statusOf } from "./flowTheme";

const LINE_STATE = {
  running: { label: "Line is running", tone: "bg-emerald-50 border-emerald-200", dot: "bg-emerald-500" },
  break: { label: "Break time — stations are not judged during the break", tone: "bg-slate-50 border-slate-200", dot: "bg-slate-400" },
  idle: { label: "No bundle scanned in the last 30 minutes", tone: "bg-orange-50 border-orange-200", dot: "bg-orange-500" },
  ended: { label: "Shift is over — this is how the day ended", tone: "bg-slate-50 border-slate-200", dot: "bg-slate-400" },
  no_data: { label: "No machine data for this day", tone: "bg-slate-50 border-slate-200", dot: "bg-slate-400" },
};

function Kpi({ label, value, sub, tone }) {
  return (
    <div className="rounded-2xl border border-slate-100 bg-white px-4 py-3 shadow-card">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-0.5 text-2xl font-semibold text-slate-900 tabular-nums">{value}</div>
      {sub ? <div className={`mt-0.5 text-xs tabular-nums ${tone || "text-slate-600"}`}>{sub}</div> : null}
    </div>
  );
}

function Card({ title, right, children, className = "" }) {
  return (
    <section className={`min-w-0 rounded-2xl border border-slate-100 bg-white p-4 shadow-card ${className}`}>
      {title ? (
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">{title}</h2>
          {right}
        </div>
      ) : null}
      {children}
    </section>
  );
}

function Segmented({ value, onChange, options }) {
  return (
    <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-sm">
      {options.map(([key, label]) => (
        <button
          key={key}
          type="button"
          onClick={() => onChange(key)}
          aria-pressed={value === key}
          className={`whitespace-nowrap rounded-md px-3 py-1 font-medium ${
            value === key ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900"
          }`}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

/** The few facts a supervisor wants beside a named station. */
function StationFacts({ s }) {
  const facts = [
    s.slot ? ["Position", `${s.slot.slot_no} · ${s.slot.machine_type || "—"}`] : null,
    s.slot?.smv ? ["SMV", s.slot.smv.toFixed(2)] : null,
    ["Today", `${s.pieces} pcs`],
    ["Last bundle", s.last_scan_at || "—"],
    ["Waiting", s.queue?.bundles ? `≈${s.queue.bundles} bundles` : "none"],
    s.efficiency != null ? ["Efficiency", `${s.efficiency}%`] : null,
    s.npt_minutes ? ["Lost", `${s.npt_minutes} min`] : null,
  ].filter(Boolean);
  return (
    <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
      {facts.map(([k, v]) => (
        <div key={k} className="flex gap-1">
          <dt className="text-slate-500">{k}</dt>
          <dd className="font-medium text-slate-800 tabular-nums">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function PaceBar({ rate, need, fill }) {
  if (!need) return <div className="h-1.5 rounded-full bg-slate-200/70" />;
  const pct = Math.max(0, Math.min(100, ((rate || 0) / need) * 100));
  return (
    <div className="h-1.5 overflow-hidden rounded-full bg-slate-300/60" aria-hidden>
      <div className={`h-full rounded-full ${fill}`} style={{ width: `${pct}%` }} />
    </div>
  );
}

/** One station on the line map. `detail` adds the operator, today's pieces
 *  and the last bundle to the box. */
function StationTile({ s, mode, link, dim, mapped, detail, onSelect }) {
  const next = mode === "next";
  const judged = s.status !== "off" && s.status !== "unmeasured";
  const look = next && judged ? riskOf(s) : statusOf(s);
  const Icon = look.icon;
  const rate = next ? s.forecast?.rate : s.rate_now;
  const queue = next ? null : s.queue?.bundles;
  const title = stationTitle(s);
  const pct = judged && s.need ? Math.round(((rate || 0) / s.need) * 100) : null;
  return (
    <button
      type="button"
      onClick={() => onSelect(s.machine_no)}
      title={`${machineLabel(s.machine_no)}${title ? ` · ${title}` : ""} · ${next && judged ? look.label : statusOf(s).label}`}
      className={`relative rounded-xl border-2 px-2 py-1.5 text-left transition ${look.tile} ${
        s.is_bottleneck && !next ? "ring-2 ring-red-600 ring-offset-2" : ""
      } ${link === "self" ? "ring-2 ring-slate-900 ring-offset-2" : ""} ${dim ? "opacity-35" : ""} hover:brightness-95`}
    >
      {link && link !== "self" ? (
        <span className="absolute -top-2 left-1.5 rounded bg-slate-900 px-1 text-[9px] font-semibold uppercase tracking-wide text-white">
          {link === "feeder" ? "feeds it" : "gets from it"}
        </span>
      ) : null}
      <span className="absolute -right-1.5 -top-2 flex gap-1">
        {s.npt && !next ? (
          <span
            className="inline-flex items-center gap-0.5 rounded-full border border-red-300 bg-white px-1.5 text-[10px] font-semibold text-slate-800 shadow-sm"
            title={`${s.npt.category} stoppage open since ${s.npt.since}`}
          >
            <Wrench className="h-2.5 w-2.5 text-red-600" aria-hidden />
            {s.npt.minutes}m
          </span>
        ) : null}
        {queue >= 2 ? (
          <span
            className="inline-flex items-center gap-0.5 rounded-full border border-slate-300 bg-white px-1.5 text-[10px] font-semibold text-slate-800 shadow-sm"
            title={`≈${queue} bundles waiting in front`}
          >
            <Package className="h-2.5 w-2.5" aria-hidden />≈{queue}
          </span>
        ) : null}
      </span>
      <div className="flex items-center gap-1">
        <Icon className={`h-3.5 w-3.5 shrink-0 ${look.ink}`} aria-hidden />
        {mapped && s.slot ? (
          <span className="rounded bg-slate-900/80 px-1 text-[10px] font-semibold leading-4 text-white tabular-nums">
            {s.slot.slot_no}
          </span>
        ) : null}
        <span className="truncate text-xs font-semibold text-slate-900 tabular-nums">{s.machine_no}</span>
        {mapped && detail && s.slot?.machine_type ? (
          <span className="ml-auto shrink-0 text-[10px] font-medium text-slate-500">{s.slot.machine_type}</span>
        ) : null}
      </div>
      {mapped && title ? <div className="truncate text-[10px] leading-tight text-slate-600">{title}</div> : null}
      {detail ? (
        <div className="truncate text-[11px] leading-tight text-slate-700">
          {s.operator ? s.operator.name : <span className="text-slate-400">No operator</span>}
          {s.operator && !s.logged_in ? <span className="text-slate-400"> (out)</span> : null}
        </div>
      ) : null}
      <div className="mt-0.5 flex items-center text-[11px] leading-tight text-slate-700 tabular-nums">
        {!next && s.forecast?.is_new ? (
          <AlertTriangle
            className="order-last ml-auto h-3.5 w-3.5 shrink-0 text-orange-600"
            aria-label="At risk in the next hour"
          />
        ) : null}
        {judged ? (
          <span>
            <span className="font-semibold text-slate-900">{next ? `≈${fmt(rate, 0)}` : fmt(rate, 0)}</span>
            {s.need ? <span className="text-slate-500"> / {s.need}</span> : null}
            {detail && pct != null ? <span className="text-slate-500"> · {pct}%</span> : null}
          </span>
        ) : (
          <span className="text-slate-500">{statusOf(s).label}</span>
        )}
      </div>
      <div className="mt-1">
        <PaceBar rate={judged ? rate : 0} need={s.need} fill={next && judged ? "bg-slate-500" : statusOf(s).fill} />
      </div>
      {detail ? (
        <div className="mt-1 flex justify-between gap-1 text-[10px] leading-tight text-slate-500 tabular-nums">
          <span>{s.pieces} pcs today</span>
          <span>{s.last_scan_at ? `last ${s.last_scan_at}` : "no bundle"}</span>
        </div>
      ) : null}
    </button>
  );
}

function Legend({ mode }) {
  const items =
    mode === "next"
      ? ["high", "medium", "low", "none"].map((k) => RISK[k])
      : ["stopped", "slow", "starved", "ok", "ahead", "unmeasured", "off"].map((k) => STATUS[k]);
  return (
    <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-600">
      {items.map((it) => {
        const Icon = it.icon;
        return (
          <span key={it.label} className="inline-flex items-center gap-1">
            <Icon className={`h-3.5 w-3.5 ${it.ink}`} aria-hidden />
            {it.label}
          </span>
        );
      })}
      {mode !== "next" ? (
        <span className="inline-flex items-center gap-1">
          <Package className="h-3.5 w-3.5 text-slate-500" aria-hidden />
          ≈ bundles waiting
        </span>
      ) : null}
      {mode !== "next" ? (
        <span className="inline-flex items-center gap-1">
          <AlertTriangle className="h-3.5 w-3.5 text-orange-600" aria-hidden />
          At risk next hour
        </span>
      ) : null}
    </div>
  );
}

function AttentionRow({ s, mode, rank, onSelect }) {
  const next = mode === "next";
  const reasons = next ? s.forecast?.reasons : s.reasons;
  const title = stationTitle(s);
  return (
    <button
      type="button"
      onClick={() => onSelect(s.machine_no)}
      className="flex w-full items-start gap-3 rounded-xl border border-slate-100 px-3 py-2.5 text-left hover:bg-slate-50"
    >
      <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-slate-100 text-xs font-semibold text-slate-700">
        {rank}
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="text-sm font-semibold text-slate-900">{machineLabel(s.machine_no)}</span>
          {next ? <RiskChip station={s} /> : <StatusChip station={s} />}
          {next && s.forecast?.is_new ? (
            <span className="rounded-full bg-slate-900 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-white">
              New
            </span>
          ) : null}
          <span className="text-xs text-slate-500 tabular-nums">
            {next ? `≈${fmt(s.forecast?.rate)}` : fmt(s.rate_now)}
            {s.need ? ` / ${s.need}` : ""} pcs/hr
          </span>
        </span>
        <span className="block truncate text-xs text-slate-500">
          {[title, s.operator?.name].filter(Boolean).join(" · ")}
        </span>
        {reasons?.[0] ? <span className="mt-0.5 block text-sm leading-snug text-slate-700">{reasons[0].text}</span> : null}
      </span>
    </button>
  );
}

export default function LineFlowDashboard({ line, logDate, isToday, enabled }) {
  const [at, setAt] = useState("");
  const [obmId, setObmId] = useState("");
  const [selectedNo, setSelectedNo] = useState(null);
  const [mode, setMode] = useState("now");
  const [detail, setDetail] = useState(true);
  const live = isToday && !at;

  const { data, isLoading, isError, error, refetch, isFetching } = useQuery({
    queryKey: ["line-flow", line?.floor, line?.line_no, logDate, at, obmId],
    queryFn: () =>
      api
        .get("/automation/line_flow/", {
          params: {
            floor: line.floor,
            line_no: line.line_no,
            date: logDate,
            ...(at ? { at } : {}),
            ...(obmId ? { obm_id: obmId } : {}),
          },
          timeout: 60_000,
        })
        .then((r) => r.data),
    enabled: enabled && !!line,
    refetchInterval: live ? 20_000 : false,
    placeholderData: keepPreviousData,
    retry: 1,
  });

  const stations = data?.stations ?? [];
  const byNo = useMemo(() => Object.fromEntries(stations.map((s) => [s.machine_no, s])), [stations]);
  const selected = selectedNo != null ? byNo[selectedNo] : null;
  const bottleneck = data?.bottleneck != null ? byNo[data.bottleneck] : null;
  const attentionNow = (data?.attention_now ?? []).map((n) => byNo[n]).filter(Boolean);
  const attentionNext = (data?.attention_next ?? []).map((n) => byNo[n]).filter(Boolean);
  const nextTop = attentionNext[0] || null;

  const links = useMemo(() => {
    if (!selected) return null;
    const m = { [selected.machine_no]: "self" };
    (selected.feeders ?? []).forEach((x) => (m[x.machine_no] = "feeder"));
    (selected.nexts ?? []).forEach((x) => (m[x.machine_no] = m[x.machine_no] || "next"));
    return m;
  }, [selected]);

  const hours = useMemo(() => {
    const list = (data?.hours ?? []).map((h) => ({ ...h }));
    const k = data?.kpi;
    if (k?.forecast_next_hour != null && ["running", "idle"].includes(data?.line_state)) {
      const nextHour = list.find((h) => h.is_future && !h.is_break && h.target > 0);
      if (nextHour) nextHour.forecast = k.forecast_next_hour;
    }
    return list;
  }, [data]);

  if (isLoading && !data) {
    return (
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <CardSkeleton key={i} />
          ))}
        </div>
        <CardSkeleton />
      </div>
    );
  }
  if (isError && !data) {
    return (
      <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
        <p className="font-medium">Could not load the line analysis.</p>
        <p className="mt-1 text-red-700">{error?.response?.data?.detail || error?.message || "Request failed."}</p>
        <button
          type="button"
          onClick={() => refetch()}
          className="mt-2 rounded-lg border border-red-300 bg-white px-3 py-1.5 text-red-800 hover:bg-red-100"
        >
          Try again
        </button>
      </div>
    );
  }
  if (!data) return null;

  const k = data.kpi;
  const state = LINE_STATE[data.line_state] || LINE_STATE.no_data;
  const judging = data.line_state === "running" || data.line_state === "idle";
  const mapped = stations.some((s) => s.slot);
  const rows = ["A", "B"].map((r) => stations.filter((s) => s.row === r));
  const gapTone = k.gap == null ? "" : k.gap < 0 ? "text-red-700" : "text-emerald-700";

  return (
    <div className="space-y-4">
      {/* what is being looked at */}
      <div className={`flex flex-wrap items-center gap-x-4 gap-y-2 rounded-2xl border px-4 py-3 ${state.tone}`}>
        <span className="inline-flex items-center gap-2 text-sm font-semibold text-slate-900">
          <span className={`h-2.5 w-2.5 rounded-full ${state.dot} ${data.is_live && judging ? "animate-pulse" : ""}`} aria-hidden />
          {state.label}
        </span>
        <span className="inline-flex items-center gap-1.5 text-sm text-slate-700">
          {data.is_live ? <Radio className="h-4 w-4 text-emerald-600" aria-hidden /> : <Clock className="h-4 w-4 text-slate-500" aria-hidden />}
          {data.is_live ? "Live" : "As it stood"} at {data.as_of_label}
        </span>
        {data.target?.style ? (
          <span className="min-w-0 max-w-full truncate text-sm text-slate-600" title={data.target.style}>
            Style {data.target.style}
          </span>
        ) : null}
        <span className="ml-auto flex flex-wrap items-center gap-2">
          <label className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs text-slate-600">
            Look back to
            <input
              type="time"
              value={at}
              onChange={(e) => setAt(e.target.value)}
              className="border-0 bg-transparent p-0 text-sm text-slate-900 focus:outline-none focus:ring-0"
              aria-label="Show the line as it stood at this time"
            />
          </label>
          {at ? (
            <button
              type="button"
              onClick={() => setAt("")}
              className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              {isToday ? "Back to live" : "End of day"}
            </button>
          ) : null}
          <button
            type="button"
            onClick={() => refetch()}
            disabled={isFetching}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </span>
      </div>

      {data.winding_down ? (
        <p className="flex items-start gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-600">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" aria-hidden />
          End of the shift: operators are leaving, so empty machines are shown as off and not as stoppages.
        </p>
      ) : null}

      {data.layout && mapped ? (
        <div className="rounded-2xl border border-slate-100 bg-white px-4 py-3 shadow-card">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h2 className="text-sm font-semibold text-slate-900">Line layout in use</h2>
            <span className="text-sm text-slate-700">
              {data.layout.style_no}
              {data.layout.buyer_name ? ` · ${data.layout.buyer_name}` : ""}
            </span>
            <span className="text-xs text-slate-500">
              {data.layout.chosen_by === "selected" ? "picked by you" : "matched to the running style"}
              {data.layout.layout_date ? ` · saved for ${data.layout.layout_date}` : ""}
            </span>
          </div>
          <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-4 lg:grid-cols-8">
            {[
              ["Total SMV", fmt(data.layout.total_smv)],
              ["Planned operators", fmt(data.layout.manpower)],
              ["At machines now", k.operators_present],
              ["Positions with machine", `${data.layout.assigned} / ${data.layout.slots}`],
              ["Plan target", data.layout.target_per_hour ? `${data.layout.target_per_hour}/hr` : "—"],
              ["Today's target", data.target?.per_hour ? `${data.target.per_hour}/hr` : "—"],
              ["Takt time", data.layout.takt_min ? `${(data.layout.takt_min * 60).toFixed(0)} sec` : "—"],
              [
                "Plan efficiency · balance",
                `${fmt(data.layout.plan_efficiency)}% · ${data.layout.balance_pct != null ? `${data.layout.balance_pct}%` : "—"}`,
              ],
            ].map(([label, value]) => (
              <div key={label}>
                <dt className="text-xs text-slate-500">{label}</dt>
                <dd className="font-semibold text-slate-900 tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
        </div>
      ) : null}

      {/* numbers */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Kpi
          label="Output so far"
          value={k.produced}
          sub={
            k.target_to_now != null
              ? `${k.gap > 0 ? "+" : ""}${k.gap} against ${k.target_to_now} due by now`
              : `from ${k.output_source}`
          }
          tone={gapTone}
        />
        <Kpi
          label="Last 60 minutes"
          value={`${fmt(k.output_now)} pcs`}
          sub={`${data.target?.per_hour ? `target ${data.target.per_hour}/hr` : "no hourly target"}${
            k.output_prev != null ? ` · hour before ${k.output_prev}` : ""
          }`}
        />
        <Kpi
          label="Next hour (forecast)"
          value={judging ? `≈${fmt(k.forecast_next_hour)} pcs` : "—"}
          sub={
            data.target?.day
              ? `day heading to ≈${k.projected_eod} of ${data.target.day}`
              : `day heading to ≈${k.projected_eod}`
          }
        />
        <Kpi
          label="Stations in trouble"
          value={k.stations.stopped + k.stations.slow}
          sub={`${k.stations.stopped} stopped · ${k.stations.slow} slow · ${k.stations.starved} waiting for work`}
        />
        <Kpi
          label="Operators at machines"
          value={k.operators_present}
          sub={`${data.layout?.manpower ? `${data.layout.manpower} planned · ` : ""}${k.stations.total} machines · ${k.stations.off} off`}
        />
        <Kpi
          label="Bundles waiting between stations"
          value={`≈${k.waiting_bundles}`}
          sub={`≈${k.waiting_pieces} pcs (estimate)`}
        />
        <Kpi
          label="Stoppage calls open"
          value={k.npt_open}
          sub={`${k.npt_minutes} min lost to stoppages today`}
        />
        <Kpi
          label="Line efficiency now"
          value={k.efficiency_now != null ? `${k.efficiency_now}%` : "—"}
          sub={
            data.plan?.total_smv || data.layout?.total_smv
              ? `SMV ${data.layout?.total_smv || data.plan.total_smv}${
                  data.plan?.efficiency ? ` · planned ${data.plan.efficiency}%` : ""
                }`
              : "needs the style's SMV"
          }
        />
      </div>

      {/* the two answers */}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card
          title="Bottleneck now"
          className={bottleneck ? "border-l-4 border-l-red-500" : ""}
          right={bottleneck ? <StatusChip station={bottleneck} /> : null}
        >
          {bottleneck ? (
            <div className="space-y-3">
              <button type="button" onClick={() => setSelectedNo(bottleneck.machine_no)} className="block w-full text-left">
                <div className="flex flex-wrap items-baseline gap-x-3">
                  <span className="text-3xl font-semibold text-slate-900 tabular-nums">{machineLabel(bottleneck.machine_no)}</span>
                  <span className="text-sm text-slate-600 tabular-nums">
                    {bottleneck.rate_now} of {fmt(bottleneck.need)} pcs/hr
                    {bottleneck.queue?.bundles ? ` · ≈${bottleneck.queue.bundles} bundles waiting` : ""}
                  </span>
                </div>
                <div className="truncate text-sm text-slate-600">
                  {[stationTitle(bottleneck), bottleneck.operator?.name].filter(Boolean).join(" · ") || "No operator"}
                </div>
              </button>
              <StationFacts s={bottleneck} />
              <div>
                <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Why</div>
                <ReasonList reasons={bottleneck.reasons} />
              </div>
              {bottleneck.action ? (
                <div className="flex gap-2 rounded-xl border border-blue-200 bg-blue-50 px-3 py-2.5 text-sm text-slate-900">
                  <Lightbulb className="mt-0.5 h-4 w-4 shrink-0 text-blue-600" aria-hidden />
                  <span>
                    <span className="font-semibold">What to do: </span>
                    {bottleneck.action}
                  </span>
                </div>
              ) : null}
            </div>
          ) : (
            <p className="flex items-start gap-2 text-sm text-slate-700">
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" aria-hidden />
              {judging
                ? "No station is holding the line right now."
                : "Stations are not judged while the line is not running."}
            </p>
          )}
        </Card>

        <Card
          title="Next hour — where trouble is coming"
          className={nextTop ? "border-l-4 border-l-orange-400" : ""}
          right={nextTop ? <RiskChip station={nextTop} /> : null}
        >
          {nextTop ? (
            <div className="space-y-3">
              <button type="button" onClick={() => setSelectedNo(nextTop.machine_no)} className="block w-full text-left">
                <div className="flex flex-wrap items-baseline gap-x-3">
                  <span className="text-3xl font-semibold text-slate-900 tabular-nums">{machineLabel(nextTop.machine_no)}</span>
                  <span className="text-sm text-slate-600 tabular-nums">
                    heading to ≈{fmt(nextTop.forecast.rate)} of {fmt(nextTop.need)} pcs/hr
                  </span>
                </div>
                <div className="truncate text-sm text-slate-600">
                  {[stationTitle(nextTop), nextTop.operator?.name].filter(Boolean).join(" · ")}
                  {nextTop.forecast.is_new
                    ? " · fine now, at risk next"
                    : nextTop.status === "starved"
                      ? " · already waiting for work"
                      : " · already in trouble, will continue"}
                </div>
              </button>
              <StationFacts s={nextTop} />
              <div>
                <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Why</div>
                <ReasonList reasons={nextTop.forecast.reasons} />
              </div>
              {nextTop.action ? (
                <div className="flex gap-2 rounded-xl border border-blue-200 bg-blue-50 px-3 py-2.5 text-sm text-slate-900">
                  <Lightbulb className="mt-0.5 h-4 w-4 shrink-0 text-blue-600" aria-hidden />
                  <span>
                    <span className="font-semibold">What to do: </span>
                    {nextTop.action}
                  </span>
                </div>
              ) : null}
            </div>
          ) : (
            <p className="flex items-start gap-2 text-sm text-slate-700">
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" aria-hidden />
              {judging ? "No new trouble expected in the next hour if work continues like this." : "No forecast while the line is not running."}
            </p>
          )}
        </Card>
      </div>

      {/* the line */}
      <Card
        title="Line map"
        right={
          <div className="flex flex-wrap items-center gap-2">
            <Segmented
              value={detail ? "detail" : "compact"}
              onChange={(v) => setDetail(v === "detail")}
              options={[
                ["detail", "Detailed"],
                ["compact", "Compact"],
              ]}
            />
            <Segmented
              value={mode}
              onChange={setMode}
              options={[
                ["now", "Now"],
                ["next", "Next hour"],
              ]}
            />
          </div>
        }
      >
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <Legend mode={mode} />
          {data.layouts?.length ? (
            <label className="inline-flex items-center gap-1.5 text-xs text-slate-600">
              Layout
              <select
                value={obmId}
                onChange={(e) => setObmId(e.target.value)}
                className="max-w-[14rem] rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-900"
              >
                <option value="">Running style (automatic)</option>
                {data.layouts.map((l) => (
                  <option key={l.obm_id} value={l.obm_id}>
                    {l.style_no || `Bulletin ${l.obm_id}`}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>
        <p className="mb-3 text-xs text-slate-500">
          Each box is a machine: pieces per hour {mode === "next" ? "expected in the next hour" : "now"} / what it needs
          {mapped ? " (line target)" : " (its own good pace today)"}. Tap a machine to see why and where its work comes from.
        </p>
        <div className="space-y-4">
          {rows.map((row, i) =>
            row.length ? (
              <div key={i}>
                <div className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Row {i === 0 ? "A" : "B"}</div>
                <div
                  className="grid gap-x-2 gap-y-3"
                  style={{ gridTemplateColumns: `repeat(auto-fill, minmax(${detail ? 148 : mapped ? 118 : 84}px, 1fr))` }}
                >
                  {row.map((s) => (
                    <StationTile
                      key={s.machine_no}
                      s={s}
                      mode={mode}
                      mapped={mapped}
                      detail={detail}
                      link={links?.[s.machine_no]}
                      dim={!!links && !links[s.machine_no]}
                      onSelect={setSelectedNo}
                    />
                  ))}
                </div>
              </div>
            ) : null
          )}
        </div>
        {data.layout_hint ? (
          <p className="mt-4 flex items-start gap-2 rounded-xl bg-slate-50 px-3 py-2 text-xs text-slate-600">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden />
            {data.layout_hint}
          </p>
        ) : data.layout ? (
          <p className="mt-4 text-xs text-slate-500">
            Operations from the saved layout of {data.layout.style_no || `bulletin ${data.layout.obm_id}`} ·{" "}
            {data.layout.assigned} of {data.layout.slots} positions have a machine.
          </p>
        ) : null}
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Needs attention now">
          {attentionNow.length ? (
            <div className="space-y-2">
              {attentionNow.map((s, i) => (
                <AttentionRow key={s.machine_no} s={s} mode="now" rank={i + 1} onSelect={setSelectedNo} />
              ))}
            </div>
          ) : (
            <p className="text-sm text-slate-500">Nothing needs attention right now.</p>
          )}
        </Card>
        <Card title="Likely trouble in the next hour">
          {attentionNext.length ? (
            <div className="space-y-2">
              {attentionNext.map((s, i) => (
                <AttentionRow key={s.machine_no} s={s} mode="next" rank={i + 1} onSelect={setSelectedNo} />
              ))}
            </div>
          ) : (
            <p className="text-sm text-slate-500">No trouble expected in the next hour.</p>
          )}
        </Card>
      </div>

      <Card title="All stations" right={<span className="text-xs text-slate-500">Tap a heading to sort · tap a row for details</span>}>
        <StationTable stations={stations} mapped={mapped} onSelect={setSelectedNo} />
      </Card>

      <Card title="Line output per hour">
        <HourlyBars hours={hours} />
        <p className="mt-2 text-xs text-slate-500">
          Finished pieces from {k.output_source}
          {data.target?.source ? ` · target from ${data.target.source}` : ""}.
        </p>
      </Card>

      <p className="text-right text-xs text-slate-500">
        {live ? "Updates every 20 seconds" : "Not updating — a past moment is shown"} · pace and waiting bundles come from
        bundle scans at each machine, so a missed scan can hide work.
      </p>

      <StationDetail
        station={selected}
        data={data}
        byNo={byNo}
        onSelect={setSelectedNo}
        onClose={() => setSelectedNo(null)}
      />
    </div>
  );
}
