import { useEffect, useState, type ChangeEvent, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ApiError, RequestPasswordReset, confirmPasswordReset } from "../api";
import ThemeToggle from "./ThemeToggle";
import "../styles/auth.css";

// Must match the length the auth router passes to generate_reset_code() (6 or 8).
const CODE_LENGTH = 6;
// = email_service.RESET_CODE_TTL_MINUTES — only used for the "expires in" text.
const RESET_CODE_TTL_MINUTES = 15;
const RESEND_COOLDOWN_SECONDS = 30;

type Step = "email" | "code" | "password" | "done";

const isValidEmail = (value: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value);
const errorText = (err: unknown) => (err instanceof Error ? err.message : "Something went wrong");

// Mirrors email_service._split_code(): "123456" -> "123 456".
// The split point is fixed at half of CODE_LENGTH (not half of what's been typed),
// so a partial code lines up the same way as in the email: "1234" -> "123 4".
function formatCode(digits: string): string {
  const middle = Math.floor(CODE_LENGTH / 2);
  return digits.length > middle ? `${digits.slice(0, middle)} ${digits.slice(middle)}` : digits;
}

const CODE_PLACEHOLDER = formatCode("•".repeat(CODE_LENGTH)); // "••• •••"

// --- Password input with show/hide toggle ----------------------------------

interface PasswordFieldProps {
  label: string;
  name: string;
  value: string;
  onChange: (e: ChangeEvent<HTMLInputElement>) => void;
  error?: string;
  autoFocus?: boolean;
}

// Declared outside ForgotPassword on purpose: a component defined inside another
// component's body is a new type on every render, so React would remount it on
// each keystroke and the input would lose focus.
function PasswordField({ label, name, value, onChange, error, autoFocus }: PasswordFieldProps) {
  const [show, setShow] = useState(false);

  return (
    <div className="auth-field">
      <label className="auth-label" htmlFor={name}>{label}</label>
      <div className="auth-password-wrapper">
        <input
          id={name}
          className="auth-input"
          type={show ? "text" : "password"}
          name={name}
          autoComplete="new-password" // tells password managers to offer/save a new password
          placeholder="Enter a new password"
          value={value}
          onChange={onChange}
          autoFocus={autoFocus}
          required
        />
        <button
          type="button"
          className="auth-eye-btn"
          onClick={() => setShow((s) => !s)}
          aria-label={show ? "Hide password" : "Show password"}
        >
          {show ? (
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M17.94 17.94A10.94 10.94 0 0 1 12 20c-7 0-11-8-11-8a18.9 18.9 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.87 18.87 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24" />
              <line x1="1" y1="1" x2="23" y2="23" />
            </svg>
          ) : (
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
              <circle cx="12" cy="12" r="3" />
            </svg>
          )}
        </button>
      </div>
      {error && <div className="auth-field-error">{error}</div>}
    </div>
  );
}

// --- Page ------------------------------------------------------------------

export default function ForgotPassword() {
  const location = useLocation();
  const navigate = useNavigate();

  const [step, setStep] = useState<Step>("email");
  // Login can pass { email } in router state so the user doesn't retype it.
  const [email, setEmail] = useState<string>(
    () => (location.state as { email?: string } | null)?.email ?? ""
  );
  const [code, setCode] = useState<string>(""); // raw digits only; formatted at render time
  const [password, setPassword] = useState<string>("");
  const [confirm, setConfirm] = useState<string>("");

  const [error, setError] = useState<string>("");           // banner (API errors)
  const [fieldError, setFieldError] = useState<string>(""); // inline, under the current field
  const [loading, setLoading] = useState<boolean>(false);
  const [cooldown, setCooldown] = useState<number>(0);      // seconds until "Resend" is allowed again

  const trimmedEmail = email.trim();

  // Counts the resend cooldown down by one second at a time. Each tick schedules
  // the next one by changing `cooldown`; the cleanup cancels a pending tick if the
  // component unmounts mid-countdown.
  useEffect(() => {
    if (cooldown <= 0) return;
    const id = setTimeout(() => setCooldown((s) => s - 1), 1000);
    return () => clearTimeout(id);
  }, [cooldown]);

  const goTo = (next: Step) => {
    setError("");
    setFieldError("");
    setStep(next);
  };

  // Shared by the first submit and "Resend code". Returns whether it succeeded so
  // callers can decide whether to advance. The backend answers the same way whether
  // or not the email exists, so success here doesn't mean an account was found.
  const sendCode = async (): Promise<boolean> => {
    setLoading(true);
    setError("");
    try {
      await RequestPasswordReset(trimmedEmail);
      setCooldown(RESEND_COOLDOWN_SECONDS);
      return true;
    } catch (err) {
      setError(errorText(err));
      return false;
    } finally {
      setLoading(false);
    }
  };

  // --- Step 1: email ---

  const handleEmailBlur = () => {
    setFieldError(trimmedEmail && !isValidEmail(trimmedEmail) ? "Please enter a valid email address" : "");
  };

  const handleEmailSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!isValidEmail(trimmedEmail)) {
      setFieldError("Please enter a valid email address");
      return;
    }
    if (await sendCode()) {
      setCode("");
      goTo("code");
    }
  };

  // --- Step 2: code ---

  // Strip everything that isn't a digit, so typing letters does nothing and pasting
  // "123 456", "123-456" or "Your code: 123456" all work. There's deliberately no
  // maxLength on the input: it would cut a padded paste off before this runs.
  const handleCodeChange = (e: ChangeEvent<HTMLInputElement>) => {
    setCode(e.target.value.replace(/\D/g, "").slice(0, CODE_LENGTH));
    setFieldError("");
  };

  const handleCodeSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (code.length !== CODE_LENGTH) {
      setFieldError(`Enter the ${CODE_LENGTH}-digit code from the email`);
      return;
    }
    // Only the format is checked here — the backend verifies the code in /confirm.
    goTo("password");
  };

  const handleResend = async () => {
    if (await sendCode()) setCode(""); // a new code most likely replaces the old one
  };

  // --- Step 3: new password ---

  const handlePasswordSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (password !== confirm) {
      setFieldError("Passwords don't match");
      return;
    }

    setLoading(true);
    setError("");
    try {
      await confirmPasswordReset(trimmedEmail, code, password);
      setCode("");
      setPassword("");
      setConfirm("");
      goTo("done");
    } catch (err) {
      if (err instanceof ApiError && err.status === 400) {
        // 400 = code wrong/expired/used/blocked (see api.ts). Send the user back to
        // re-enter or resend it; the passwords stay filled in for the retry.
        setCode("");
        setStep("code");
        setError(err.message);
      } else {
        // e.g. a 422 for password rules: stay here so they can fix it
        setError(errorText(err));
      }
    } finally {
      setLoading(false);
    }
  };

  // --- Step 4: done ---

  // `replace` so the browser's Back button doesn't return to this finished flow.
  // The email goes along in router state so Login can pre-fill it.
  const handleBackToLogin = () => {
    navigate("/login", { replace: true, state: { email: trimmedEmail } });
  };

  const headers: Record<Step, { title: string; subtitle: ReactNode }> = {
    email: {
      title: "Forgot your password?",
      subtitle: "Enter your account's email and we'll send you a reset code.",
    },
    code: {
      title: "Check your email",
      subtitle: (
        <>
          If an account exists for <strong>{trimmedEmail}</strong>, we sent it a {CODE_LENGTH}-digit
          code. It expires in {RESET_CODE_TTL_MINUTES} minutes.
        </>
      ),
    },
    password: {
      title: "Choose a new password",
      subtitle: <>For <strong>{trimmedEmail}</strong></>,
    },
    done: {
      title: "Password updated",
      subtitle: "Your password has been reset. Log in with your new password to continue.",
    },
  };

  return (
    <div className="auth-page">
      <ThemeToggle variant="floating" />
      <div className="auth-card">
        <div className="auth-icon">
          {step === "done" ? (
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <polyline points="20 6 9 17 4 12" />
            </svg>
          ) : (
            <div className="auth-icon-dot" />
          )}
        </div>

        <h1 className="auth-title">{headers[step].title}</h1>
        <p className="auth-subtitle">{headers[step].subtitle}</p>

        {error && <div className="auth-error">{error}</div>}

        {step === "email" && (
          <form onSubmit={handleEmailSubmit}>
            <div className="auth-field">
              <label className="auth-label" htmlFor="reset-email">Email</label>
              <input
                id="reset-email"
                className="auth-input"
                type="email"
                name="email"
                autoComplete="email"
                placeholder="Enter your email"
                value={email}
                onChange={(e: ChangeEvent<HTMLInputElement>) => {
                  setEmail(e.target.value);
                  setFieldError("");
                }}
                onBlur={handleEmailBlur}
                autoFocus
                required
              />
              {fieldError && <div className="auth-field-error">{fieldError}</div>}
            </div>

            <button type="submit" className="auth-submit-btn" disabled={loading}>
              {loading ? "Sending..." : "Send code"}
            </button>
          </form>
        )}

        {step === "code" && (
          <form onSubmit={handleCodeSubmit}>
            <div className="auth-field">
              <label className="auth-label" htmlFor="reset-code">Reset code</label>
              <input
                id="reset-code"
                className="auth-input auth-code-input"
                // type="text", not "number": number inputs drop leading zeros
                // ("012345" -> 12345) and accept "e", "+", "-".
                type="text"
                inputMode="numeric"            // numeric keypad on phones
                autoComplete="one-time-code"   // lets iOS/Android suggest the code from the email/SMS
                name="code"
                placeholder={CODE_PLACEHOLDER}
                value={formatCode(code)}
                onChange={handleCodeChange}
                autoFocus
              />
              {fieldError && <div className="auth-field-error">{fieldError}</div>}
            </div>

            <div className="auth-row">
              <button type="button" className="auth-forgot-link" onClick={() => goTo("email")}>
                Use a different email
              </button>
              <button
                type="button"
                className="auth-forgot-link"
                onClick={handleResend}
                disabled={loading || cooldown > 0}
              >
                {cooldown > 0 ? `Resend in ${cooldown}s` : "Resend code"}
              </button>
            </div>

            <button type="submit" className="auth-submit-btn" disabled={code.length !== CODE_LENGTH}>
              Continue
            </button>
          </form>
        )}

        {step === "password" && (
          <form onSubmit={handlePasswordSubmit}>
            {/* Hidden username field: password managers use it to attach the
                new password to the right account when they offer to save it. */}
            <input type="email" name="username" autoComplete="username" value={trimmedEmail} readOnly hidden />

            <PasswordField
              label="New password"
              name="new-password"
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                setFieldError("");
              }}
              autoFocus
            />
            <PasswordField
              label="Confirm new password"
              name="confirm-password"
              value={confirm}
              onChange={(e) => {
                setConfirm(e.target.value);
                setFieldError("");
              }}
              error={fieldError}
            />

            <button type="submit" className="auth-submit-btn" disabled={loading}>
              {loading ? "Resetting..." : "Reset password"}
            </button>
          </form>
        )}

        {step === "done" && (
          <button type="button" className="auth-submit-btn" onClick={handleBackToLogin}>
            Back to log in
          </button>
        )}

        {step !== "done" && (
          <p className="auth-bottom-text">
            Remembered it? <Link to="/login">Log in</Link>
          </p>
        )}
      </div>
    </div>
  );
}