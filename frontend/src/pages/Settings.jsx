import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Check, ShieldCheck } from "lucide-react";
import toast from "react-hot-toast";
import api from "../lib/api";
import { useAuthStore } from "../store/useAuthStore";

function sameSet(a, b) {
  if (a.length !== b.length) return false;
  const s = new Set(a);
  return b.every((x) => s.has(x));
}

/** One user row: tick the units they may work in, then Save. */
function UserUnitsRow({ user, units, saving, onSave }) {
  const [picked, setPicked] = useState(user.unit_ids);
  const dirty = !sameSet(picked, user.unit_ids);

  const hasAll = units.length > 0 && units.every((u) => picked.includes(u.id));

  function toggle(id) {
    setPicked((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]));
  }

  // one click for "this user may work in every unit" (or to clear the row)
  function toggleAll() {
    setPicked(hasAll ? [] : units.map((u) => u.id));
  }

  return (
    <tr className="border-t border-slate-100 align-top">
      <td className="px-3 py-3">
        <div className="text-sm font-semibold text-slate-900">{user.username}</div>
        <div className="mt-0.5 flex flex-wrap gap-1 text-[10px] font-semibold uppercase tracking-wide">
          {user.is_superuser ? (
            <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-indigo-700">Admin</span>
          ) : null}
          {!user.is_active ? (
            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-500">Inactive</span>
          ) : null}
          {picked.length === 0 ? (
            <span className="rounded bg-amber-50 px-1.5 py-0.5 text-amber-700">No unit</span>
          ) : (
            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">
              {hasAll ? "All units" : `${picked.length} unit${picked.length > 1 ? "s" : ""}`}
            </span>
          )}
        </div>
      </td>
      <td className="px-3 py-3">
        <div className="flex flex-wrap gap-1.5">
          <button
            type="button"
            onClick={toggleAll}
            aria-pressed={hasAll}
            title={hasAll ? "Remove every unit" : "Give access to every unit"}
            className={[
              "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-semibold transition-colors",
              hasAll
                ? "border-emerald-600 bg-emerald-600 text-white"
                : "border-dashed border-slate-300 bg-slate-50 text-slate-700 hover:border-slate-400",
            ].join(" ")}
          >
            {hasAll ? <Check className="h-3 w-3" /> : null}
            All units
          </button>
          {units.map((u) => {
            const on = picked.includes(u.id);
            return (
              <button
                key={u.id}
                type="button"
                onClick={() => toggle(u.id)}
                title={u.name}
                aria-pressed={on}
                className={[
                  "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-semibold transition-colors",
                  on
                    ? "border-blue-600 bg-blue-600 text-white"
                    : "border-slate-200 bg-white text-slate-600 hover:border-slate-300",
                ].join(" ")}
              >
                {on ? <Check className="h-3 w-3" /> : null}
                {u.short_name}
              </button>
            );
          })}
        </div>
      </td>
      <td className="px-3 py-3 text-right">
        <button
          type="button"
          disabled={!dirty || saving}
          onClick={() => onSave(user, picked)}
          className="rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-40"
        >
          {saving ? "Saving…" : "Save"}
        </button>
      </td>
    </tr>
  );
}

function UnitAccessManager() {
  const qc = useQueryClient();
  const myName = useAuthStore((s) => s.username);
  const [savingId, setSavingId] = useState(null);

  const accessQ = useQuery({
    queryKey: ["unit-access"],
    queryFn: async () => (await api.get("/auth/unit-access/")).data,
  });

  const saveM = useMutation({
    mutationFn: async ({ user, unitIds }) =>
      (await api.put(`/auth/unit-access/${user.id}/`, { unit_ids: unitIds })).data,
    onMutate: ({ user }) => setSavingId(user.id),
    onSettled: () => setSavingId(null),
    onSuccess: (data, { user }) => {
      toast.success(`Unit access updated for ${data.username}`);
      qc.invalidateQueries({ queryKey: ["unit-access"] });
      // my own units changed → reload my profile so the switcher follows
      if (user.username === myName) qc.invalidateQueries({ queryKey: ["auth-me"] });
    },
    onError: (err) => toast.error(err.response?.data?.detail || "Could not update unit access"),
  });

  const units = accessQ.data?.units || [];
  const users = accessQ.data?.users || [];

  return (
    <section className="rounded-2xl border border-slate-100 bg-white shadow-card">
      <div className="flex items-start gap-3 border-b border-slate-100 px-4 py-4">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
          <ShieldCheck className="h-5 w-5" />
        </div>
        <div>
          <h2 className="text-sm font-semibold text-slate-900">Unit access</h2>
          <p className="mt-0.5 text-xs text-slate-600">
            Choose the units each user may work in. A user with several units can switch between
            them after signing in; a user with one unit only ever sees that unit; a user with no
            unit cannot use the app.
          </p>
        </div>
      </div>
      {accessQ.isLoading ? (
        <p className="px-4 py-6 text-sm text-slate-500">Loading…</p>
      ) : accessQ.isError ? (
        <p className="px-4 py-6 text-sm text-rose-600">Could not load unit access.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-left">
            <thead>
              <tr className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                <th className="px-3 py-2">User</th>
                <th className="px-3 py-2">Units</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <UserUnitsRow
                  // remount when the saved grants change so the row resets
                  key={`${u.id}:${u.unit_ids.join(",")}`}
                  user={u}
                  units={units}
                  saving={savingId === u.id}
                  onSave={(user, unitIds) => {
                    if (user.username === myName && unitIds.length === 0) {
                      toast.error("You cannot remove every unit from your own account.");
                      return;
                    }
                    saveM.mutate({ user, unitIds });
                  }}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export default function Settings() {
  const units = useAuthStore((s) => s.units) || [];
  const unitId = useAuthStore((s) => s.unitId);
  const username = useAuthStore((s) => s.username);
  const isSuperuser = useAuthStore((s) => s.isSuperuser);
  const active = useMemo(() => units.find((u) => u.id === unitId), [units, unitId]);

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-2xl font-semibold text-slate-900">Settings</h1>
        <p className="text-sm text-slate-600 mt-1">Application preferences and integrations.</p>
      </header>

      <section className="rounded-2xl border border-slate-100 bg-white px-4 py-4 shadow-card">
        <div className="flex items-start gap-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600">
            <Building2 className="h-5 w-5" />
          </div>
          <div className="min-w-0">
            <h2 className="text-sm font-semibold text-slate-900">Your units</h2>
            <p className="mt-0.5 text-xs text-slate-600">
              Signed in as <span className="font-semibold">{username || "—"}</span>. Dashboards,
              forms and reports show the data of the active unit only
              {units.length > 1 ? " — switch unit from the sidebar." : "."}
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {units.map((u) => (
                <span
                  key={u.id}
                  title={u.name}
                  className={[
                    "rounded-full border px-2.5 py-1 text-xs font-semibold",
                    u.id === active?.id
                      ? "border-blue-600 bg-blue-600 text-white"
                      : "border-slate-200 bg-white text-slate-600",
                  ].join(" ")}
                >
                  {u.short_name}
                  {u.id === active?.id ? " · active" : ""}
                </span>
              ))}
            </div>
          </div>
        </div>
      </section>

      {isSuperuser ? <UnitAccessManager /> : null}
    </div>
  );
}
