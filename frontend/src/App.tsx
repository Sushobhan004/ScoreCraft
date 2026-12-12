import React, { useEffect, useState } from "react";
import { BrowserRouter, NavLink, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import {
  Bell,
  BookOpen,
  FileSpreadsheet,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Settings,
  Shield,
  ShieldCheck,
  Sun,
  Upload,
  X,
} from "lucide-react";
import { apiRequest } from "./api/client";
import { ActivateAccountPage, LoginPage } from "./pages/AuthPages";
import { AdminSecurityPage } from "./pages/AdminSecurityPage";
import { DashboardPage } from "./pages/DashboardPage";
import { EvaluationWorkspacePage } from "./pages/EvaluationWorkspacePage";
import { ExamsPage } from "./pages/ExamsPage";
import { ProfileDevicesPage } from "./pages/ProfileDevicesPage";
import { ResultRegisterPage } from "./pages/ResultRegisterPage";
import { SubmissionsPage } from "./pages/SubmissionsPage";
import type { StudentSubmission, UserInfo } from "./types/api";

function useTheme(): ["light" | "dark", () => void] {
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = typeof window !== "undefined" ? window.localStorage.getItem("mcq_theme") : null;
    if (saved === "dark" || saved === "light") return saved;
    if (typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches) {
      return "dark";
    }
    return "light";
  });

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    window.localStorage.setItem("mcq_theme", theme);
  }, [theme]);

  return [theme, () => setTheme((prev) => (prev === "light" ? "dark" : "light"))];
}

const ROUTE_TITLES: Array<{ prefix: string; title: string; section: string }> = [
  { prefix: "/exams", title: "Exams & Official Answer Keys", section: "Configuration" },
  { prefix: "/submissions", title: "Submissions & Batch Excel", section: "Operations" },
  { prefix: "/workspace", title: "OMR Evaluation Workspace", section: "Verification" },
  { prefix: "/register", title: "Centralized Result Register", section: "Reports" },
  { prefix: "/devices", title: "Trusted Devices & Recovery", section: "Settings" },
  { prefix: "/admin/security", title: "Security & User Administration", section: "Administration" },
  { prefix: "/", title: "Operational Dashboard", section: "Overview" },
];

export const ShellRoutes: React.FC<{
  user: UserInfo;
  onLogout: () => void;
  onRefreshUser: () => void;
  theme: "light" | "dark";
  onToggleTheme: () => void;
}> = ({ user, onLogout, onRefreshUser, theme, onToggleTheme }) => {
  const location = useLocation();
  const navigate = useNavigate();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [quickQuery, setQuickQuery] = useState("");
  const [pendingCount, setPendingCount] = useState(0);

  const isSuperAdmin = user.roles.includes("SUPER_ADMIN");
  const isPrivileged = user.roles.some((r) => r === "SUPER_ADMIN" || r === "REVIEWER");

  useEffect(() => {
    setDrawerOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    apiRequest<StudentSubmission[]>("/submissions")
      .then((list) => {
        const count = list.filter(
          (s) => s.submission_status === "MANUAL_REVIEW" || s.submission_status === "IDENTITY_CONFIRMATION_REQUIRED"
        ).length;
        setPendingCount(count);
      })
      .catch(() => {});
  }, [location.pathname]);

  useEffect(() => {
    if (!drawerOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDrawerOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawerOpen]);

  const routeMeta = ROUTE_TITLES.find((r) =>
    r.prefix === "/" ? location.pathname === "/" : location.pathname.startsWith(r.prefix)
  ) || { title: "MCQ Evaluation", section: "Platform" };

  const handleQuickSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const q = quickQuery.trim();
    navigate(q ? `/submissions?q=${encodeURIComponent(q)}` : "/submissions");
  };

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>

      {drawerOpen && <div className="sidebar-backdrop" onClick={() => setDrawerOpen(false)} aria-hidden="true" />}

      <aside
        id="app-sidebar"
        className={`sidebar ${sidebarCollapsed ? "collapsed" : ""} ${drawerOpen ? "drawer-open" : ""}`}
        aria-label="Primary navigation"
      >
        <div className="sidebar-brand">
          <div className="sidebar-brand-left">
            <div className="brand-emblem" aria-hidden="true">
              <ShieldCheck size={19} />
            </div>
            <div className="sidebar-brand-text">
              <h1>MCQ Evaluation</h1>
              <span>Private SaaS Platform</span>
            </div>
          </div>

          <button
            type="button"
            className="sidebar-toggle-btn desktop-only-btn"
            onClick={() => setSidebarCollapsed((c) => !c)}
            aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {sidebarCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
          </button>

          <button
            type="button"
            className="sidebar-toggle-btn mobile-only-btn"
            onClick={() => setDrawerOpen(false)}
            aria-label="Close navigation menu"
          >
            <X size={17} />
          </button>
        </div>

        <nav className="sidebar-nav">
          <NavLink to="/" end className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`} title="Dashboard">
            <LayoutDashboard size={18} aria-hidden="true" />
            <span className="nav-label">Dashboard</span>
          </NavLink>
          <NavLink to="/exams" className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`} title="Exams & Answer Keys">
            <BookOpen size={18} aria-hidden="true" />
            <span className="nav-label">Exams &amp; Answer Keys</span>
          </NavLink>
          <NavLink to="/submissions" className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`} title="Submissions & Batch">
            <Upload size={18} aria-hidden="true" />
            <span className="nav-label">Submissions &amp; Batch</span>
          </NavLink>
          {isPrivileged && (
            <NavLink to="/register" className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`} title="Result Register">
              <FileSpreadsheet size={18} aria-hidden="true" />
              <span className="nav-label">Result Register</span>
            </NavLink>
          )}
          <NavLink to="/devices" className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`} title="Trusted Devices">
            <KeyRound size={18} aria-hidden="true" />
            <span className="nav-label">Trusted Devices</span>
          </NavLink>
          {isSuperAdmin && (
            <NavLink to="/admin/security" className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`} title="Security & Users">
              <Shield size={18} aria-hidden="true" />
              <span className="nav-label">Security &amp; Users</span>
            </NavLink>
          )}
        </nav>

        <div className="sidebar-footer">
          <div className="sidebar-user-meta" style={{ marginBottom: 8 }}>
            <strong>{user.username}</strong>
            <div style={{ color: "#94a3b8", fontSize: "0.75rem" }}>{user.roles.join(" • ")}</div>
          </div>
          <button
            type="button"
            className="btn btn-sm btn-signout"
            style={{ width: "100%", justifyContent: "center" }}
            onClick={onLogout}
            title="Sign Out"
            aria-label="Sign Out"
          >
            <LogOut size={15} aria-hidden="true" />
            <span className="nav-label">Sign Out</span>
          </button>
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="btn btn-sm mobile-only-btn"
              onClick={() => setDrawerOpen((o) => !o)}
              aria-label="Open navigation menu"
              aria-expanded={drawerOpen}
              aria-controls="app-sidebar"
            >
              <Menu size={18} aria-hidden="true" />
              <span className="hide-xs">Menu</span>
            </button>
            <div style={{ minWidth: 0 }}>
              <div className="topbar-breadcrumb">
                <span>Platform</span>
                <span>/</span>
                <span>{routeMeta.section}</span>
              </div>
              <div className="topbar-title">{routeMeta.title}</div>
            </div>
          </div>

          <div className="topbar-right">
            <form onSubmit={handleQuickSearch} className="topbar-search" role="search">
              <Search size={14} className="input-icon-left" aria-hidden="true" />
              <input
                type="search"
                value={quickQuery}
                onChange={(e) => setQuickQuery(e.target.value)}
                placeholder="Search student / roll..."
                aria-label="Quick search student submissions"
              />
            </form>

            <button
              type="button"
              className="btn btn-sm notif-badge-dot"
              onClick={() => navigate("/submissions?status=MANUAL_REVIEW")}
              aria-label={`Pending review notifications (${pendingCount})`}
              title={`Pending review items (${pendingCount})`}
            >
              <Bell size={15} aria-hidden="true" />
              {pendingCount > 0 && <span className="notif-count">{pendingCount}</span>}
            </button>

            <button
              type="button"
              className="btn btn-sm"
              onClick={() => navigate("/devices")}
              aria-label="Account & device settings"
              title="Trusted Devices & Security Settings"
            >
              <Settings size={15} aria-hidden="true" />
            </button>

            <button
              type="button"
              className="btn btn-sm"
              onClick={onToggleTheme}
              aria-label={`Switch to ${theme === "light" ? "dark" : "light"} mode`}
              title={`Switch to ${theme === "light" ? "dark" : "light"} mode`}
            >
              {theme === "light" ? <Moon size={15} aria-hidden="true" /> : <Sun size={15} aria-hidden="true" />}
              <span className="hide-xs">{theme === "light" ? "Dark" : "Light"}</span>
            </button>

            <div className="topbar-user-chip" title={`${user.username} (${user.roles.join(", ")})`}>
              <span className="topbar-avatar" aria-hidden="true">
                {(user.username || "U").slice(0, 1).toUpperCase()}
              </span>
              <span>{user.username}</span>
            </div>
          </div>
        </header>

        <main id="main-content" className="content">
          <Routes>
            <Route path="/" element={<DashboardPage user={user} />} />
            <Route path="/exams" element={<ExamsPage user={user} />} />
            <Route path="/submissions" element={<SubmissionsPage />} />
            <Route path="/workspace/:documentId" element={<EvaluationWorkspacePage />} />
            <Route path="/register" element={isPrivileged ? <ResultRegisterPage /> : <Navigate to="/" replace />} />
            <Route path="/devices" element={<ProfileDevicesPage user={user} onRefreshUser={onRefreshUser} />} />
            <Route path="/admin/security" element={isSuperAdmin ? <AdminSecurityPage /> : <Navigate to="/" replace />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </main>
      </div>
    </div>
  );
};

export const App: React.FC = () => {
  const [user, setUser] = useState<UserInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [showActivate, setShowActivate] = useState(
    () => typeof window !== "undefined" && window.location.pathname.startsWith("/activate")
  );
  const [theme, toggleTheme] = useTheme();

  const loadMe = async () => {
    try {
      const me = await apiRequest<UserInfo>("/auth/me");
      setUser(me);
    } catch {
      setUser(null);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadMe();
  }, []);

  const handleLogout = async () => {
    await apiRequest("/auth/logout", { method: "POST", body: "{}" }).catch(() => {});
    setUser(null);
  };

  if (loading) {
    return (
      <div className="auth-form-pane" style={{ minHeight: "100dvh" }}>
        <div className="auth-card" style={{ textAlign: "center" }}>
          Initializing secure session...
        </div>
      </div>
    );
  }

  if (!user) {
    if (showActivate) {
      return <ActivateAccountPage onBackLogin={() => setShowActivate(false)} />;
    }
    return <LoginPage onAuthenticated={setUser} onGoActivate={() => setShowActivate(true)} />;
  }

  return (
    <BrowserRouter>
      <ShellRoutes
        user={user}
        onLogout={handleLogout}
        onRefreshUser={loadMe}
        theme={theme}
        onToggleTheme={toggleTheme}
      />
    </BrowserRouter>
  );
};

export default App;
