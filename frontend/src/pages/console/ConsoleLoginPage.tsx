import { useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { ArrowLeft, KeyRound, Settings, ShieldAlert } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { ApiErrorBanner } from "@/components/console/console-ui";
import { safeConsoleReturnPath } from "@/lib/route-protection";

export const ConsoleLoginPage = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const {
    config,
    capabilities,
    session,
    authStatus,
    authReason,
    loginWithCredentials,
  } = useConsoleEnvironment();

  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<Error | null>(null);

  const rawFrom = (location.state as { from?: { pathname?: string } } | null)?.from?.pathname;
  const fromPath = safeConsoleReturnPath(rawFrom);

  if (session) {
    return <Navigate to={fromPath === "/console/login" ? "/console" : fromPath} replace />;
  }

  const loginOp = capabilities.auth.login;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!identifier.trim() || !password) {
      setError(new Error("Enter both your account identifier and password."));
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await loginWithCredentials(identifier.trim(), password);
      setPassword("");
      navigate(fromPath === "/console/login" ? "/console" : fromPath, { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err : new Error("Authentication failed."));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="mx-auto max-w-[480px] py-6 ipad:py-12">
      <div className="console-panel border border-solid border-white/18 p-6 ipad:p-8">
        <div className="flex items-center gap-2.5 border-b border-solid border-white/14 pb-4">
          <KeyRound className="size-5 text-cyan-300" aria-hidden="true" />
          <div>
            <h1 className="font-gemunu text-[26px] leading-[28px] font-medium text-white">
              Sign in to ModelShip Console
            </h1>
            <p className="mt-0.5 font-geist text-[12.5px] text-white/55">
              Access tokens remain strictly in browser memory and rotate automatically.
            </p>
          </div>
        </div>

        {(authStatus === "expired" || authStatus === "revoked") && (
          <div
            role="status"
            className="mt-4 flex items-start gap-2.5 border border-solid border-amber-500/45 bg-amber-500/10 p-3.5 font-geist text-[12.5px] text-amber-200"
          >
            <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <div>
              <p className="font-medium text-white">
                {authStatus === "revoked" ? "Session revoked" : "Session expired"}
              </p>
              <p className="mt-0.5 text-amber-100/80">
                {authReason ?? "Please sign in again to obtain a fresh access token."}
              </p>
            </div>
          </div>
        )}

        <div className="mt-5">
          {!config.baseUrl || !loginOp ? (
            <div className="space-y-4">
              <p className="font-geist text-[13.5px] leading-[21px] text-white/70">
                {!config.baseUrl
                  ? "Configure your ModelShip Control Plane API URL in Settings before authenticating."
                  : "The connected backend OpenAPI specification does not expose a login endpoint (POST /auth/login or /auth/token)."}
              </p>
              <div className="flex flex-wrap items-center gap-3">
                <Link
                  to="/console/settings"
                  className="inline-flex h-[40px] items-center gap-2 border border-solid border-cyan-400/55 bg-cyan-500/[0.12] px-4 font-geist text-[13px] font-medium text-cyan-100 hover:bg-cyan-500/[0.2]"
                >
                  <Settings className="size-4" aria-hidden="true" />
                  <span>Open API Settings</span>
                </Link>
                <Link
                  to="/console"
                  className="inline-flex h-[40px] items-center gap-2 border border-solid border-white/20 px-4 font-geist text-[13px] font-medium text-white/80 hover:border-white/50"
                >
                  <ArrowLeft className="size-4" aria-hidden="true" />
                  <span>Back to Overview</span>
                </Link>
              </div>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="space-y-4">
              <p className="font-geist text-[12.5px] text-white/55">
                Authenticating via{" "}
                <span className="font-geist-mono text-cyan-300">
                  {loginOp.method} {loginOp.path}
                </span>
              </p>

              <ApiErrorBanner error={error} />

              <div className="space-y-1.5">
                <label
                  htmlFor="login-page-identifier"
                  className="block font-geist text-[12.5px] font-medium text-white/80"
                >
                  Email or username
                </label>
                <input
                  id="login-page-identifier"
                  type="text"
                  autoComplete="username"
                  value={identifier}
                  onChange={(e) => setIdentifier(e.target.value)}
                  placeholder="engineer@company.com"
                  className="h-[42px] w-full border border-solid border-white/16 bg-[#141414] px-3 font-geist text-[13.5px] text-white placeholder:text-white/35 focus-visible:outline-2 focus-visible:outline-cyan-400"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="login-page-password"
                  className="block font-geist text-[12.5px] font-medium text-white/80"
                >
                  Password
                </label>
                <input
                  id="login-page-password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="h-[42px] w-full border border-solid border-white/16 bg-[#141414] px-3 font-geist text-[13.5px] text-white focus-visible:outline-2 focus-visible:outline-cyan-400"
                />
              </div>

              <button
                type="submit"
                disabled={submitting}
                className="inline-flex h-[42px] w-full cursor-pointer items-center justify-center border border-solid border-cyan-400/60 bg-cyan-400 px-5 font-geist text-[13.5px] font-medium text-[#111418] transition-opacity hover:opacity-90 disabled:opacity-50"
              >
                {submitting ? "Signing in..." : "Sign In"}
              </button>
            </form>
          )}
        </div>
      </div>
    </div>
  );
};
