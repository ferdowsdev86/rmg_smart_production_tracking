import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Camera, Check, Cpu, Keyboard, Loader2, Trash2, X } from "lucide-react";
import api from "../../lib/api";
import BarcodeCameraScanner from "../BarcodeCameraScanner";

/**
 * Give one station of the line layout its IoT device (the machine number the
 * device reports under): scan the machine's QR label with the camera, use a
 * scanner gun / type the number, or pick it from the line's machines.
 *
 * A sheet from the bottom on a phone, a centred dialog on a tablet / desktop.
 *
 * props
 *   slot      the layout position ({slot_no, layout_id, machine_type, machine_no, operations})
 *   lineNo / floor   the line the layout is for
 *   usedBy    {machine no: [station labels]} for machines already on a station
 *   onAssign(machine | null)   machine = {machine_no, machine_type, id, line_no, same_line, type_match}
 *   onClose()
 */
export default function IotAssignDialog({ slot, lineNo, floor, usedBy = {}, onAssign, onClose }) {
  const [text, setText] = useState("");
  const [camera, setCamera] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const inputRef = useRef(null);
  const label = slot.layout_id ?? slot.slot_no;

  const listQ = useQuery({
    queryKey: ["lp-iot-machines", lineNo, floor, slot.machine_type],
    queryFn: () =>
      api
        .get("/line-planner/erp/available-machines/", {
          params: { line_no: lineNo, floor: floor ?? undefined, type: slot.machine_type || "-" },
        })
        .then((r) => r.data),
    enabled: !!lineNo,
    staleTime: 60_000,
  });
  // a machine entered twice in line_layout is one device
  const machines = useMemo(() => {
    const seen = new Set();
    return (Array.isArray(listQ.data) ? listQ.data : []).filter((m) => !seen.has(m.machine_no) && seen.add(m.machine_no));
  }, [listQ.data]);

  // a scanner gun types into the box — keep it focused where there is a
  // real keyboard (on a touch screen it would only pop the keyboard up)
  useEffect(() => {
    if (window.matchMedia?.("(pointer: fine)").matches) inputRef.current?.focus();
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const q = text.trim().toLowerCase();
  const shown = useMemo(() => {
    const digits = q.replace(/^m[\s\-#:]*/i, "");
    const list = q
      ? machines.filter((m) => m.machine_no.includes(digits) || (m.machine_type || "").toLowerCase().includes(q))
      : machines;
    // free machines first, then the ones already standing on a station
    return [...list].sort((a, b) => Number(!!usedBy[a.machine_no]) - Number(!!usedBy[b.machine_no]));
  }, [machines, q, usedBy]);

  // a scanned / typed code: a machine of the list is taken at once, anything
  // else (the Machine List QR, a machine of another line) is asked of the server
  async function submit(code) {
    const raw = String(code || "").trim();
    if (!raw || busy) return;
    setError("");
    const plain = raw.replace(/^m[\s\-#:]*/i, "");
    const local = /^\d+$/.test(plain) ? machines.find((m) => m.machine_no === String(Number(plain))) : null;
    if (local) return onAssign(local);
    setBusy(true);
    try {
      const { data } = await api.get("/line-planner/erp/resolve-machine/", {
        params: { code: raw, line_no: lineNo, type: slot.machine_type || undefined },
      });
      onAssign(data);
    } catch (err) {
      setError(err?.response?.data?.detail || "Could not look this code up — try again.");
      setCamera(false);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-slate-900/50 sm:items-center sm:p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`IoT device for station ${label}`}
        className="flex max-h-[92vh] w-full flex-col overflow-hidden rounded-t-2xl bg-white shadow-2xl sm:max-w-md sm:rounded-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* header */}
        <div className="flex items-start justify-between gap-3 bg-gradient-to-r from-cyan-500 to-teal-500 px-4 py-3 text-white">
          <div className="min-w-0">
            <div className="flex items-center gap-2 text-base font-bold">
              <Cpu className="h-4 w-4" /> IoT device · Station {label}
            </div>
            <div className="mt-0.5 truncate text-xs text-cyan-50">
              <span className="mr-1.5 rounded bg-white/20 px-1 font-semibold uppercase">{slot.machine_type || "—"}</span>
              {(slot.operations || []).map((o) => o.operation_name).join(" + ")}
            </div>
          </div>
          <button type="button" onClick={onClose} className="rounded-lg bg-white/20 p-1.5 hover:bg-white/30" aria-label="Close">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-3 overflow-y-auto p-4">
          {/* the device the station has now */}
          {slot.machine_no || slot.pending ? (
            <div className="flex items-center justify-between gap-2 rounded-xl border border-teal-200 bg-teal-50 px-3 py-2">
              <div className="text-sm text-teal-900">
                {slot.pending ? "Pending save" : <>Now: <b className="tabular-nums">{slot.machine_no}</b></>}
                {slot.machine_actual_type ? <span className="ml-1 text-xs text-teal-700">({slot.machine_actual_type})</span> : null}
              </div>
              <button type="button" onClick={() => onAssign(null)} className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50">
                <Trash2 className="h-3.5 w-3.5" /> Remove
              </button>
            </div>
          ) : null}

          {/* scan with the camera */}
          <button
            type="button"
            onClick={() => {
              setError("");
              setCamera((v) => !v);
            }}
            className={`flex h-12 w-full items-center justify-center gap-2 rounded-xl text-sm font-bold ${camera ? "bg-slate-200 text-slate-700" : "bg-teal-600 text-white shadow hover:bg-teal-700"}`}
          >
            <Camera className="h-5 w-5" /> {camera ? "Close the camera" : "Scan the machine's QR label"}
          </button>

          {/* a scanner gun, or typing the number */}
          <form
            className="flex items-stretch gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              submit(text);
            }}
          >
            <div className="relative min-w-0 flex-1">
              <Keyboard className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <input
                ref={inputRef}
                value={text}
                onChange={(e) => {
                  setText(e.target.value);
                  setError("");
                }}
                inputMode="text"
                autoComplete="off"
                placeholder="Scanner gun, or type the device no."
                className="h-11 w-full rounded-lg border border-slate-300 pl-8 pr-3 text-sm focus:border-teal-500 focus:outline-none focus:ring-2 focus:ring-teal-100"
              />
            </div>
            <button type="submit" disabled={!text.trim() || busy} className="inline-flex h-11 items-center gap-1.5 rounded-lg border border-teal-600 bg-white px-3 text-sm font-semibold text-teal-700 hover:bg-teal-50 disabled:opacity-50">
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />} Assign
            </button>
          </form>

          <BarcodeCameraScanner
            open={camera}
            hint="Point the camera at the machine's QR label"
            onDecode={(code) => submit(code)}
            onClose={() => setCamera(false)}
          />

          {error ? <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-700">{error}</div> : null}

          {/* or pick from the machines of the line */}
          <div>
            <div className="mb-1 flex items-center justify-between text-[11px] font-bold uppercase tracking-wide text-slate-500">
              <span>Or select from the list</span>
              <span className="font-semibold normal-case text-slate-400">{listQ.isLoading ? "loading…" : `${shown.length} machine${shown.length === 1 ? "" : "s"}`}</span>
            </div>
            <ul className="max-h-[38vh] divide-y divide-slate-100 overflow-y-auto rounded-xl border border-slate-200">
              {shown.map((m) => {
                const current = String(slot.machine_no || "") === m.machine_no;
                // the other stations this device already serves
                const on = (usedBy[m.machine_no] || []).filter((st) => String(st) !== String(slot.layout_id ?? slot.slot_no));
                return (
                  <li key={`${m.line_no}-${m.machine_no}`}>
                    <button
                      type="button"
                      onClick={() => onAssign(m)}
                      className={`flex min-h-[44px] w-full items-center gap-2 px-3 py-2 text-left hover:bg-teal-50 ${current ? "bg-teal-50" : ""}`}
                    >
                      <Cpu className={`h-4 w-4 shrink-0 ${current ? "text-teal-600" : "text-slate-400"}`} />
                      <span className="text-sm font-bold tabular-nums text-slate-800">{m.machine_no}</span>
                      <span className="truncate text-xs text-slate-500">{m.machine_type || "type not set"}</span>
                      <span className="ml-auto flex shrink-0 items-center gap-1">
                        {!m.same_line ? <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-800">Line {m.line_no}</span> : null}
                        {m.type_match ? (
                          <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-bold text-emerald-800">type ✓</span>
                        ) : (
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-500">other type</span>
                        )}
                        {current ? (
                          <span className="rounded bg-teal-600 px-1.5 py-0.5 text-[10px] font-bold text-white">this station</span>
                        ) : on.length ? (
                          <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-bold text-slate-700" title={`Already on station ${on.join(", ")} — selecting it adds this station; station ${on.join(", ")} keeps the device`}>on St {on.join(", ")}</span>
                        ) : null}
                      </span>
                    </button>
                  </li>
                );
              })}
              {!listQ.isLoading && !shown.length ? (
                <li className="px-3 py-6 text-center text-xs text-slate-400">
                  {q ? "No machine of this line matches — press Assign to look the code up." : "No IoT machine is registered on this line."}
                </li>
              ) : null}
            </ul>
          </div>
        </div>
      </div>
    </div>
  );
}
