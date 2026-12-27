import { useMemo, useState } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";

import { RiskChip, StatusChip } from "./StationDetail";
import { fmt } from "./flowTheme";

const STATUS_ORDER = { stopped: 0, slow: 1, starved: 2, unmeasured: 3, ok: 4, ahead: 5, off: 6 };
const RISK_ORDER = { high: 0, medium: 1, low: 2, none: 3 };
const judged = (s) => s.status !== "off" && s.status !== "unmeasured";
const pctOfNeed = (s) => (s.need && judged(s) ? Math.round((s.rate_now / s.need) * 100) : null);

/** Every station with every number, one row each. Tap a header to sort. */
export default function StationTable({ stations, mapped, onSelect }) {
  const [sort, setSort] = useState({ key: "position", dir: 1 });

  const columns = useMemo(
    () =>
      [
        { key: "position", label: "#", get: (s) => s.position, num: true },
        { key: "machine_no", label: "Machine", get: (s) => s.machine_no },
        mapped && { key: "operation", label: "Operation", get: (s) => (s.slot?.operations ?? []).join(" + ") },
        mapped && { key: "mtype", label: "M/C", get: (s) => s.slot?.machine_type || "" },
        mapped && { key: "smv", label: "SMV", get: (s) => s.slot?.smv ?? null, num: true },
        { key: "operator", label: "Operator", get: (s) => s.operator?.name || "" },
        { key: "status", label: "Now", get: (s) => STATUS_ORDER[s.status] ?? 9 },
        { key: "rate_now", label: "Pcs/hr", get: (s) => (judged(s) ? s.rate_now : null), num: true },
        { key: "need", label: "Needs", get: (s) => s.need, num: true },
        { key: "pct", label: "% of need", get: pctOfNeed, num: true },
        mapped && { key: "efficiency", label: "Eff %", get: (s) => s.efficiency, num: true },
        { key: "pieces", label: "Today", get: (s) => s.pieces, num: true },
        { key: "bundles", label: "Bundles", get: (s) => s.bundles, num: true },
        { key: "queue", label: "WIP bdl", get: (s) => s.wip?.bundles ?? 0, num: true },
        { key: "wip_pcs", label: "WIP pcs", get: (s) => s.wip?.pieces ?? 0, num: true },
        { key: "last", label: "Last bundle", get: (s) => s.last_scan_at || "" },
        { key: "idle", label: "Idle min", get: (s) => (s.logged_in ? s.idle_min : null), num: true },
        { key: "npt", label: "NPT min", get: (s) => s.npt_minutes || 0, num: true },
        { key: "defects", label: "Defects", get: (s) => s.defects || 0, num: true },
        { key: "risk", label: "Next hour", get: (s) => (judged(s) ? RISK_ORDER[s.forecast?.risk] ?? 9 : 9) },
        { key: "frate", label: "≈Pcs/hr next", get: (s) => (judged(s) ? s.forecast?.rate : null), num: true },
      ].filter(Boolean),
    [mapped]
  );

  const rows = useMemo(() => {
    const col = columns.find((c) => c.key === sort.key) || columns[0];
    const list = [...stations];
    list.sort((a, b) => {
      const x = col.get(a);
      const y = col.get(b);
      const xe = x === null || x === undefined || x === "";
      const ye = y === null || y === undefined || y === "";
      if (xe || ye) return xe === ye ? a.position - b.position : xe ? 1 : -1; // blanks last
      if (x === y) return a.position - b.position;
      return (x > y ? 1 : -1) * sort.dir;
    });
    return list;
  }, [stations, columns, sort]);

  const cell = (s, c) => {
    switch (c.key) {
      case "machine_no":
        return <span className="font-semibold text-slate-900">{s.machine_no}</span>;
      case "operation":
        return <span className="block max-w-[13rem] truncate" title={c.get(s)}>{c.get(s) || "—"}</span>;
      case "operator":
        return (
          <span className="block max-w-[9rem] truncate" title={s.operator?.name || ""}>
            {s.operator ? s.operator.name : "—"}
            {s.operator && !s.logged_in ? <span className="text-slate-400"> (out)</span> : null}
          </span>
        );
      case "status":
        return <StatusChip station={s} />;
      case "risk":
        return judged(s) ? <RiskChip station={s} /> : <span className="text-slate-400">—</span>;
      case "pct": {
        const v = pctOfNeed(s);
        return v == null ? "—" : `${v}%`;
      }
      case "efficiency":
        return s.efficiency == null || !judged(s) ? "—" : `${s.efficiency}%`;
      case "smv":
        return s.slot?.smv ? s.slot.smv.toFixed(2) : "—";
      case "queue":
        return s.wip?.bundles ?? 0;
      case "frate":
        return judged(s) ? `≈${fmt(s.forecast?.rate)}` : "—";
      default: {
        const v = c.get(s);
        return v === null || v === undefined || v === "" ? "—" : v;
      }
    }
  };

  return (
    <div className="-mx-4 overflow-x-auto px-4">
      <table className="w-full min-w-[980px] border-separate border-spacing-0 text-[13px]">
        <thead>
          <tr>
            {columns.map((c) => {
              const on = sort.key === c.key;
              return (
                <th
                  key={c.key}
                  scope="col"
                  aria-sort={on ? (sort.dir === 1 ? "ascending" : "descending") : "none"}
                  className={`sticky top-0 border-b border-slate-200 bg-white px-2 py-2 text-xs font-medium text-slate-500 ${
                    c.num ? "text-right" : "text-left"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => setSort((p) => (p.key === c.key ? { key: c.key, dir: -p.dir } : { key: c.key, dir: 1 }))}
                    className={`inline-flex items-center gap-0.5 whitespace-nowrap hover:text-slate-900 ${on ? "text-slate-900" : ""}`}
                  >
                    {c.label}
                    {on ? sort.dir === 1 ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" /> : null}
                  </button>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((s) => (
            <tr
              key={s.machine_no}
              onClick={() => onSelect(s.machine_no)}
              className={`cursor-pointer hover:bg-slate-50 ${s.is_bottleneck ? "bg-red-50/60" : ""}`}
            >
              {columns.map((c) => (
                <td
                  key={c.key}
                  className={`border-b border-slate-100 whitespace-nowrap px-2 py-1.5 text-slate-700 ${
                    c.num ? "text-right tabular-nums" : "text-left"
                  }`}
                >
                  {cell(s, c)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
