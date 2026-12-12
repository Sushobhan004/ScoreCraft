import React, { useState } from "react";
import { CheckCircle2, Eye, EyeOff, FileSpreadsheet, KeyRound, Lock, ScanLine, ShieldAlert, ShieldCheck, User, UserCheck } from "lucide-react";
import { apiRequest, performWebAuthnAuthentication, performWebAuthnRegistration } from "../api/client";
import type { UserInfo } from "../types/api";

interface LoginPageProps {
  onAuthenticated: (user: UserInfo) => void;
  onGoActivate: () => void;
}

const AuthBrandShowcase: React.FC = () => (
  <section className="auth-showcase" aria-label="Platform Overview">
    <div>
      <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 24 }}>
        <div className="brand-emblem" style={{ width: 42, height: 42 }}>
          <ShieldCheck size={22} aria-hidden="true" />
        </div>
        <div>
          <div style={{ fontSize: "1.1rem", fontWeight: 700 }}>MCQ Evaluation</div>
          <div style={{ fontSize: "0.78rem", color: "#94a3b8" }}>Enterprise Assessment &amp; Audit Platform</div>
        </div>
      </div>

      <h2 style={{ fontSize: "clamp(1.45rem, 2.5vw, 2rem)", lineHeight: 1.2, color: "#ffffff", marginBottom: 12 }}>
        Precision OMR checking with human-verified transparency.
      </h2>
      <p style={{ color: "#cbd5e1", fontSize: "0.94rem", margin: 0, maxWidth: 460 }}>
        Process scanned or digital answer sheets, review low-confidence bubbles side by side with original page crops, and export immutable result registers.
      </p>

      <div className="auth-feature-list">
        <div className="auth-feature-item">
          <ScanLine size={18} color="#a5b4fc" style={{ marginTop: 2, flexShrink: 0 }} aria-hidden="true" />
          <div>
            <div style={{ fontWeight: 600, fontSize: "0.9rem" }}>Calibrated OMR &amp; Multi-Mark Detection</div>
            <div style={{ fontSize: "0.8rem", color: "#cbd5e1" }}>Distinguishes filled marks, faint fills, blanks, and double marks cleanly.</div>
          </div>
        </div>
        <div className="auth-feature-item">
          <CheckCircle2 size={18} color="#5eead4" style={{ marginTop: 2, flexShrink: 0 }} aria-hidden="true" />
          <div>
            <div style={{ fontWeight: 600, fontSize: "0.9rem" }}>Deterministic Key &amp; Audit Trail</div>
            <div style={{ fontSize: "0.8rem", color: "#cbd5e1" }}>Every manual review and revision is logged separately from official keys.</div>
          </div>
        </div>
        <div className="auth-feature-item">
          <FileSpreadsheet size={18} color="#67e8f9" style={{ marginTop: 2, flexShrink: 0 }} aria-hidden="true" />
          <div>
            <div style={{ fontWeight: 600, fontSize: "0.9rem" }}>Batch Splitting &amp; Instant Excel Exports</div>
            <div style={{ fontSize: "0.8rem", color: "#cbd5e1" }}>Handle multi-page student PDFs with zero manual row typing.</div>
          </div>
        </div>
      </div>
    </div>

    <div style={{ fontSize: "0.78rem", color: "#94a3b8", borderTop: "1px solid rgba(148, 163, 184, 0.2)", paddingTop: 14 }}>
      Protected by Argon2id credential hashing, WebAuthn FIDO2 passkeys, and HttpOnly sessions.
    </div>
  </section>
);

export const LoginPage: React.FC<LoginPageProps> = ({ onAuthenticated, onGoActivate }) => {
  const [step, setStep] = useState<"PASSWORD" | "WEBAUTHN" | "STEP_UP" | "TOTP_FALLBACK">("PASSWORD");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [preauthToken, setPreauthToken] = useState("");
  const [webauthnOptions, setWebauthnOptions] = useState<Record<string, unknown> | null>(null);
  const [stepUpToken, setStepUpToken] = useState("");
  const [totpRequired, setTotpRequired] = useState(false);
  const [totpCode, setTotpCode] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const handlePasswordSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const res = await apiRequest<{
        preauth_token: string;
        username: string;
        webauthn_options: Record<string, unknown>;
        totp_available: boolean;
      }>("/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      setPreauthToken(res.preauth_token);
      setWebauthnOptions(res.webauthn_options);
      setStep("WEBAUTHN");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setLoading(false);
    }
  };

  const handleWebAuthnVerify = async () => {
    if (!webauthnOptions) return;
    setError("");
    setLoading(true);
    try {
      const assertion = await performWebAuthnAuthentication(webauthnOptions);
      const res = await apiRequest<{
        status: string;
        user?: UserInfo;
        step_up_token?: string;
        totp_required?: boolean;
      }>("/auth/webauthn/login/verify", {
        method: "POST",
        body: JSON.stringify({ preauth_token: preauthToken, credential: assertion }),
      });

      if (res.status === "STEP_UP_REQUIRED" && res.step_up_token) {
        setStepUpToken(res.step_up_token);
        setTotpRequired(Boolean(res.totp_required));
        setStep("STEP_UP");
      } else if (res.user) {
        onAuthenticated(res.user);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "WebAuthn verification failed");
    } finally {
      setLoading(false);
    }
  };

  const handleStepUpVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const res = await apiRequest<{ user: UserInfo }>("/auth/step-up/verify", {
        method: "POST",
        body: JSON.stringify({
          step_up_token: stepUpToken,
          totp_code: totpRequired ? totpCode : undefined,
          password: !totpRequired ? password : undefined,
        }),
      });
      onAuthenticated(res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Step-up verification failed");
    } finally {
      setLoading(false);
    }
  };

  const handleTotpFallback = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const res = await apiRequest<{ user: UserInfo }>("/auth/totp/login", {
        method: "POST",
        body: JSON.stringify({ username, password, totp_code: totpCode }),
      });
      onAuthenticated(res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "TOTP recovery login failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="auth-split">
      <AuthBrandShowcase />

      <div className="auth-form-pane">
        <div className="auth-card">
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8 }}>
            <div className="kpi-icon-pill kpi-indigo" aria-hidden="true">
              <Lock size={18} />
            </div>
            <div>
              <h1 style={{ margin: 0, fontSize: "clamp(1.08rem, 2.5vw, 1.25rem)" }}>Private MCQ Evaluation Platform</h1>
            </div>
          </div>
          <p style={{ margin: "0 0 18px", color: "var(--text-secondary)", fontSize: "0.86rem" }}>
            Administrator-provisioned access only. No public signup.
          </p>

          {error && <div className="alert alert-error">{error}</div>}

          {step === "PASSWORD" && (
            <form onSubmit={handlePasswordSubmit}>
              <div className="field">
                <label htmlFor="login-username">Username</label>
                <div className="input-icon-wrap">
                  <User size={15} className="input-icon-left" aria-hidden="true" />
                  <input
                    id="login-username"
                    className="input input-with-icon"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    required
                    autoComplete="username"
                    placeholder="Enter your username"
                  />
                </div>
              </div>
              <div className="field">
                <label htmlFor="login-password">Password</label>
                <div className="input-icon-wrap">
                  <Lock size={15} className="input-icon-left" aria-hidden="true" />
                  <input
                    id="login-password"
                    className="input input-with-icon input-with-toggle"
                    type={showPassword ? "text" : "password"}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                    autoComplete="current-password"
                    placeholder="Enter your password"
                  />
                  <button
                    type="button"
                    className="input-eye-btn"
                    onClick={() => setShowPassword((v) => !v)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                  >
                    {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                  </button>
                </div>
              </div>
              <button type="submit" className="btn btn-primary" style={{ width: "100%" }} disabled={loading}>
                {loading ? "Checking credentials..." : "Continue to Passkey Verification"}
              </button>
              <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8, marginTop: 14 }}>
                <button type="button" className="btn btn-sm btn-info" onClick={onGoActivate}>
                  Activate Invitation
                </button>
                <button type="button" className="btn btn-sm btn-warning" onClick={() => setStep("TOTP_FALLBACK")}>
                  TOTP Recovery
                </button>
              </div>
            </form>
          )}

          {step === "WEBAUTHN" && (
            <div>
              <div className="alert alert-warning">
                <strong>Step 2: Approved Passkey Required</strong>
                <div>
                  Verify your hardware or platform WebAuthn authenticator for <span className="mono">{username}</span>.
                </div>
              </div>
              <button type="button" className="btn btn-primary" style={{ width: "100%" }} onClick={handleWebAuthnVerify} disabled={loading}>
                <KeyRound size={16} aria-hidden="true" /> {loading ? "Waiting for authenticator..." : "Authenticate with Passkey"}
              </button>
              <button type="button" className="btn btn-sm" style={{ marginTop: 10 }} onClick={() => setStep("PASSWORD")}>
                Back
              </button>
            </div>
          )}

          {step === "STEP_UP" && (
            <form onSubmit={handleStepUpVerify}>
              <div className="alert alert-warning" style={{ display: "flex", gap: 8 }}>
                <ShieldAlert size={18} aria-hidden="true" />
                <div>
                  <strong>Unrecognized IP Address Detected</strong>
                  <div>Complete additional risk verification to establish session.</div>
                </div>
              </div>
              {totpRequired ? (
                <div className="field">
                  <label htmlFor="step-totp">6-Digit TOTP Code</label>
                  <input id="step-totp" className="input mono" value={totpCode} onChange={(e) => setTotpCode(e.target.value)} required />
                </div>
              ) : (
                <div className="field">
                  <label htmlFor="step-pass">Confirm Account Password</label>
                  <input id="step-pass" className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
                </div>
              )}
              <button type="submit" className="btn btn-primary" style={{ width: "100%" }} disabled={loading}>
                Complete Risk Verification
              </button>
            </form>
          )}

          {step === "TOTP_FALLBACK" && (
            <form onSubmit={handleTotpFallback}>
              <div className="alert alert-warning">Controlled TOTP Recovery Login (requires admin-approved device on account).</div>
              <div className="field">
                <label htmlFor="totp-user">Username</label>
                <div className="input-icon-wrap">
                  <User size={15} className="input-icon-left" aria-hidden="true" />
                  <input id="totp-user" className="input input-with-icon" value={username} onChange={(e) => setUsername(e.target.value)} required />
                </div>
              </div>
              <div className="field">
                <label htmlFor="totp-pass">Password</label>
                <div className="input-icon-wrap">
                  <Lock size={15} className="input-icon-left" aria-hidden="true" />
                  <input
                    id="totp-pass"
                    className="input input-with-icon input-with-toggle"
                    type={showPassword ? "text" : "password"}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                  />
                  <button
                    type="button"
                    className="input-eye-btn"
                    onClick={() => setShowPassword((v) => !v)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                  >
                    {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                  </button>
                </div>
              </div>
              <div className="field">
                <label htmlFor="totp-code">TOTP Code</label>
                <input id="totp-code" className="input mono" value={totpCode} onChange={(e) => setTotpCode(e.target.value)} required />
              </div>
              <button type="submit" className="btn btn-primary" style={{ width: "100%" }} disabled={loading}>
                Sign In with TOTP Recovery
              </button>
              <button type="button" className="btn btn-sm" style={{ marginTop: 10 }} onClick={() => setStep("PASSWORD")}>
                Back to Passkey Login
              </button>
            </form>
          )}
        </div>
      </div>
    </main>
  );
};

export const ActivateAccountPage: React.FC<{ onBackLogin: () => void }> = ({ onBackLogin }) => {
  const params = new URLSearchParams(typeof window !== "undefined" ? window.location.search : "");
  const [token, setToken] = useState(params.get("token") || "");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [deviceLabel, setDeviceLabel] = useState("Laptop Security Key");
  const [stage, setStage] = useState<"FORM" | "PASSKEY" | "PENDING_ADMIN">("FORM");
  const [regToken, setRegToken] = useState("");
  const [regOptions, setRegOptions] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const handleStartActivation = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const res = await apiRequest<{
        registration_challenge_token: string;
        webauthn_options: Record<string, unknown>;
      }>("/auth/activate", {
        method: "POST",
        body: JSON.stringify({ activation_token: token, password, device_label: deviceLabel }),
      });
      setRegToken(res.registration_challenge_token);
      setRegOptions(res.webauthn_options);
      setStage("PASSKEY");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Activation failed");
    } finally {
      setLoading(false);
    }
  };

  const handleEnrollPasskey = async () => {
    if (!regOptions) return;
    setError("");
    setLoading(true);
    try {
      const credential = await performWebAuthnRegistration(regOptions);
      await apiRequest("/auth/activate/webauthn", {
        method: "POST",
        body: JSON.stringify({ registration_challenge_token: regToken, device_label: deviceLabel, credential }),
      });
      setStage("PENDING_ADMIN");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Passkey registration failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="auth-split">
      <AuthBrandShowcase />

      <div className="auth-form-pane">
        <div className="auth-card">
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
            <div className="kpi-icon-pill kpi-violet" aria-hidden="true">
              <UserCheck size={18} />
            </div>
            <h1 style={{ margin: 0, fontSize: "clamp(1.06rem, 2.5vw, 1.22rem)" }}>Account Activation &amp; Passkey Enrollment</h1>
          </div>
          {error && <div className="alert alert-error">{error}</div>}

          {stage === "FORM" && (
            <form onSubmit={handleStartActivation}>
              <div className="field">
                <label htmlFor="act-token">Invitation Activation Token</label>
                <div className="input-icon-wrap">
                  <KeyRound size={15} className="input-icon-left" aria-hidden="true" />
                  <input id="act-token" className="input input-with-icon mono" value={token} onChange={(e) => setToken(e.target.value)} required />
                </div>
              </div>
              <div className="field">
                <label htmlFor="act-pass">Create Password (min 12 chars)</label>
                <div className="input-icon-wrap">
                  <Lock size={15} className="input-icon-left" aria-hidden="true" />
                  <input
                    id="act-pass"
                    className="input input-with-icon input-with-toggle"
                    type={showPassword ? "text" : "password"}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                  />
                  <button
                    type="button"
                    className="input-eye-btn"
                    onClick={() => setShowPassword((v) => !v)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                  >
                    {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                  </button>
                </div>
              </div>
              <div className="field">
                <label htmlFor="act-dev">Device Label</label>
                <input id="act-dev" className="input" value={deviceLabel} onChange={(e) => setDeviceLabel(e.target.value)} required />
              </div>
              <button type="submit" className="btn btn-primary" style={{ width: "100%" }} disabled={loading}>
                Set Password &amp; Continue
              </button>
              <button type="button" className="btn btn-sm" style={{ marginTop: 10 }} onClick={onBackLogin}>
                Back to Login
              </button>
            </form>
          )}

          {stage === "PASSKEY" && (
            <div>
              <div className="alert alert-warning">
                Register your WebAuthn passkey for <strong>{deviceLabel}</strong>.
              </div>
              <button type="button" className="btn btn-primary" style={{ width: "100%" }} onClick={handleEnrollPasskey} disabled={loading}>
                <KeyRound size={16} aria-hidden="true" /> {loading ? "Creating passkey..." : "Register WebAuthn Passkey"}
              </button>
            </div>
          )}

          {stage === "PENDING_ADMIN" && (
            <div>
              <div className="alert alert-success">
                <strong>Passkey Enrolled Successfully</strong>
                <div>Your initial device is awaiting administrator approval. You may sign in once approved.</div>
              </div>
              <button type="button" className="btn btn-primary" onClick={onBackLogin}>
                Return to Login
              </button>
            </div>
          )}
        </div>
      </div>
    </main>
  );
};
