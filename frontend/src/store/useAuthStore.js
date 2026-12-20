import { create } from "zustand";

const STORAGE_ACCESS = "access_token";
const STORAGE_REFRESH = "refresh_token";
const STORAGE_UNIT = "active_unit";

function storedUnit() {
  if (typeof localStorage === "undefined") return null;
  const raw = Number(localStorage.getItem(STORAGE_UNIT));
  return Number.isFinite(raw) && raw > 0 ? raw : null;
}

export const useAuthStore = create((set, get) => ({
  accessToken: typeof localStorage !== "undefined" ? localStorage.getItem(STORAGE_ACCESS) : null,
  refreshToken: typeof localStorage !== "undefined" ? localStorage.getItem(STORAGE_REFRESH) : null,
  username: null,
  // unit-wise separation: the units this user may work in, and the one that
  // is active now (sent to the API as X-Unit-Id on every request)
  units: null, // null = not loaded yet
  unitId: storedUnit(),
  isSuperuser: false,
  // view-only account: the server refuses every change it tries to make
  displayOnly: false,
  setSession: ({ access, refresh, username }) => {
    if (access) localStorage.setItem(STORAGE_ACCESS, access);
    if (refresh) localStorage.setItem(STORAGE_REFRESH, refresh);
    set({
      accessToken: access ?? get().accessToken,
      refreshToken: refresh ?? get().refreshToken,
      username: username ?? get().username,
    });
  },
  // called with GET /auth/me/ — keeps the stored unit when the user still has
  // it, otherwise falls back to their first unit (or none)
  setProfile: (me) => {
    const units = Array.isArray(me?.units) ? me.units : [];
    const current = get().unitId;
    const unitId = units.some((u) => u.id === current) ? current : units[0]?.id ?? null;
    if (unitId) localStorage.setItem(STORAGE_UNIT, String(unitId));
    else localStorage.removeItem(STORAGE_UNIT);
    set({
      units,
      unitId,
      username: me?.username ?? get().username,
      isSuperuser: !!me?.is_superuser,
      displayOnly: !!me?.display_only,
    });
  },
  setUnit: (unitId) => {
    if (!(get().units || []).some((u) => u.id === unitId)) return;
    localStorage.setItem(STORAGE_UNIT, String(unitId));
    set({ unitId });
  },
  clearSession: () => {
    localStorage.removeItem(STORAGE_ACCESS);
    localStorage.removeItem(STORAGE_REFRESH);
    // the last unit stays remembered on this device; the next sign-in only
    // keeps it if that user was granted it (see setProfile)
    set({
      accessToken: null,
      refreshToken: null,
      username: null,
      units: null,
      unitId: storedUnit(),
      isSuperuser: false,
      displayOnly: false,
    });
  },
}));
