import { useState } from "react";
import { BarChart3, Table2 } from "lucide-react";

const HATCH =
  "repeating-linear-gradient(135deg, #257de0 0 2px, rgba(37,125,224,0.14) 2px 7px)";

/**
 * Pieces per hour against the hourly target.
 *
 * One series (actual, blue bars), the target as a dark tick across each
 * column, and the next hour's forecast as a hatched bar. Tap or hover a
 * column for its numbers; "Table" shows the same data as rows.
 *
 * hours: [{ label, actual, target, is_break, is_current, is_future, forecast }]
 */
export default function HourlyBars({ hours, unit = "pcs", height = 168, compact = false, targetName = "Target" }) {
  const [active, setActive] = useState(null);
  const [asTable, setAsTable] = useState(false);
  if (!hours?.length) return null;

  const top = Math.max(1, ...hours.map((h) => Math.max(h.actual || 0, h.target || 0, h.forecast || 0))) * 1.18;
  const pct = (v) => `${Math.max(0, Math.min(100, ((v || 0) / top) * 100))}%`;
  const hasForecast = hours.some((h) => h.forecast != null);
  const hasTarget = hours.some((h) => h.target > 0);
  const shown = active != null ? hours[active] : null;

  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm" style={{ background: "#257de0" }} aria-hidden />
            Actual
          </span>
          {hasTarget ? (
            <span className="inline-flex items-center gap-1.5">
              <span className="h-0.5 w-4 bg-slate-800" aria-hidden />
              {targetName}
            </span>
          ) : null}
          {hasForecast ? (
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-sm border border-[#257de0]" style={{ background: HATCH }} aria-hidden />
              Forecast (next hour)
            </span>
          ) : null}
        </div>
        {!compact ? (
          <button
            type="button"
            onClick={() => setAsTable((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-600 hover:bg-slate-50"
          >
            {asTable ? <BarChart3 className="h-3.5 w-3.5" /> : <Table2 className="h-3.5 w-3.5" />}
            {asTable ? "Chart" : "Table"}
          </button>
        ) : null}
      </div>

      {asTable ? (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-left text-xs text-slate-500">
                <th className="py-1.5 pr-3 font-medium">Hour</th>
                <th className="py-1.5 pr-3 text-right font-medium">Actual</th>
                <th className="py-1.5 pr-3 text-right font-medium">{targetName}</th>
                <th className="py-1.5 text-right font-medium">Difference</th>
              </tr>
            </thead>
            <tbody>
              {hours.map((h) => (
                <tr key={h.label} className="border-b border-slate-100 tabular-nums">
                  <td className="py-1.5 pr-3 text-slate-700">
                    {h.label}:00{h.is_break ? " · break" : ""}
                  </td>
                  <td className="py-1.5 pr-3 text-right text-slate-900">
                    {h.is_future ? (h.forecast != null ? `≈${h.forecast} (forecast)` : "—") : h.actual}
                  </td>
                  <td className="py-1.5 pr-3 text-right text-slate-600">{h.target || "—"}</td>
                  <td className="py-1.5 text-right text-slate-700">
                    {h.is_future || !h.target ? "—" : (h.actual - h.target > 0 ? "+" : "") + (h.actual - h.target)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="relative" onMouseLeave={() => setActive(null)}>
          {shown ? (
            <div
              className="pointer-events-none absolute -top-1 z-10 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs shadow-md"
              style={{
                left: `${((active + 0.5) / hours.length) * 100}%`,
                transform: `translate(${active < 2 ? "0" : active > hours.length - 3 ? "-100%" : "-50%"}, -100%)`,
              }}
            >
              <div className="font-semibold text-slate-900">
                {shown.label}:00–{shown.label}:59{shown.is_break ? " · break" : ""}
              </div>
              <div className="mt-0.5 whitespace-nowrap text-slate-700 tabular-nums">
                {shown.is_future ? (
                  shown.forecast != null ? <>Forecast ≈{shown.forecast} {unit}</> : <>Not started</>
                ) : (
                  <>
                    Actual {shown.actual} {unit}
                    {shown.is_current ? " (so far)" : ""}
                  </>
                )}
                {shown.target ? <> · {targetName.toLowerCase()} {shown.target}</> : null}
              </div>
            </div>
          ) : null}
          <div className="flex items-stretch gap-[2px]" style={{ height }}>
            {hours.map((h, i) => {
              const value = h.is_future ? h.forecast : h.actual;
              return (
                <button
                  type="button"
                  key={h.label}
                  onMouseEnter={() => setActive(i)}
                  onFocus={() => setActive(i)}
                  onBlur={() => setActive(null)}
                  onClick={() => setActive(active === i ? null : i)}
                  aria-label={`${h.label}:00, ${h.is_future ? "forecast" : "actual"} ${value ?? 0} ${unit}${h.target ? `, target ${h.target}` : ""}`}
                  className={`relative min-w-0 flex-1 rounded-sm focus:outline-none ${
                    h.is_break ? "bg-slate-100" : active === i ? "bg-slate-50" : ""
                  }`}
                >
                  {value > 0 ? (
                    <span
                      className="absolute bottom-0 left-[14%] right-[14%] rounded-t"
                      style={{
                        height: pct(value),
                        background: h.is_future ? HATCH : "#257de0",
                        border: h.is_future ? "1px solid #257de0" : undefined,
                        opacity: active != null && active !== i ? 0.55 : 1,
                      }}
                    />
                  ) : null}
                  {h.target > 0 ? (
                    <span className="absolute left-0 right-0 h-0.5 bg-slate-800" style={{ bottom: pct(h.target) }} aria-hidden />
                  ) : null}
                  {!compact && value > 0 ? (
                    <span
                      className="absolute left-0 right-0 text-center text-[10px] font-medium leading-none text-slate-700 tabular-nums"
                      style={{ bottom: `calc(${pct(value)} + 3px)` }}
                    >
                      {h.is_future ? `≈${value}` : value}
                    </span>
                  ) : null}
                  {h.is_break ? (
                    <span className="absolute inset-x-0 bottom-1 text-center text-[9px] uppercase tracking-wide text-slate-400">
                      break
                    </span>
                  ) : null}
                </button>
              );
            })}
          </div>
          <div className="mt-1 flex gap-[2px] border-t border-slate-200 pt-1">
            {hours.map((h) => (
              <span
                key={h.label}
                className={`min-w-0 flex-1 text-center text-[10px] tabular-nums ${
                  h.is_current ? "font-semibold text-slate-900" : "text-slate-500"
                }`}
              >
                {h.label}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
