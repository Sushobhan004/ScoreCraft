import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import { describe, expect, it } from "vitest";
import { FileDropZone, formatBytes } from "./components/FileDropZone";
import { ReauthModal } from "./components/ReauthModal";
import { StatusBadge } from "./components/StatusBadge";
import { AdminSecurityPage } from "./pages/AdminSecurityPage";
import { ActivateAccountPage, LoginPage } from "./pages/AuthPages";
import { DashboardPage } from "./pages/DashboardPage";
import { EvaluationWorkspacePage } from "./pages/EvaluationWorkspacePage";
import { ExamsPage } from "./pages/ExamsPage";
import { ProfileDevicesPage } from "./pages/ProfileDevicesPage";
import { ResultRegisterPage } from "./pages/ResultRegisterPage";
import { SubmissionsPage } from "./pages/SubmissionsPage";
import { ShellRoutes } from "./App";
import type { UserInfo } from "./types/api";

const DEMO_ADMIN: UserInfo = {
  id: "u-1",
  username: "admin",
  email: "admin@example.com",
  account_status: "ACTIVE",
  totp_enabled: true,
  roles: ["SUPER_ADMIN"],
  created_at: "2026-12-01T00:00:00Z",
  last_login_at: "2026-12-12T00:00:00Z",
};

describe("Helpers & accessible UI primitives", () => {
  it("formats file sizes cleanly across B, KB, and MB", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KB");
    expect(formatBytes(3 * 1024 * 1024)).toBe("3.00 MB");
  });

  it("renders StatusBadge across all 5 evaluation states with icons + text", () => {
    expect(renderToStaticMarkup(<StatusBadge status="CORRECT" />)).toContain("badge-green");
    expect(renderToStaticMarkup(<StatusBadge status="INCORRECT" />)).toContain("badge-red");
    expect(renderToStaticMarkup(<StatusBadge status="MULTIPLE_MARKS" />)).toContain("badge-amber");
    expect(renderToStaticMarkup(<StatusBadge status="UNCERTAIN" />)).toContain("badge-orange");
    expect(renderToStaticMarkup(<StatusBadge status="BLANK" />)).toContain("badge-slate");
  });

  it("renders FileDropZone with keyboard support and progress bar", () => {
    const html = renderToStaticMarkup(
      <FileDropZone label="Upload PDF" files={[]} onFilesChange={() => {}} progress={65} />
    );
    expect(html).toContain('role="progressbar"');
    expect(html).toContain("65%");
    expect(html).toContain('role="button"');
  });

  it("renders accessible ReauthModal dialog when open", () => {
    const html = renderToStaticMarkup(<ReauthModal open onClose={() => {}} onConfirmed={() => {}} />);
    expect(html).toContain('role="dialog"');
    expect(html).toContain('aria-modal="true"');
  });
});

describe("Responsive & accessible markup across all routes", () => {
  it("renders split-screen LoginPage and ActivateAccountPage cleanly", () => {
    const loginHtml = renderToStaticMarkup(<LoginPage onAuthenticated={() => {}} onGoActivate={() => {}} />);
    expect(loginHtml).toContain("auth-split");
    expect(loginHtml).toContain("auth-showcase");
    expect(loginHtml).toContain('aria-label="Show password"');
    expect(loginHtml).toContain("Private MCQ Evaluation Platform");
    expect(loginHtml).toContain('for="login-username"');
    expect(loginHtml).toContain("btn-info");
    expect(loginHtml).toContain("btn-warning");

    const activateHtml = renderToStaticMarkup(<ActivateAccountPage onBackLogin={() => {}} />);
    expect(activateHtml).toContain("auth-split");
    expect(activateHtml).toContain('aria-label="Show password"');
    expect(activateHtml).toContain("Account Activation");
    expect(activateHtml).toContain('for="act-token"');
  });

  it("renders ShellRoutes navigation drawer, collapsible desktop rail, theme toggle, and every page", () => {
    const checks: Array<{
      route: string;
      element: React.ReactNode;
      expectedTokens: string[];
    }> = [
      {
        route: "/",
        element: <DashboardPage user={DEMO_ADMIN} />,
        expectedTokens: ["kpi-grid", "kpi-indigo", "chart-legend", "Total Exams", "Total Students", "Average Score"],
      },
      {
        route: "/exams",
        element: <ExamsPage user={DEMO_ADMIN} />,
        expectedTokens: ["desktop-table-only", "mobile-cards-only", "Create Examination"],
      },
      {
        route: "/submissions",
        element: <SubmissionsPage />,
        expectedTokens: ["dropzone", "filter-toolbar", "Submitted Answer Sheets (0)", "Upload Answer Sheet"],
      },
      {
        route: "/workspace/doc-1",
        element: <EvaluationWorkspacePage />,
        expectedTokens: ["workspace-mobile-tabs", "workspace-3col", "viewer-frame"],
      },
      {
        route: "/register",
        element: <ResultRegisterPage />,
        expectedTokens: ["Centralized Examination Result Register", "Finalized Records (0)", "btn-primary"],
      },
      {
        route: "/devices",
        element: <ProfileDevicesPage user={DEMO_ADMIN} onRefreshUser={() => {}} />,
        expectedTokens: ["desktop-table-only", "mobile-cards-only", "Enroll New Passkey"],
      },
      {
        route: "/admin/security",
        element: <AdminSecurityPage />,
        expectedTokens: ["desktop-table-only", "mobile-cards-only", "Provision Account"],
      },
    ];

    for (const { route, element, expectedTokens } of checks) {
      const shellHtml = renderToStaticMarkup(
        <StaticRouter location={route}>
          <ShellRoutes
            user={DEMO_ADMIN}
            onLogout={() => {}}
            onRefreshUser={() => {}}
            theme="light"
            onToggleTheme={() => {}}
          />
        </StaticRouter>
      );
      expect(shellHtml).toContain("skip-link");
      expect(shellHtml).toContain("topbar-search");
      expect(shellHtml).toContain("topbar-user-chip");
      expect(shellHtml).toContain('aria-label="Account &amp; device settings"');
      expect(shellHtml).toContain('aria-label="Open navigation menu"');
      expect(shellHtml).toContain('aria-label="Collapse sidebar"');
      expect(shellHtml).toContain('id="main-content"');

      const pageHtml = renderToStaticMarkup(<StaticRouter location={route}>{element}</StaticRouter>);
      for (const tok of expectedTokens) {
        expect(pageHtml).toContain(tok);
      }
    }
  });
});
