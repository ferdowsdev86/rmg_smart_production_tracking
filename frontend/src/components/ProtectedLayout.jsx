import { useEffect } from "react";
import { Navigate, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Building2, LogOut } from "lucide-react";
import api from "../lib/api";
import { queryClient } from "../lib/queryClient";
import { useAuthStore } from "../store/useAuthStore";

/**
 * Gate for every signed-in page. Besides requiring a token it loads the
 * user's profile (GET /auth/me/) so the units they may work in are known
 * before any page asks the API for data — every request is unit-scoped.
 */
export function ProtectedLayout() {
  const token = useAuthStore((s) => s.accessToken);
  const units = useAuthStore((s) => s.units);
  const unitId = useAuthStore((s) => s.unitId);
  const setProfile = useAuthStore((s) => s.setProfile);
  const clearSession = useAuthStore((s) => s.clearSession);
  const location = useLocation();
  const navigate = useNavigate();

  const meQ = useQuery({
    queryKey: ["auth-me", token],
    queryFn: async () => (await api.get("/auth/me/")).data,
    enabled: !!token,
    staleTime: 60_000,
  });

  useEffect(() => {
    if (meQ.data) setProfile(meQ.data);
  }, [meQ.data, setProfile]);

  if (!token) {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  function logout() {
    clearSession();
    queryClient.clear();
    navigate("/login", { replace: true });
  }

  if (units === null) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-page px-4">
        <div className="text-center">
          {meQ.isError ? (
            <>
              <p className="text-sm text-slate-700">Could not load your account.</p>
              <div className="mt-3 flex justify-center gap-2">
                <button
                  type="button"
                  onClick={() => meQ.refetch()}
                  className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white"
                >
                  Try again
                </button>
                <button
                  type="button"
                  onClick={logout}
                  className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm text-slate-700"
                >
                  Sign out
                </button>
              </div>
            </>
          ) : (
            <p className="text-sm text-slate-500">Loading your units…</p>
          )}
        </div>
      </div>
    );
  }

  if (!units.length || !unitId) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-page px-4">
        <div className="w-full max-w-md rounded-2xl border border-slate-100 bg-white p-8 text-center shadow-card">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-amber-50 text-amber-600">
            <Building2 className="h-6 w-6" />
          </div>
          <h1 className="mt-4 text-lg font-semibold text-slate-900">No unit assigned</h1>
          <p className="mt-1 text-sm text-slate-600">
            Your account does not have access to any unit yet. Ask an administrator to assign
            you a unit, then sign in again.
          </p>
          <button
            type="button"
            onClick={logout}
            className="mt-5 inline-flex items-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white"
          >
            <LogOut className="h-4 w-4" />
            Sign out
          </button>
        </div>
      </div>
    );
  }

  return <Outlet />;
}
