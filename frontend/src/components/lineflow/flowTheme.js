import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  Hourglass,
  OctagonAlert,
  Power,
  TrendingDown,
  Zap,
} from "lucide-react";

/** How a station is doing right now. Colour never stands alone: every use
 *  pairs it with the icon and the label. */
export const STATUS = {
  stopped: {
    label: "Stopped",
    icon: OctagonAlert,
    tile: "border-red-400 bg-red-50",
    chip: "bg-red-100 text-red-900",
    ink: "text-red-600",
    fill: "bg-red-500",
  },
  slow: {
    label: "Slow",
    icon: TrendingDown,
    tile: "border-orange-400 bg-orange-50",
    chip: "bg-orange-100 text-orange-900",
    ink: "text-orange-600",
    fill: "bg-orange-500",
  },
  starved: {
    label: "Waiting for work",
    icon: Hourglass,
    tile: "border-sky-400 bg-sky-50",
    chip: "bg-sky-100 text-sky-900",
    ink: "text-sky-600",
    fill: "bg-sky-500",
  },
  ok: {
    label: "On pace",
    icon: CheckCircle2,
    tile: "border-emerald-300 bg-emerald-50",
    chip: "bg-emerald-100 text-emerald-900",
    ink: "text-emerald-600",
    fill: "bg-emerald-500",
  },
  ahead: {
    label: "Ahead",
    icon: Zap,
    tile: "border-emerald-500 bg-emerald-100",
    chip: "bg-emerald-200 text-emerald-900",
    ink: "text-emerald-700",
    fill: "bg-emerald-600",
  },
  unmeasured: {
    label: "No scans",
    icon: CircleDashed,
    tile: "border-dashed border-slate-300 bg-white",
    chip: "bg-slate-100 text-slate-700",
    ink: "text-slate-400",
    fill: "bg-slate-300",
  },
  off: {
    label: "Off",
    icon: Power,
    tile: "border-slate-200 bg-slate-100",
    chip: "bg-slate-100 text-slate-600",
    ink: "text-slate-400",
    fill: "bg-slate-300",
  },
};

/** How likely a station is to hold the line in the next hour. */
export const RISK = {
  high: {
    label: "High risk",
    icon: AlertTriangle,
    tile: "border-red-400 bg-red-50",
    chip: "bg-red-100 text-red-900",
    ink: "text-red-600",
  },
  medium: {
    label: "Medium risk",
    icon: AlertTriangle,
    tile: "border-orange-400 bg-orange-50",
    chip: "bg-orange-100 text-orange-900",
    ink: "text-orange-600",
  },
  low: {
    label: "Low risk",
    icon: CheckCircle2,
    tile: "border-amber-300 bg-amber-50",
    chip: "bg-amber-100 text-amber-900",
    ink: "text-amber-600",
  },
  none: {
    label: "No risk seen",
    icon: CheckCircle2,
    tile: "border-emerald-300 bg-emerald-50",
    chip: "bg-emerald-100 text-emerald-900",
    ink: "text-emerald-600",
  },
};

export const LEVEL_INK = {
  critical: "text-red-600",
  warn: "text-orange-600",
  info: "text-slate-400",
};

export const statusOf = (s) => STATUS[s?.status] || STATUS.off;
export const riskOf = (s) => RISK[s?.forecast?.risk] || RISK.none;

/** "M310026" — the same name the reasons use for a machine. */
export const machineLabel = (no) => `M${no}`;

/** What the station does: its operation when the layout names it. */
export function stationTitle(s) {
  const ops = s?.slot?.operations?.filter(Boolean) ?? [];
  if (ops.length) return ops.join(" + ");
  return s?.machine_name || "";
}

export const fmt = (v, dash = "—") => (v === null || v === undefined ? dash : v);
