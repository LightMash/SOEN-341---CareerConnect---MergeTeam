import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { GoogleLogin, type CredentialResponse } from "@react-oauth/google";
import { googleSignIn, type Role, type User } from "../api";

// Set in frontend/.env.local (never committed). Without it the button is
// replaced by a disabled placeholder, so the app still runs.
export function googleClientId(): string {
  return import.meta.env.VITE_GOOGLE_CLIENT_ID ?? "";
}

interface GoogleSignInProps {
  onSuccess?: (user: User) => void;
  // Register already asks for a role, so it passes the selected one and new
  // users skip the role question. Login doesn't, so the question is shown.
  role?: Role;
  // Same meaning as Login's "Remember for 24 hours" checkbox.
  remember?: boolean;
}

export default function GoogleSignIn({ onSuccess, role, remember = true }: GoogleSignInProps) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // Google's ID token, kept while a first-time user picks a role.
  const [pendingCredential, setPendingCredential] = useState<string | null>(null);
  const navigate = useNavigate();

  const finish = async (credential: string, chosenRole?: Role) => {
    setError("");
    setBusy(true);
    try {
      const data = await googleSignIn(credential, chosenRole);
      if (data.needs_role || !data.token || !data.user) {
        setPendingCredential(credential);
        return;
      }
      setPendingCredential(null);
      (remember ? localStorage : sessionStorage).setItem("token", data.token);
      onSuccess?.(data.user);
      navigate("/dashboard");
    } catch (err) {
      setPendingCredential(null);
      setError(err instanceof Error ? err.message : "Google sign-in failed");
    } finally {
      setBusy(false);
    }
  };

  const handleGoogle = (response: CredentialResponse) => {
    if (!response.credential) {
      setError("Google sign-in failed. Please try again.");
      return;
    }
    void finish(response.credential, role);
  };

  if (!googleClientId()) {
    return (
      <button type="button" className="auth-google-btn" disabled title="Set VITE_GOOGLE_CLIENT_ID to enable">
        Google sign-in unavailable
      </button>
    );
  }

  const dark = document.documentElement.dataset.theme === "dark";

  return (
    <div className="auth-google">
      {error && <div className="auth-error">{error}</div>}

      {pendingCredential ? (
        <div className="auth-google-role" role="group" aria-label="Choose an account type">
          <p className="auth-label">Finish creating your account. I am a:</p>
          <div className="auth-google-role-buttons">
            <button type="button" className="auth-submit-btn" disabled={busy}
              onClick={() => void finish(pendingCredential, "job_seeker")}>
              Job seeker
            </button>
            <button type="button" className="auth-submit-btn" disabled={busy}
              onClick={() => void finish(pendingCredential, "recruiter")}>
              Recruiter
            </button>
          </div>
          <button type="button" className="auth-forgot-link" onClick={() => setPendingCredential(null)}>
            Cancel
          </button>
        </div>
      ) : (
        <div className="auth-google-btn-wrap" aria-busy={busy}>
          <GoogleLogin
            onSuccess={handleGoogle}
            onError={() => setError("Google sign-in was cancelled or failed.")}
            text={role ? "signup_with" : "signin_with"}
            theme={dark ? "filled_black" : "outline"}
            shape="rectangular"
            width={296}
          />
        </div>
      )}
    </div>
  );
}
