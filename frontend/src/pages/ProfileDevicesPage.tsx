import React, { useEffect, useState } from "react";
import { KeyRound, Shield, Trash2 } from "lucide-react";
import { ApiRequestError, apiRequest, performWebAuthnRegistration } from "../api/client";
import { ReauthModal } from "../components/ReauthModal";
import { StatusBadge } from "../components/StatusBadge";
import type { TrustedDevice, UserInfo } from "../types/api";

export const ProfileDevicesPage: React.FC<{ user: UserInfo; onRefreshUser: () => void }> = ({
  user,
  onRefreshUser,
}) => {
  const [devices, setDevices] = useState<TrustedDevice[]>([]);
  const [deviceLabel, setDeviceLabel] = useState("Backup Security Key");
  const [totpSecret, setTotpSecret] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [reauthOpen, setReauthOpen] = useState(false);

  const loadDevices = async () => {
    const list = await apiRequest<TrustedDevice[]>("/auth/devices");
    setDevices(list);
  };

  useEffect(() => {
    loadDevices().catch(() => {});
  }, []);

  const handleEnrollDevice = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setNotice("");
    try {
      const opts = await apiRequest<{
        registration_challenge_token: string;
        webauthn_options: Record<string, unknown>;
      }>("/auth/devices/register/options", {
        method: "POST",
        body: JSON.stringify({ device_label: deviceLabel }),
      });
      const cred = await performWebAuthnRegistration(opts.webauthn_options);
      await apiRequest("/auth/devices/register/verify", {
        method: "POST",
        body: JSON.stringify({
          registration_challenge_token: opts.registration_challenge_token,
          device_label: deviceLabel,
          credential: cred,
        }),
      });
      setNotice("New passkey device enrolled. Administrator approval is required before use.");
      await loadDevices();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Device enrollment failed");
    }
  };

  const handleSetupTotp = async () => {
    setError("");
    try {
      const res = await apiRequest<{ totp_secret: string; provisioning_uri: string }>("/auth/totp/setup", {
        method: "POST",
        body: "{}",
      });
      setTotpSecret(res.totp_secret);
    } catch (err) {
      if (err instanceof ApiRequestError && err.code === "REAUTHENTICATION_REQUIRED") {
        setReauthOpen(true);
      } else {
        setError(err instanceof Error ? err.message : "TOTP setup failed");
      }
    }
  };

  const handleConfirmTotp = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest("/auth/totp/confirm", {
        method: "POST",
        body: JSON.stringify({ totp_code: totpCode }),
      });
      setTotpSecret("");
      setTotpCode("");
      setNotice("Controlled TOTP recovery method enabled.");
      onRefreshUser();
    } catch (err) {
      setError(err instanceof Error ? err.message : "TOTP confirmation failed");
    }
  };

  return (
    <div>
      <ReauthModal open={reauthOpen} onClose={() => setReauthOpen(false)} onConfirmed={() => setReauthOpen(false)} />
      <div className="page-header">
        <div>
          <h2>My Trusted Devices &amp; Recovery</h2>
          <span className="page-subtitle">Manage approved hardware/platform passkeys and TOTP fallback recovery.</span>
        </div>
      </div>
      {error && <div className="alert alert-error">{error}</div>}
      {notice && <div className="alert alert-success">{notice}</div>}

      <div className="grid-2">
        <div className="card">
          <h3 className="card-title" style={{ marginBottom: 12 }}>
            <KeyRound size={17} aria-hidden="true" /> Enroll New Passkey
          </h3>
          <form onSubmit={handleEnrollDevice}>
            <div className="field">
              <label htmlFor="dev-label">Device Label</label>
              <input id="dev-label" className="input" value={deviceLabel} onChange={(e) => setDeviceLabel(e.target.value)} required />
            </div>
            <button type="submit" className="btn btn-primary btn-full-sm">
              Register Passkey Device
            </button>
          </form>
        </div>

        <div className="card">
          <h3 className="card-title" style={{ marginBottom: 12 }}>
            <Shield size={17} aria-hidden="true" /> Controlled TOTP Recovery
          </h3>
          <p style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
            Status: <strong>{user.totp_enabled ? "Enabled" : "Not Configured"}</strong>
          </p>
          {!totpSecret ? (
            <button type="button" className="btn btn-warning btn-full-sm" onClick={handleSetupTotp}>
              {user.totp_enabled ? "Rotate TOTP Secret" : "Configure TOTP Fallback"}
            </button>
          ) : (
            <form onSubmit={handleConfirmTotp}>
              <div className="alert alert-warning mono">Secret: {totpSecret}</div>
              <div className="field">
                <label htmlFor="totp-verify">Verify 6-digit Code</label>
                <input id="totp-verify" className="input mono" value={totpCode} onChange={(e) => setTotpCode(e.target.value)} required />
              </div>
              <button type="submit" className="btn btn-primary btn-full-sm">
                Confirm TOTP
              </button>
            </form>
          )}
        </div>
      </div>

      <div className="card">
        <h3 className="card-title" style={{ marginBottom: 12 }}>
          Registered Authenticators
        </h3>
        <div className="table-wrap desktop-table-only">
          <table>
            <thead>
              <tr>
                <th>Device Label</th>
                <th>Status</th>
                <th>Last Used</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {devices.map((d) => (
                <tr key={d.id}>
                  <td>
                    <strong>{d.device_label}</strong>
                  </td>
                  <td>
                    <StatusBadge status={d.device_status} />
                  </td>
                  <td className="mono">{d.last_used_at ? new Date(d.last_used_at).toLocaleString() : "Never"}</td>
                  <td>
                    {d.device_status !== "REVOKED" && (
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        onClick={async () => {
                          await apiRequest(`/auth/devices/${d.id}`, { method: "DELETE" });
                          await loadDevices();
                        }}
                      >
                        <Trash2 size={13} aria-hidden="true" /> Revoke
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="mobile-cards-only">
          {devices.map((d) => (
            <div key={d.id} className="mobile-data-card">
              <div className="mobile-card-top">
                <div>
                  <strong>{d.device_label}</strong>
                  <div className="mono" style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                    {d.last_used_at ? new Date(d.last_used_at).toLocaleString() : "Never"}
                  </div>
                </div>
                <StatusBadge status={d.device_status} />
              </div>
              {d.device_status !== "REVOKED" && (
                <div className="mobile-card-actions">
                  <button
                    type="button"
                    className="btn btn-sm btn-danger btn-full-sm"
                    onClick={async () => {
                      await apiRequest(`/auth/devices/${d.id}`, { method: "DELETE" });
                      await loadDevices();
                    }}
                  >
                    <Trash2 size={13} aria-hidden="true" /> Revoke Device
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
