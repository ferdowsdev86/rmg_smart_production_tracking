import { useEffect, useRef, useState } from "react";
import { Html5Qrcode } from "html5-qrcode";
import { Camera, CameraOff, ImageUp, Loader2, RotateCw, SwitchCamera, X } from "lucide-react";
import { decodePhoto } from "../lib/scanPhoto";

const REGION_ID = "qc-barcode-camera";
const PHOTO_REGION_ID = "qc-barcode-photo";
const FACING_KEY = "qc-camera-facing";

/**
 * Why the browser refused the camera. Chrome says it in the error text:
 *   "Permission denied"            this site is blocked in the browser
 *   "Permission denied by system"  the phone has not allowed the browser itself
 *   "Permission dismissed"         the question was closed without an answer
 * The site's own permission state settles the cases the text leaves open.
 */
function refusalFromMessage(msg, state) {
  if (/by system/i.test(msg)) return "system";
  if (/dismissed/i.test(msg)) return "dismissed";
  if (state === "granted") return "system"; // the site is allowed, so it is the phone that refuses
  if (state === "prompt") return "dismissed"; // nothing is remembered, so it can be asked again
  return "blocked";
}

async function cameraPermissionState() {
  try {
    const st = await navigator.permissions.query({ name: "camera" });
    return st.state;
  } catch (e) {
    return null; // the browser cannot tell
  }
}

// what to do about each refusal — nothing in the page can switch the
// permission back on, only the person holding the phone can
const HELP = {
  blocked: {
    title: "The browser is blocking the camera for this site",
    steps: [
      "Tap the icon at the left of the address bar (lock or sliders).",
      "Permissions → Camera → Allow.",
      "Press Try again.",
    ],
    note: "No Camera there? Chrome ⋮ → Settings → Site settings → Camera → this site → Allow.",
  },
  system: {
    title: "The phone has not allowed the browser to use the camera",
    steps: [
      "Phone Settings → Apps → Chrome → Permissions → Camera.",
      "Choose “Allow only while using the app”.",
      "Come back here and press Try again.",
    ],
  },
  dismissed: {
    title: "The camera question was closed",
    steps: ["Press Try again.", "Choose Allow when the browser asks."],
    note: "Nothing asked? Tap the icon at the left of the address bar → Permissions → Camera → Allow.",
  },
};
const DENIED = new Set(Object.keys(HELP));

/**
 * Live camera barcode scanner (html5-qrcode). Opens the back camera and
 * fires onDecode(text) once on a successful read.
 *
 * Browsers only allow the live camera on secure origins (HTTPS or
 * localhost), and only once the person has allowed it. When it cannot be
 * opened the panel says exactly what to change and offers "Take a photo",
 * which reads the code from a picture taken with the phone's own camera app
 * — that needs no permission for the site and works on plain HTTP too.
 *
 * props
 *   onDecode(text)        a code was read (live or from a photo)
 *   onClose()
 *   onReady()             the live camera started
 *   onUnavailable(why)    "denied" | "missing" | "insecure"
 */
export default function BarcodeCameraScanner({ open, onDecode, onClose, onReady, onUnavailable, hint }) {
  const scannerRef = useRef(null);
  const decodedRef = useRef(false);
  const fileRef = useRef(null);
  const aliveRef = useRef(true);
  // null | { kind: "insecure" | "blocked" | "system" | "dismissed" | "missing" | "other", detail }
  const [error, setError] = useState(null);
  const [starting, setStarting] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [photo, setPhoto] = useState(null); // null | "busy" | "failed"
  // "environment" = back camera, "user" = front camera. Remembered per device.
  const [facing, setFacing] = useState(
    () => localStorage.getItem(FACING_KEY) || "environment",
  );

  function toggleFacing() {
    const next = facing === "environment" ? "user" : "environment";
    localStorage.setItem(FACING_KEY, next);
    setFacing(next);
  }

  const secureOrigin =
    typeof window !== "undefined" &&
    (window.isSecureContext ||
      window.location.hostname === "localhost" ||
      window.location.hostname === "127.0.0.1");

  const httpsUrl =
    typeof window !== "undefined"
      ? `https://${window.location.hostname}:9443${window.location.pathname}`
      : "";

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    setPhoto(null);
    if (!secureOrigin) {
      setError({ kind: "insecure" });
      if (onUnavailable) setTimeout(() => onUnavailable("insecure"), 0);
      return undefined;
    }

    let cancelled = false;
    decodedRef.current = false;
    setError(null);
    setStarting(true);

    let scanner;
    try {
      scanner = new Html5Qrcode(REGION_ID, { verbose: false });
    } catch (err) {
      setStarting(false);
      setError({ kind: "missing" });
      if (onUnavailable) setTimeout(() => onUnavailable("missing"), 0);
      return undefined;
    }
    scannerRef.current = scanner;

    scanner
      .start(
        { facingMode: facing },
        {
          fps: 10,
          qrbox: (w, h) => ({
            width: Math.floor(Math.min(w, 500) * 0.9),
            height: Math.floor(Math.min(h, 500) * 0.45),
          }),
        },
        (text) => {
          if (decodedRef.current) return;
          decodedRef.current = true;
          onDecode((text || "").trim());
        },
        () => {}, // per-frame decode misses — ignore
      )
      .then(() => {
        if (cancelled) return;
        setStarting(false);
        if (onReady) onReady();
      })
      .catch(async (err) => {
        if (cancelled) return;
        const msg = String(err?.message || err);
        const denied = msg.includes("NotAllowedError") || msg.includes("Permission");
        const missing = msg.includes("NotFoundError") || msg.includes("NotReadableError") || msg.includes("no camera") || msg.includes("Requested device not found");
        const kind = denied
          ? refusalFromMessage(msg, await cameraPermissionState())
          : missing
            ? "missing"
            : "other";
        if (cancelled) return;
        setStarting(false);
        setError({ kind, detail: msg });
        // No camera on this device (or hard-blocked): tell the page so it
        // stops auto-opening the camera and works scanner-gun/typing only.
        if ((denied || missing) && onUnavailable) setTimeout(() => onUnavailable(denied ? "denied" : "missing"), 0);
      });

    return () => {
      cancelled = true;
      const s = scannerRef.current;
      scannerRef.current = null;
      if (s) {
        // html5-qrcode's stop() THROWS synchronously when the camera never
        // actually started (e.g. no camera on the device) — guard everything.
        try {
          const st = s.stop();
          if (st && typeof st.then === "function") {
            st.then(() => s.clear()).catch(() => {});
          }
        } catch (e) {
          try {
            s.clear();
          } catch (e2) {
            /* nothing left to clean */
          }
        }
      }
    };
  }, [open, secureOrigin, facing, attempt]); // eslint-disable-line react-hooks/exhaustive-deps

  // the moment the person allows the camera in the browser, open it —
  // without making them come back and press anything
  const refused = open && DENIED.has(error?.kind);
  useEffect(() => {
    if (!refused) return undefined;
    let live = true;
    let status = null;
    (async () => {
      try {
        const st = await navigator.permissions.query({ name: "camera" });
        if (!live) return;
        status = st;
        st.onchange = () => {
          if (st.state === "granted") setAttempt((n) => n + 1);
        };
      } catch (e) {
        /* the browser cannot tell — Try again still works */
      }
    })();
    return () => {
      live = false;
      if (status) status.onchange = null;
    };
  }, [refused]);

  async function onPhoto(e) {
    const file = e.target.files?.[0];
    e.target.value = ""; // the same picture can be chosen again
    if (!file) return;
    setPhoto("busy");
    try {
      const text = await decodePhoto(file, PHOTO_REGION_ID);
      if (!aliveRef.current) return;
      setPhoto(null);
      onDecode(text);
    } catch (err) {
      if (aliveRef.current) setPhoto("failed");
    }
  }

  if (!open) return null;

  const help = HELP[error?.kind];
  const title =
    help?.title ||
    (error?.kind === "insecure"
      ? "The live camera only works on the HTTPS address"
      : error?.kind === "missing"
        ? "No camera could be opened on this device"
        : error
          ? "Could not open the camera"
          : "");

  return (
    <div className="mt-3 rounded-xl border border-slate-200 bg-slate-900 p-3">
      <div className="mb-2 flex items-center justify-between gap-2 text-xs text-slate-300">
        <span className="inline-flex items-center gap-1.5">
          <Camera className="h-3.5 w-3.5 shrink-0" />
          {starting ? "Opening camera…" : hint || "Point the camera at the bundle barcode"}
        </span>
        <span className="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            onClick={toggleFacing}
            title="Switch between front and back camera"
            className="inline-flex items-center gap-1 rounded-md bg-emerald-700 px-2 py-1 text-emerald-100 hover:bg-emerald-600"
          >
            <SwitchCamera className="h-3 w-3" />
            {facing === "environment" ? "Back cam" : "Front cam"}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex items-center gap-1 rounded-md bg-slate-700 px-2 py-1 text-slate-200 hover:bg-slate-600"
          >
            <X className="h-3 w-3" />
            Close
          </button>
        </span>
      </div>

      {error ? (
        <div role="alert" className="rounded-lg bg-slate-800 p-3 text-xs text-slate-200">
          <div className="flex items-start gap-2">
            <CameraOff className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
            <div className="min-w-0">
              <div className="text-[13px] font-semibold leading-snug text-amber-300">{title}</div>
              {help ? (
                <>
                  <ol className="mt-1.5 list-decimal space-y-1 pl-4 leading-snug">
                    {help.steps.map((s) => (
                      <li key={s}>{s}</li>
                    ))}
                  </ol>
                  {help.note ? <div className="mt-1.5 leading-snug text-slate-400">{help.note}</div> : null}
                </>
              ) : error.kind === "insecure" ? (
                <div className="mt-1 leading-snug">
                  Open{" "}
                  <a href={httpsUrl} className="break-all font-semibold text-emerald-300 underline">
                    {httpsUrl}
                  </a>{" "}
                  (accept the certificate warning once) — or take a photo of the code below.
                </div>
              ) : error.kind === "other" ? (
                <div className="mt-1 break-words leading-snug text-slate-400">{error.detail}</div>
              ) : null}
            </div>
          </div>

          <div className="mt-3 flex flex-wrap gap-2">
            {error.kind !== "insecure" ? (
              <button
                type="button"
                onClick={() => setAttempt((n) => n + 1)}
                className="inline-flex h-10 items-center gap-1.5 rounded-lg bg-emerald-600 px-3 text-sm font-semibold text-white hover:bg-emerald-500"
              >
                <RotateCw className="h-4 w-4" /> Try again
              </button>
            ) : null}
            <button
              type="button"
              disabled={photo === "busy"}
              onClick={() => fileRef.current?.click()}
              className="inline-flex h-10 items-center gap-1.5 rounded-lg bg-slate-600 px-3 text-sm font-semibold text-white hover:bg-slate-500 disabled:opacity-60"
            >
              {photo === "busy" ? <Loader2 className="h-4 w-4 animate-spin" /> : <ImageUp className="h-4 w-4" />}
              {photo === "busy" ? "Reading the photo…" : "Take a photo instead"}
            </button>
          </div>
          {photo === "failed" ? (
            <div className="mt-2 leading-snug text-rose-300">
              No code found in that photo — hold the phone closer so the label fills the picture, then take it again.
            </div>
          ) : null}

          <input
            ref={fileRef}
            type="file"
            accept="image/*"
            capture={facing}
            onChange={onPhoto}
            className="hidden"
            aria-label="Photo of the code"
          />
          {/* html5-qrcode draws the photo here while it reads it */}
          <div id={PHOTO_REGION_ID} className="hidden" />
        </div>
      ) : null}
      <div id={REGION_ID} className="overflow-hidden rounded-lg [&_video]:w-full" />
    </div>
  );
}
