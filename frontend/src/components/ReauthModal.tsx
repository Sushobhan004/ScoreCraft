import React, { useEffect, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { apiRequest } from "../api/client";

interface Props {
  open: boolean;
  onClose: () => void;
  onConfirmed: () => void;
}

export const ReauthModal: React.FC<Props> = ({ open, onClose, onConfirmed }) => {
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError("");
    try {
      await apiRequest("/auth/reauthenticate", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      setPassword("");
      onConfirmed();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Reauthentication failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      className="modal-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="modal-box" role="dialog" aria-modal="true" aria-labelledby="reauth-modal-title">
        <div className="card-header">
          <h3 id="reauth-modal-title" className="card-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <ShieldCheck size={18} aria-hidden="true" /> Security Reauthentication Required
          </h3>
        </div>
        <p style={{ fontSize: "0.86rem", color: "var(--text-muted)", marginTop: 0 }}>
          Confirm your password to perform this privileged administrative action.
        </p>
        {error && <div className="alert alert-error">{error}</div>}
        <form onSubmit={submit}>
          <div className="field">
            <label htmlFor="reauth-password">Current Password</label>
            <input
              id="reauth-password"
              className="input"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              autoFocus
            />
          </div>
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, flexWrap: "wrap" }}>
            <button type="button" className="btn" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={loading}>
              {loading ? "Verifying..." : "Verify & Continue"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
