import { Building2, ChevronDown } from "lucide-react";
import { queryClient } from "../lib/queryClient";
import { useAuthStore } from "../store/useAuthStore";

/**
 * Active-unit control. A user with several units gets a dropdown to switch
 * between them; a user with a single unit just sees which unit they are in.
 * Switching drops every cached API response so nothing from the previous
 * unit stays on screen (pages are also remounted — see AppShell).
 */
export function UnitSwitcher({ variant = "dark" }) {
  const units = useAuthStore((s) => s.units) || [];
  const unitId = useAuthStore((s) => s.unitId);
  const setUnit = useAuthStore((s) => s.setUnit);
  const active = units.find((u) => u.id === unitId);
  if (!active) return null;

  const dark = variant === "dark";

  function onChange(e) {
    const next = Number(e.target.value);
    if (!next || next === unitId) return;
    setUnit(next);
    // keep the profile query, forget everything that belonged to the old unit
    queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== "auth-me" });
  }

  if (units.length === 1) {
    return (
      <div
        className={[
          "flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs font-semibold",
          dark ? "bg-slate-800 text-slate-100" : "bg-slate-100 text-slate-700",
        ].join(" ")}
        title={active.name}
      >
        <Building2 className="h-3.5 w-3.5 shrink-0 opacity-70" />
        <span className="truncate">{active.short_name}</span>
      </div>
    );
  }

  return (
    <label
      className={[
        "relative flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs font-semibold",
        dark ? "bg-slate-800 text-slate-100" : "bg-slate-100 text-slate-700",
      ].join(" ")}
      title={active.name}
    >
      <Building2 className="h-3.5 w-3.5 shrink-0 opacity-70" />
      <span className="sr-only">Unit</span>
      <select
        aria-label="Switch unit"
        value={unitId}
        onChange={onChange}
        className={[
          "min-w-0 flex-1 cursor-pointer appearance-none bg-transparent pr-5 text-xs font-semibold outline-none",
          dark ? "text-slate-100" : "text-slate-700",
        ].join(" ")}
      >
        {units.map((u) => (
          <option key={u.id} value={u.id} className="text-slate-900">
            {u.short_name}
          </option>
        ))}
      </select>
      <ChevronDown className="pointer-events-none absolute right-2 h-3.5 w-3.5 opacity-70" />
    </label>
  );
}
