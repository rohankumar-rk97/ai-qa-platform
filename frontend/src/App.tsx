import { useEffect } from "react";
import { DashboardPage } from "./pages/DashboardPage";
import { GeneratePage } from "./pages/GeneratePage";
import { AutomatePage } from "./pages/AutomatePage";
import { RegistryPage } from "./pages/RegistryPage";
import { WorkflowDetailPage } from "./pages/WorkflowDetailPage";
import { ApiLogsPage } from "./pages/ApiLogsPage";
import { navigate, usePathname } from "./router";

type Route =
  | { kind: "dashboard" }
  | { kind: "generate" }
  | { kind: "generate-detail"; workflowId: string }
  | { kind: "automate" }
  | { kind: "automate-detail"; workflowId: string }
  | { kind: "registry" }
  | { kind: "api-logs" }
  | { kind: "workflow"; workflowId: string }
  | { kind: "not-found" };

function matchRoute(pathname: string): Route {
  if (pathname === "/" || pathname === "") {
    return { kind: "dashboard" };
  }

  if (pathname === "/generate") {
    return { kind: "generate" };
  }

  const generateMatch = /^\/generate\/([^/]+)\/?$/.exec(pathname);
  if (generateMatch?.[1]) {
    return { kind: "generate-detail", workflowId: decodeURIComponent(generateMatch[1]) };
  }

  if (pathname === "/automate") {
    return { kind: "automate" };
  }

  const automateMatch = /^\/automate\/([^/]+)\/?$/.exec(pathname);
  if (automateMatch?.[1]) {
    return { kind: "automate-detail", workflowId: decodeURIComponent(automateMatch[1]) };
  }

  if (pathname === "/registry") {
    return { kind: "registry" };
  }

  if (pathname === "/api-logs") {
    return { kind: "api-logs" };
  }

  const workflowMatch = /^\/workflows\/([^/]+)\/?$/.exec(pathname);
  if (workflowMatch?.[1]) {
    try {
      return { kind: "workflow", workflowId: decodeURIComponent(workflowMatch[1]) };
    } catch {
      return { kind: "not-found" };
    }
  }

  return { kind: "not-found" };
}

export function App() {
  const pathname = usePathname();
  const route = matchRoute(pathname);

  useEffect(() => {
    if (route.kind === "not-found") {
      navigate("/", { replace: true });
    }
  }, [route.kind]);

  return (
    <div className="app-shell">
      <header className="topbar">
        <a className="brand" href="/">
          QA AI Platform
        </a>
        <nav className="topbar-nav">
          <a href="/generate" onClick={(e) => { e.preventDefault(); navigate("/generate"); }}>
            Generate
          </a>
          <a href="/automate" onClick={(e) => { e.preventDefault(); navigate("/automate"); }}>
            Automate
          </a>
          <a href="/registry" onClick={(e) => { e.preventDefault(); navigate("/registry"); }}>
            Registry
          </a>
          <a href="/api-logs" onClick={(e) => { e.preventDefault(); navigate("/api-logs"); }}>
            Logs
          </a>
        </nav>
      </header>
      {route.kind === "dashboard" && <DashboardPage />}
      {route.kind === "generate" && <GeneratePage />}
      {route.kind === "generate-detail" && <GeneratePage workflowId={route.workflowId} />}
      {route.kind === "automate" && <AutomatePage />}
      {route.kind === "automate-detail" && <AutomatePage workflowId={route.workflowId} />}
      {route.kind === "registry" && <RegistryPage />}
      {route.kind === "api-logs" && <ApiLogsPage />}
      {route.kind === "workflow" && <WorkflowDetailPage workflowId={route.workflowId} />}
    </div>
  );
}
