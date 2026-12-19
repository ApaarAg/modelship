/* eslint-disable */
import { useEffect, useRef, useState, type FormEvent } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { KeyRound, ShieldAlert, X } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { ApiErrorBanner } from "@/components/console/console-ui";
import { dispatchConsoleOpticalPulse } from "@/components/console/ConsoleTransitionLayer";

export const AuthModal = ({ open, onClose }: { open: boolean; onClose: () => void }) => {
  const { capabilities, loginWithCredentials, config, authStatus, authReason } =
    useConsoleEnvironment();
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<Error | null>(null);

  const reducedMotion = useReducedMotion();
  const openerRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    openerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setError(null);
    dispatchConsoleOpticalPulse(1, 0.55);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !submitting) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      if (openerRef.current && openerRef.current.isConnected) {
        openerRef.current.focus();
      }
    };
  }, [open, submitting, onClose]);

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
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err : new Error("Sign in failed."));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          role="dialog"
          aria-modal="true"
          aria-labelledby="console-auth-title"
          initial={reducedMotion ? false : { opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          onClick={(e) => {
            if (e.target === e.currentTarget && !submitting) onClose();
          }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
        >
          <motion.div
            initial={reducedMotion ? false : { opacity: 0, scale: 0.97, y: 8 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={reducedMotion ? undefined : { opacity: 0, scale: 0.98, y: 4 }}
            transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            className="w-full max-w-[440px] border border-solid border-white/22 bg-[#1c1c1c]/95 shadow-2xl backdrop-blur-md"
          >
            <div className="flex items-center justify-between border-b border-solid border-white/14 px-5 py-3.5">
              <div className="flex items-center gap-2">
                <KeyRound className="size-4 text-cyan-300" aria-hidden="true" />
                <h2 id="console-auth-title" className="font-gemunu text-[22px] font-medium text-white">
                  Sign in to Control Plane
                </h2>
              </div>
              <button
                type="button"
                disabled={submitting}
                onClick={onClose}
                aria-label="Close sign in dialog"
                className="inline-flex h-10 w-10 cursor-pointer items-center justify-center border border-solid border-white/16 text-white/75 hover:text-white"
              >
                <X className="size-4" />
              </button>
            </div>

            <div className="p-5">
              {(authStatus === "expired" || authStatus === "revoked") && (
                <div
                  role="status"
                  className="mb-4 flex items-start gap-2.5 border border-solid border-amber-500/45 bg-amber-500/10 p-3 font-geist text-[12px] text-amber-100"
                >
                  <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                  <span>{authReason ?? "Session expired. Please sign in again."}</span>
                </div>
              )}

              {!config.baseUrl || !loginOp ? (
                <div className="space-y-3 font-geist text-[13.5px] leading-[20px] text-white/70">
                  <p>
                    {!config.baseUrl
                      ? "Configure a Control Plane API base URL in Settings before authenticating."
                      : "The connected backend OpenAPI specification does not expose a login endpoint (POST /auth/login or /auth/token)."}
                  </p>
                </div>
              ) : (
                <form onSubmit={handleSubmit} className="space-y-4">
                  <p className="font-geist text-[12.5px] text-white/60">
                    Authenticating against{" "}
                    <span className="font-geist-mono text-cyan-300">
                      {loginOp.method} {loginOp.path}
                    </span>
                  </p>

                  <ApiErrorBanner error={error} />

                  <div className="space-y-1.5">
                    <label
                      htmlFor="console-login-id"
                      className="block font-geist text-[12.5px] font-medium text-white/80"
                    >
                      Email or username
                    </label>
                    <input
                      id="console-login-id"
                      type="text"
                      autoComplete="username"
                      value={identifier}
                      onChange={(e) => setIdentifier(e.target.value)}
                      placeholder="engineer@company.com"
                      className="h-[42px] w-full border border-solid border-white/16 bg-[#141414] px-3 font-geist text-[13.5px] text-white placeholder:text-white/35 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-cyan-400"
                    />
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="console-login-password"
                      className="block font-geist text-[12.5px] font-medium text-white/80"
                    >
                      Password
                    </label>
                    <input
                      id="console-login-password"
                      type="password"
                      autoComplete="current-password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      className="h-[42px] w-full border border-solid border-white/16 bg-[#141414] px-3 font-geist text-[13.5px] text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-cyan-400"
                    />
                  </div>

                  <div className="flex items-center justify-end gap-2.5 pt-2">
                    <button
                      type="button"
                      disabled={submitting}
                      onClick={onClose}
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/20 px-4 font-geist text-[13px] font-medium text-white/80 hover:border-white/50"
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      disabled={submitting}
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-cyan-400/60 bg-cyan-400 px-5 font-geist text-[13px] font-medium text-[#111418] transition-opacity hover:opacity-90 disabled:opacity-50"
                    >
                      {submitting ? "Signing in..." : "Sign In"}
                    </button>
                  </div>
                </form>
              )}
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
};
