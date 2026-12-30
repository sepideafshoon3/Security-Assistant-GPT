// src/components/LoginModal.tsx
import { useEffect, useRef, useState } from "react";
import { ShieldCheck, Loader2, X, Eye, EyeOff, ArrowLeft, MailCheck } from "lucide-react";
import {
  fetchAuthConfig,
  requestPasswordReset,
  requestSignupCode,
  type AuthConfig,
} from "../api/auth";

type Mode = "login" | "signup" | "verify" | "forgot" | "reset";

interface LoginModalProps {
  isOpen: boolean;
  onClose: () => void;
  onLogin: (email: string, password: string) => Promise<unknown>;
  onSignup: (email: string, password: string) => Promise<unknown>;
  onCompleteVerifiedSignup: (email: string, code: string, password: string) => Promise<unknown>;
  onResetPassword: (email: string, code: string, newPassword: string) => Promise<unknown>;
  initialMode?: "login" | "signup";
}

const MIN_PASSWORD = 8;

const TITLES: Record<Mode, { title: string; subtitle: string }> = {
  login: { title: "Welcome back", subtitle: "Log in to see your saved conversations." },
  signup: { title: "Create your account", subtitle: "It only takes a few seconds." },
  verify: { title: "Check your email", subtitle: "" },
  forgot: {
    title: "Reset your password",
    subtitle: "Enter your account email and we'll send you a code.",
  },
  reset: { title: "Choose a new password", subtitle: "" },
};

const inputClass =
  "h-11 w-full rounded-xl border border-black/10 dark:border-white/15 bg-white/50 dark:bg-white/5 backdrop-blur-sm px-3.5 text-sm text-slate-900 dark:text-gray-100 placeholder-slate-400 dark:placeholder-white/30 outline-none shadow-[inset_0_1px_0_rgba(255,255,255,0.5)] dark:shadow-[inset_0_1px_0_rgba(255,255,255,0.08)] focus-visible:ring-2 focus-visible:ring-accent-hover focus-visible:bg-white/80 dark:focus-visible:bg-white/10 transition-colors disabled:opacity-50";

const linkClass =
  "text-sm text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200 transition-colors disabled:opacity-50";

export function LoginModal({
  isOpen,
  onClose,
  onLogin,
  onSignup,
  onCompleteVerifiedSignup,
  onResetPassword,
  initialMode = "login",
}: LoginModalProps) {
  const [mode, setMode] = useState<Mode>(initialMode);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const [resendIn, setResendIn] = useState(0);
  const codeInputRef = useRef<HTMLInputElement>(null);

  // Reset the form each time the modal is (re)opened.
  useEffect(() => {
    if (!isOpen) return;
    setMode(initialMode);
    setEmail("");
    setPassword("");
    setCode("");
    setError(null);
    setNotice(null);
    setShowPassword(false);
    setIsSubmitting(false);
    let cancelled = false;
    fetchAuthConfig().then((c) => {
      if (!cancelled) setConfig(c);
    });
    return () => {
      cancelled = true;
    };
  }, [isOpen, initialMode]);

  // Countdown for "resend code".
  useEffect(() => {
    if (resendIn <= 0) return;
    const t = setTimeout(() => setResendIn((s) => s - 1), 1000);
    return () => clearTimeout(t);
  }, [resendIn]);

  useEffect(() => {
    if (mode === "verify" || mode === "reset") codeInputRef.current?.focus();
  }, [mode]);

  // Esc to close + lock background scroll while the modal is open.
  useEffect(() => {
    if (!isOpen) return;

    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", handleEscape);

    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    return () => {
      document.removeEventListener("keydown", handleEscape);
      document.body.style.overflow = previousOverflow;
    };
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const switchMode = (next: Mode) => {
    setError(null);
    setNotice(null);
    setCode("");
    if (next === "login" || next === "signup") setPassword("");
    setMode(next);
  };

  const run = async (fn: () => Promise<void>) => {
    setError(null);
    setNotice(null);
    setIsSubmitting(true);
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const cleanEmail = email.trim();
  const cleanCode = code.replace(/\D/g, "");

  const sendSignupCode = () =>
    run(async () => {
      const r = await requestSignupCode(cleanEmail);
      setResendIn(r.resend_after);
      setMode("verify");
    });

  const sendResetCode = () =>
    run(async () => {
      const r = await requestPasswordReset(cleanEmail);
      setResendIn(r.resend_after);
      setPassword("");
      setMode("reset");
    });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();

    if (mode !== "verify" && !cleanEmail) {
      setError("Enter your email address.");
      return;
    }
    if ((mode === "login" || mode === "signup" || mode === "reset") && !password) {
      setError(mode === "reset" ? "Enter a new password." : "Enter your password.");
      return;
    }
    if ((mode === "signup" || mode === "reset") && password.length < MIN_PASSWORD) {
      setError(`Use at least ${MIN_PASSWORD} characters for your password.`);
      return;
    }
    if ((mode === "verify" || mode === "reset") && cleanCode.length !== 6) {
      setError("Enter the 6-digit code from the email.");
      return;
    }

    if (mode === "login") {
      void run(async () => {
        await onLogin(cleanEmail, password);
        onClose();
      });
    } else if (mode === "signup") {
      if (config?.email_verification_required) {
        void sendSignupCode();
      } else {
        void run(async () => {
          await onSignup(cleanEmail, password);
          onClose();
        });
      }
    } else if (mode === "verify") {
      void run(async () => {
        await onCompleteVerifiedSignup(cleanEmail, cleanCode, password);
        onClose();
      });
    } else if (mode === "forgot") {
      void sendResetCode();
    } else if (mode === "reset") {
      void run(async () => {
        await onResetPassword(cleanEmail, cleanCode, password);
        onClose();
      });
    }
  };

  const resend = () => {
    if (resendIn > 0 || isSubmitting) return;
    if (mode === "verify") {
      void run(async () => {
        const r = await requestSignupCode(cleanEmail);
        setResendIn(r.resend_after);
        setNotice("A new code is on its way.");
      });
    } else {
      void run(async () => {
        const r = await requestPasswordReset(cleanEmail);
        setResendIn(r.resend_after);
        setNotice("A new code is on its way.");
      });
    }
  };

  const { title, subtitle } = TITLES[mode];
  const submitLabel = {
    login: "Log in",
    signup: config?.email_verification_required ? "Continue" : "Sign up",
    verify: "Verify and create account",
    forgot: "Send code",
    reset: "Reset password",
  }[mode];

  const showEmail = mode === "login" || mode === "signup" || mode === "forgot";
  const showPassword_ = mode === "login" || mode === "signup" || mode === "reset";
  const showCode = mode === "verify" || mode === "reset";
  const signupClosed = config !== null && !config.signup_enabled;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="login-modal-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-sm px-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-md max-h-[calc(100dvh-2rem)] overflow-y-auto relative rounded-[32px] border border-white/25 dark:border-white/10 bg-white/60 dark:bg-surface-panel/50 backdrop-blur-2xl backdrop-saturate-150 shadow-[inset_0_1px_0_rgba(255,255,255,0.5),0_0_0_1px_var(--accent-soft),0_24px_60px_-12px_rgba(0,0,0,0.35),0_0_40px_-8px_var(--accent-glow)] p-7 sm:p-10 motion-safe:animate-in motion-safe:fade-in motion-safe:zoom-in-95 duration-200">
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          className="absolute top-4 right-4 w-8 h-8 flex items-center justify-center rounded-full bg-black/5 dark:bg-white/10 border border-black/5 dark:border-white/10 text-fg-tertiary hover:text-fg-primary hover:bg-black/10 dark:hover:bg-white/15 transition-colors"
        >
          <X className="w-4 h-4" aria-hidden />
        </button>

        {(mode === "verify" || mode === "forgot" || mode === "reset") && (
          <button
            type="button"
            onClick={() => switchMode(mode === "verify" ? "signup" : "login")}
            aria-label="Back"
            className="absolute top-4 left-4 w-8 h-8 flex items-center justify-center rounded-full bg-black/5 dark:bg-white/10 border border-black/5 dark:border-white/10 text-fg-tertiary hover:text-fg-primary hover:bg-black/10 dark:hover:bg-white/15 transition-colors"
          >
            <ArrowLeft className="w-4 h-4" aria-hidden />
          </button>
        )}

        <div className="flex flex-col items-center text-center gap-2 mb-7">
          <div className="w-16 h-16 bg-gradient-to-br from-brand-cyan to-brand-green rounded-2xl flex items-center justify-center shadow-[inset_0_1px_0_rgba(255,255,255,0.4),0_8px_24px_-6px_var(--accent-glow)] ring-1 ring-white/30 mb-2">
            {mode === "verify" || mode === "reset" ? (
              <MailCheck className="w-8 h-8 text-black" aria-hidden />
            ) : (
              <ShieldCheck className="w-8 h-8 text-black" aria-hidden />
            )}
          </div>
          <h1 id="login-modal-title" className="text-xl text-slate-900 dark:text-gray-100">
            {title}
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {mode === "verify" || mode === "reset" ? (
              <>
                We sent a 6-digit code to{" "}
                <span className="text-slate-800 dark:text-slate-200 break-all">{cleanEmail}</span>.
              </>
            ) : (
              subtitle
            )}
          </p>
        </div>

        {mode === "signup" && signupClosed ? (
          <div className="flex flex-col gap-4 text-center">
            <p className="text-sm text-slate-600 dark:text-slate-300">
              New sign-ups are closed right now.
            </p>
            <button type="button" className={linkClass} onClick={() => switchMode("login")}>
              Already have an account? Log in
            </button>
          </div>
        ) : (
          <form onSubmit={handleSubmit} noValidate className="relative flex flex-col gap-4">
            {showEmail && (
              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="modal-email"
                  className="text-sm text-slate-700 dark:text-slate-300 px-1"
                >
                  Email
                </label>
                <input
                  id="modal-email"
                  type="email"
                  inputMode="email"
                  autoComplete="email"
                  autoFocus
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                  disabled={isSubmitting}
                  className={inputClass}
                />
              </div>
            )}

            {showCode && (
              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="modal-code"
                  className="text-sm text-slate-700 dark:text-slate-300 px-1"
                >
                  Verification code
                </label>
                <input
                  id="modal-code"
                  ref={codeInputRef}
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={6}
                  value={code}
                  onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
                  placeholder="123456"
                  disabled={isSubmitting}
                  className={`${inputClass} text-center text-lg tracking-[0.5em] font-mono`}
                />
              </div>
            )}

            {showPassword_ && (
              <div className="flex flex-col gap-1.5">
                <div className="flex items-center justify-between px-1">
                  <label
                    htmlFor="modal-password"
                    className="text-sm text-slate-700 dark:text-slate-300"
                  >
                    {mode === "reset" ? "New password" : "Password"}
                  </label>
                  {mode === "login" && config?.password_reset_enabled && (
                    <button
                      type="button"
                      className="text-xs text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200 transition-colors"
                      onClick={() => switchMode("forgot")}
                    >
                      Forgot password?
                    </button>
                  )}
                </div>
                <div className="relative">
                  <input
                    id="modal-password"
                    type={showPassword ? "text" : "password"}
                    autoComplete={mode === "login" ? "current-password" : "new-password"}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={
                      mode === "login" ? "••••••••" : `At least ${MIN_PASSWORD} characters`
                    }
                    disabled={isSubmitting}
                    className={`${inputClass} pr-11`}
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((v) => !v)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 w-8 h-8 flex items-center justify-center rounded-lg text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
                  >
                    {showPassword ? (
                      <EyeOff className="w-4 h-4" aria-hidden />
                    ) : (
                      <Eye className="w-4 h-4" aria-hidden />
                    )}
                  </button>
                </div>
              </div>
            )}

            {error && (
              <p className="text-sm text-red-500 dark:text-red-400 px-1" role="alert">
                {error}
              </p>
            )}
            {notice && !error && (
              <p className="text-sm text-emerald-600 dark:text-emerald-400 px-1" role="status">
                {notice}
              </p>
            )}

            <button
              type="submit"
              disabled={isSubmitting}
              className="mt-2 h-11 w-full rounded-xl bg-gradient-to-r from-brand-cyan to-brand-green text-black text-sm font-medium flex items-center justify-center gap-2 shadow-[inset_0_1px_0_rgba(255,255,255,0.4),0_8px_20px_-6px_var(--accent-glow)] hover:opacity-90 hover:shadow-[inset_0_1px_0_rgba(255,255,255,0.4),0_8px_28px_-4px_var(--accent-glow)] active:scale-[0.98] transition-all disabled:opacity-50 disabled:pointer-events-none"
            >
              {isSubmitting ? (
                <Loader2 className="w-4 h-4 animate-spin" aria-hidden />
              ) : (
                submitLabel
              )}
            </button>

            {showCode && (
              <button
                type="button"
                className={linkClass}
                onClick={resend}
                disabled={resendIn > 0 || isSubmitting}
              >
                {resendIn > 0 ? `Resend code in ${resendIn}s` : "Didn't get it? Resend code"}
              </button>
            )}

            {mode === "login" && (
              <button type="button" className={linkClass} onClick={() => switchMode("signup")}>
                Don't have an account? Sign up
              </button>
            )}
            {mode === "signup" && (
              <button type="button" className={linkClass} onClick={() => switchMode("login")}>
                Already have an account? Log in
              </button>
            )}
          </form>
        )}
      </div>
    </div>
  );
}
