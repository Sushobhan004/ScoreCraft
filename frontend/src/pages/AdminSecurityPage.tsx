import React, { useEffect, useState } from "react";
import { Ban, Check, ShieldAlert, UserPlus } from "lucide-react";
import { ApiRequestError, apiRequest } from "../api/client";
import { ReauthModal } from "../components/ReauthModal";
import { StatusBadge } from "../components/StatusBadge";
import type { RoleName, TrustedDevice, UserInfo } from "../types/api";

interface SecurityAlert {
  id: string;
  event_type: string;
  severity: string;
  affected_username: string | null;
  source_ip: string | null;
  description: string;
  status: string;
  created_at: string;
}

interface LoginEventRow {
  id: string;
  username: string | null;
  username_attempted: string;
  source_ip: string | null;
  risk_level: string;
  decision: string;
  failure_reason: string;
  created_at: string;
}

export const AdminSecurityPage: React.FC = () => {
  const [users, setUsers] = useState<UserInfo[]>([]);
  const [devices, setDevices] = useState<TrustedDevice[]>([]);
  const [alerts, setAlerts] = useState<SecurityAlert[]>([]);
  const [events, setEvents] = useState<LoginEventRow[]>([]);

  const [newUsername, setNewUsername] = useState("");
  const [newEmail, setNewEmail] = useState("");
  const [newRole, setNewRole] = useState<RoleName>("USER");
  const [activationResult, setActivationResult] = useState("");
  const [error, setError] = useState("");
  const [reauthOpen, setReauthOpen] = useState(false);
  const [pendingAction, setPendingAction] = useState<(() => Promise<void>) | null>(null);

  const loadAll = async () => {
    const [u, d, a, ev] = await Promise.all([
      apiRequest<UserInfo[]>("/admin/users"),
      apiRequest<TrustedDevice[]>("/admin/devices"),
      apiRequest<SecurityAlert[]>("/admin/security/alerts?status=ALL"),
      apiRequest<LoginEventRow[]>("/admin/security/events"),
    ]);
    setUsers(u);
    setDevices(d);
    setAlerts(a);
    setEvents(ev);
  };

  useEffect(() => {
    loadAll().catch((err) => setError(err instanceof Error ? err.message : "Failed to load admin console"));
  }, []);

  const withReauth = async (fn: () => Promise<void>) => {
    setError("");
    try {
      await fn();
      await loadAll();
    } catch (err) {
      if (err instanceof ApiRequestError && err.code === "REAUTHENTICATION_REQUIRED") {
        setPendingAction(() => fn);
        setReauthOpen(true);
      } else {
        setError(err instanceof Error ? err.message : "Operation failed");
      }
    }
  };

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    await withReauth(async () => {
      const res = await apiRequest<{ user: UserInfo; activation_token: string }>("/admin/users", {
        method: "POST",
        body: JSON.stringify({ username: newUsername, email: newEmail, roles: [newRole] }),
      });
      setActivationResult(`User "${res.user.username}" created. Single-use activation token: ${res.activation_token}`);
      setNewUsername("");
      setNewEmail("");
    });
  };

  return (
    <div>
      <ReauthModal
        open={reauthOpen}
        onClose={() => setReauthOpen(false)}
        onConfirmed={async () => {
          setReauthOpen(false);
          if (pendingAction) {
            await pendingAction();
            await loadAll();
          }
        }}
      />
      <div className="page-header">
        <div>
          <h2>Security &amp; User Administration</h2>
          <span className="page-subtitle">Provision operator accounts, approve passkey devices, and audit security alerts.</span>
        </div>
      </div>
      {error && <div className="alert alert-error">{error}</div>}
      {activationResult && <div className="alert alert-success mono">{activationResult}</div>}

      <div className="grid-2">
        <div className="card">
          <h3 className="card-title" style={{ marginBottom: 12 }}>
            <UserPlus size={17} aria-hidden="true" /> Provision Account
          </h3>
          <form onSubmit={handleCreateUser}>
            <div className="grid-2">
              <div className="field">
                <label htmlFor="sec-user">Username</label>
                <input id="sec-user" className="input" value={newUsername} onChange={(e) => setNewUsername(e.target.value)} required />
              </div>
              <div className="field">
                <label htmlFor="sec-role">Role</label>
                <select id="sec-role" className="select" value={newRole} onChange={(e) => setNewRole(e.target.value as RoleName)}>
                  <option value="USER">USER</option>
                  <option value="REVIEWER">REVIEWER</option>
                  <option value="SUPER_ADMIN">SUPER_ADMIN</option>
                </select>
              </div>
            </div>
            <div className="field">
              <label htmlFor="sec-email">Email</label>
              <input id="sec-email" className="input" type="email" value={newEmail} onChange={(e) => setNewEmail(e.target.value)} />
            </div>
            <button type="submit" className="btn btn-primary btn-full-sm">
              Create User &amp; Issue Activation Token
            </button>
          </form>
        </div>

        <div className="card">
          <h3 className="card-title" style={{ marginBottom: 12 }}>
            <ShieldAlert size={17} aria-hidden="true" /> Security Alerts ({alerts.length})
          </h3>
          <div className="table-wrap desktop-table-only" style={{ maxHeight: 260, overflowY: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th>Severity</th>
                  <th>Event</th>
                  <th>User / IP</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {alerts.map((al) => (
                  <tr key={al.id}>
                    <td>
                      <StatusBadge status={al.severity} />
                    </td>
                    <td>
                      <div>
                        <strong>{al.event_type}</strong>
                      </div>
                      <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>{al.description}</div>
                    </td>
                    <td className="mono">
                      {al.affected_username || "—"} / {al.source_ip || "—"}
                    </td>
                    <td>
                      {al.status === "OPEN" ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-verify"
                          onClick={() => withReauth(() => apiRequest(`/admin/security/alerts/${al.id}/resolve`, { method: "POST", body: "{}" }))}
                        >
                          Resolve
                        </button>
                      ) : (
                        <StatusBadge status="RESOLVED" />
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="mobile-cards-only">
            {alerts.map((al) => (
              <div key={al.id} className="mobile-data-card">
                <div className="mobile-card-top">
                  <strong>{al.event_type}</strong>
                  <StatusBadge status={al.severity} />
                </div>
                <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>{al.description}</div>
                <div className="mono" style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                  {al.affected_username || "—"} / {al.source_ip || "—"}
                </div>
                <div className="mobile-card-actions">
                  {al.status === "OPEN" ? (
                    <button
                      type="button"
                      className="btn btn-sm btn-verify btn-full-sm"
                      onClick={() => withReauth(() => apiRequest(`/admin/security/alerts/${al.id}/resolve`, { method: "POST", body: "{}" }))}
                    >
                      Resolve Alert
                    </button>
                  ) : (
                    <StatusBadge status="RESOLVED" />
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="card">
        <h3 className="card-title" style={{ marginBottom: 12 }}>
          Device Approvals &amp; Revocations
        </h3>
        <div className="table-wrap desktop-table-only">
          <table>
            <thead>
              <tr>
                <th>User</th>
                <th>Device Label</th>
                <th>Status</th>
                <th>Created</th>
                <th>Controls</th>
              </tr>
            </thead>
            <tbody>
              {devices.map((dev) => (
                <tr key={dev.id}>
                  <td>
                    <strong>{dev.username}</strong>
                  </td>
                  <td>{dev.device_label}</td>
                  <td>
                    <StatusBadge status={dev.device_status} />
                  </td>
                  <td className="mono">{new Date(dev.created_at).toLocaleString()}</td>
                  <td style={{ display: "flex", gap: 6 }}>
                    {dev.device_status !== "APPROVED" && (
                      <button
                        type="button"
                        className="btn btn-sm btn-success"
                        onClick={() => withReauth(() => apiRequest(`/admin/devices/${dev.id}/approve`, { method: "POST", body: "{}" }))}
                      >
                        <Check size={13} aria-hidden="true" /> Approve
                      </button>
                    )}
                    {dev.device_status !== "BLOCKED" && (
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        onClick={() => withReauth(() => apiRequest(`/admin/devices/${dev.id}/block`, { method: "POST", body: "{}" }))}
                      >
                        <Ban size={13} aria-hidden="true" /> Block
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="mobile-cards-only">
          {devices.map((dev) => (
            <div key={dev.id} className="mobile-data-card">
              <div className="mobile-card-top">
                <div>
                  <strong>{dev.username}</strong>
                  <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>{dev.device_label}</div>
                </div>
                <StatusBadge status={dev.device_status} />
              </div>
              <div className="mobile-card-actions">
                {dev.device_status !== "APPROVED" && (
                  <button
                    type="button"
                    className="btn btn-sm btn-success"
                    onClick={() => withReauth(() => apiRequest(`/admin/devices/${dev.id}/approve`, { method: "POST", body: "{}" }))}
                  >
                    <Check size={13} aria-hidden="true" /> Approve
                  </button>
                )}
                {dev.device_status !== "BLOCKED" && (
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    onClick={() => withReauth(() => apiRequest(`/admin/devices/${dev.id}/block`, { method: "POST", body: "{}" }))}
                  >
                    <Ban size={13} aria-hidden="true" /> Block
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <h3 className="card-title" style={{ marginBottom: 12 }}>
          User Accounts &amp; Session Control
        </h3>
        <div className="table-wrap desktop-table-only">
          <table>
            <thead>
              <tr>
                <th>Username</th>
                <th>Roles</th>
                <th>Status</th>
                <th>Last Login</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.id}>
                  <td>
                    <strong>{u.username}</strong>
                  </td>
                  <td>{u.roles.join(", ")}</td>
                  <td>
                    <StatusBadge status={u.account_status} />
                  </td>
                  <td className="mono">{u.last_login_at ? new Date(u.last_login_at).toLocaleString() : "Never"}</td>
                  <td style={{ display: "flex", gap: 6 }}>
                    <button
                      type="button"
                      className="btn btn-sm btn-warning"
                      onClick={() => withReauth(() => apiRequest(`/admin/users/${u.id}/revoke-sessions`, { method: "POST", body: "{}" }))}
                    >
                      Revoke Sessions
                    </button>
                    {u.account_status === "ACTIVE" ? (
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        onClick={() => withReauth(() => apiRequest(`/admin/users/${u.id}/disable`, { method: "POST", body: "{}" }))}
                      >
                        Disable
                      </button>
                    ) : u.account_status === "DISABLED" ? (
                      <button
                        type="button"
                        className="btn btn-sm btn-success"
                        onClick={() => withReauth(() => apiRequest(`/admin/users/${u.id}/enable`, { method: "POST", body: "{}" }))}
                      >
                        Enable
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="mobile-cards-only">
          {users.map((u) => (
            <div key={u.id} className="mobile-data-card">
              <div className="mobile-card-top">
                <div>
                  <strong>{u.username}</strong>
                  <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>{u.roles.join(", ")}</div>
                </div>
                <StatusBadge status={u.account_status} />
              </div>
              <div className="mobile-card-actions">
                <button
                  type="button"
                  className="btn btn-sm btn-warning"
                  onClick={() => withReauth(() => apiRequest(`/admin/users/${u.id}/revoke-sessions`, { method: "POST", body: "{}" }))}
                >
                  Revoke Sessions
                </button>
                {u.account_status === "ACTIVE" ? (
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    onClick={() => withReauth(() => apiRequest(`/admin/users/${u.id}/disable`, { method: "POST", body: "{}" }))}
                  >
                    Disable
                  </button>
                ) : u.account_status === "DISABLED" ? (
                  <button
                    type="button"
                    className="btn btn-sm btn-success"
                    onClick={() => withReauth(() => apiRequest(`/admin/users/${u.id}/enable`, { method: "POST", body: "{}" }))}
                  >
                    Enable
                  </button>
                ) : null}
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <h3 className="card-title" style={{ marginBottom: 12 }}>
          Recent Login &amp; IP Risk Events
        </h3>
        <div className="table-wrap desktop-table-only">
          <table>
            <thead>
              <tr>
                <th>Time</th>
                <th>Username Attempt</th>
                <th>Source IP</th>
                <th>Risk</th>
                <th>Decision</th>
                <th>Reason</th>
              </tr>
            </thead>
            <tbody>
              {events.map((ev) => (
                <tr key={ev.id}>
                  <td className="mono">{new Date(ev.created_at).toLocaleString()}</td>
                  <td>{ev.username || ev.username_attempted || "—"}</td>
                  <td className="mono">{ev.source_ip || "—"}</td>
                  <td>
                    <StatusBadge status={ev.risk_level} />
                  </td>
                  <td>
                    <StatusBadge status={ev.decision} />
                  </td>
                  <td style={{ color: "var(--text-muted)" }}>{ev.failure_reason || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="mobile-cards-only">
          {events.map((ev) => (
            <div key={ev.id} className="mobile-data-card">
              <div className="mobile-card-top">
                <div>
                  <strong>{ev.username || ev.username_attempted || "—"}</strong>
                  <div className="mono" style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                    {ev.source_ip || "—"}
                  </div>
                </div>
                <StatusBadge status={ev.decision} />
              </div>
              <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                {ev.failure_reason || "Normal authentication"} • {new Date(ev.created_at).toLocaleString()}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
