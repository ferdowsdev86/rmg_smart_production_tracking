import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Calendar, LayoutGrid, RefreshCw, Route, ShieldCheck } from "lucide-react";

import { CardSkeleton } from "../components/LoadingSkeleton";
import LineFlowDashboard from "../components/lineflow/LineFlowDashboard";
import { SewingLineBoard } from "../components/sewing/SewingLineBoard";
import api from "../lib/api";
import { useAuthStore } from "../store/useAuthStore";
import { useSewingBoardSocket } from "../hooks/useSewingBoardSocket";

function localDateString(d = new Date()) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export default function SewingLineDashboard() {
  const token = useAuthStore((s) => s.accessToken);
  const [logDate, setLogDate] = useState(() => localDateString());
  // "flow" = bottleneck analysis for supervisors; "cards" = the station cards
  const [view, setView] = useState("flow");
  const cards = view === "cards";

  const { data: lineList, isLoading: linesLoading, isError: linesError } = useQuery({
    queryKey: ["sewing-lines"],
    queryFn: () => api.get("/automation/sewing-lines/").then((r) => r.data),
    enabled: !!token,
    retry: (count, err) => err?.response?.status !== 401 && count < 2,
  });

  const lines = lineList?.lines ?? [];
  const [selected, setSelected] = useState(null);

  const active = useMemo(() => {
    if (selected) return selected;
    if (lines.length) return lines[0];
    return null;
  }, [selected, lines]);

  const isToday = logDate === localDateString();

  // Instant refresh when QC / production actions land.
  useSewingBoardSocket(!!token && isToday && cards);

  const {
    data,
    isLoading,
    isError,
    error,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: ["sewing-line-dashboard", active?.floor, active?.line_no, logDate],
    queryFn: () =>
      api
        .get(`/automation/sewing-lines/${active.floor}/${active.line_no}/dashboard/`, {
          params: { date: logDate },
          timeout: 30_000,
        })
        .then((r) => r.data),
    enabled: !!token && !!active && cards,
    refetchInterval: isToday && cards ? 3_000 : false,
    refetchIntervalInBackground: true,
    retry: 1,
  });

  const dashboardBootLoading = cards && !!active && isLoading && !data;

  return (
    <div className="mx-auto max-w-[min(100%,90rem)] space-y-6 px-1">
      <header className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            <Link to="/" className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[12px] font-semibold text-slate-700 hover:bg-slate-50">
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden /> Floor Dashboard
            </Link>
            <Link to="/quality-dashboard" className="inline-flex items-center gap-1 rounded-lg border border-emerald-600 bg-emerald-600 px-2.5 py-1.5 text-[12px] font-semibold text-white hover:bg-emerald-700">
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden /> Quality Dashboard
            </Link>
          </div>
          <h1 className="text-2xl font-semibold text-slate-900">Sewing line dashboard</h1>
          <p className="text-sm text-slate-600 mt-1">
            {cards
              ? "Every station's card, live from the machines."
              : "Every machine's hour target, achieved, WIP and NPT — and what needs attention."}
          </p>
          <div className="mt-3 inline-flex rounded-xl border border-slate-200 bg-white p-1 text-sm">
            {[
              ["flow", "Line map", Route],
              ["cards", "Station cards", LayoutGrid],
            ].map(([key, label, Icon]) => (
              <button
                key={key}
                type="button"
                onClick={() => setView(key)}
                className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-1.5 font-medium ${
                  view === key ? "bg-slate-900 text-white" : "text-slate-600 hover:text-slate-900"
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden />
                {label}
              </button>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm">
            <Calendar className="h-4 w-4 shrink-0 text-slate-500" aria-hidden />
            <span className="text-slate-600">Log date</span>
            <input
              type="date"
              value={logDate}
              onChange={(e) => setLogDate(e.target.value)}
              className="border-0 bg-transparent p-0 text-slate-900 focus:outline-none focus:ring-0 min-w-0"
              aria-label="Filter by sewing_log logged_at date"
            />
          </label>
          {lines.length > 1 ? (
            <select
              className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"
              value={active ? `${active.floor}-${active.line_no}` : ""}
              onChange={(e) => {
                const [floor, line_no] = e.target.value.split("-").map(Number);
                setSelected(lines.find((l) => l.floor === floor && l.line_no === line_no));
              }}
            >
              {lines.map((l) => (
                <option key={`${l.floor}-${l.line_no}`} value={`${l.floor}-${l.line_no}`}>
                  {l.label}
                </option>
              ))}
            </select>
          ) : active ? (
            <span className="rounded-lg bg-slate-100 px-3 py-2 text-sm font-medium text-slate-700">
              {active.label}
            </span>
          ) : null}
          {cards ? (
            <button
              type="button"
              onClick={() => refetch()}
              disabled={!active || isFetching}
              className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm hover:bg-slate-50 disabled:opacity-50"
            >
              <RefreshCw className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} />
              Refresh
            </button>
          ) : null}
        </div>
      </header>

      {linesLoading || dashboardBootLoading ? (
        <div className="space-y-4">
          <CardSkeleton />
          <div className="flex gap-3 overflow-hidden">
            {Array.from({ length: 5 }).map((_, i) => (
              <CardSkeleton key={i} className="min-w-[148px]" />
            ))}
          </div>
        </div>
      ) : linesError || (cards && isError) ? (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
          <p className="font-medium">Could not load sewing line dashboard.</p>
          <p className="mt-1 text-red-700">
            {linesError
              ? "Line list failed to load."
              : error?.response?.data?.detail ||
                error?.message ||
                "Request failed — restart Django on port 8001 and refresh."}
          </p>
          <button
            type="button"
            onClick={() => refetch()}
            className="mt-2 rounded-lg border border-red-300 bg-white px-3 py-1.5 text-red-800 hover:bg-red-100"
          >
            Try again
          </button>
        </div>
      ) : !lines.length ? (
        <p className="text-sm text-slate-600">No rows in <code>line_layout</code> yet.</p>
      ) : !cards ? (
        <LineFlowDashboard
          key={`${active.floor}-${active.line_no}-${logDate}`}
          line={active}
          logDate={logDate}
          isToday={isToday}
          enabled={!!token}
        />
      ) : (
        <>
          <SewingLineBoard data={data} />
          {data?.generated_at ? (
            <p className="text-xs text-slate-500 text-right">
              Updated {new Date(data.generated_at).toLocaleString()}
              {isToday ? " · live (WS + 3s)" : " · historical day (no auto-refresh)"}
            </p>
          ) : null}
        </>
      )}

      <div className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-600">
        <Link to="/" className="text-primary font-medium hover:underline">
          ← Back to floor dashboard
        </Link>
      </div>
    </div>
  );
}
