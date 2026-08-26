import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import type { FrameworkOverview, PageObjectEntry, RegistryDomain, RegistryTestEntry } from "../api/types";

type Tab = "coverage" | "framework";

export function RegistryPage() {
  const [tab, setTab] = useState<Tab>("coverage");
  const [domains, setDomains] = useState<RegistryDomain[]>([]);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [detail, setDetail] = useState<RegistryTestEntry[]>([]);
  const [framework, setFramework] = useState<FrameworkOverview | null>(null);
  const [expandedPO, setExpandedPO] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await api.getRegistry();
      setDomains(data);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load registry");
    }
  }, []);

  const loadFramework = useCallback(async () => {
    // Derive repo name from first domain's source_repo, fallback to default
    const repo = domains[0]?.source_repo || "voya-playwright-automation";
    try {
      const data = await api.getFramework(repo);
      setFramework(data);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load framework data");
    }
  }, [domains]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (tab === "framework" && !framework) {
      void loadFramework();
    }
  }, [tab, framework, loadFramework]);

  async function handleExpand(domain: string) {
    if (expanded === domain) {
      setExpanded(null);
      setDetail([]);
      return;
    }
    try {
      const entries = await api.getRegistryDomain(domain);
      setDetail(entries);
      setExpanded(domain);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load domain detail");
    }
  }

  async function handleSync() {
    setSyncing(true);
    try {
      await api.syncRegistry();
      await load();
      setFramework(null); // invalidate framework cache
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sync failed");
    } finally {
      setSyncing(false);
    }
  }

  return (
    <div className="stack">
      <div className="registry-header">
        <h2>Test Registry</h2>
        <button className="btn btn-secondary" onClick={handleSync} disabled={syncing}>
          {syncing ? "Syncing..." : "Sync Now"}
        </button>
      </div>

      <div className="tab-bar">
        <button
          className={`tab-btn ${tab === "coverage" ? "tab-btn--active" : ""}`}
          onClick={() => setTab("coverage")}
        >
          Test Coverage
        </button>
        <button
          className={`tab-btn ${tab === "framework" ? "tab-btn--active" : ""}`}
          onClick={() => setTab("framework")}
        >
          Framework Modules
        </button>
      </div>

      {error && <div className="error-banner">{error}</div>}

      {tab === "coverage" && (
        <CoverageTab
          domains={domains}
          expanded={expanded}
          detail={detail}
          onExpand={handleExpand}
        />
      )}

      {tab === "framework" && (
        <FrameworkTab
          framework={framework}
          expandedPO={expandedPO}
          onExpandPO={(name) => setExpandedPO(expandedPO === name ? null : name)}
        />
      )}
    </div>
  );
}

// ─── Coverage Tab ────────────────────────────────────────────────────────────

function CoverageTab({
  domains,
  expanded,
  detail,
  onExpand,
}: {
  domains: RegistryDomain[];
  expanded: string | null;
  detail: RegistryTestEntry[];
  onExpand: (domain: string) => void;
}) {
  return (
    <>
      <table className="registry-table">
        <thead>
          <tr>
            <th>Domain</th>
            <th>Tests</th>
            <th>Page Objects</th>
            <th>Stability</th>
            <th>Last Synced</th>
          </tr>
        </thead>
        <tbody>
          {domains.map((d) => (
            <tr
              key={d.domain}
              className={`registry-row ${expanded === d.domain ? "registry-row--expanded" : ""}`}
              onClick={() => onExpand(d.domain)}
            >
              <td className="registry-domain">{d.domain}</td>
              <td>{d.test_count}</td>
              <td>{d.page_object_count}</td>
              <td>
                <StabilityBar pct={d.stability_pct} />
              </td>
              <td className="muted">{new Date(d.last_synced).toLocaleDateString()}</td>
            </tr>
          ))}
          {domains.length === 0 && (
            <tr>
              <td colSpan={5} className="muted">
                No registry data. Click "Sync Now" to populate.
              </td>
            </tr>
          )}
        </tbody>
      </table>

      {expanded && detail.length > 0 && (
        <div className="registry-detail">
          <h3>{expanded}</h3>
          <table className="detail-table">
            <thead>
              <tr>
                <th>Method</th>
                <th>Title</th>
                <th>Surface</th>
                <th>Stability</th>
                <th>Markers</th>
              </tr>
            </thead>
            <tbody>
              {detail.map((entry) => (
                <tr key={entry.method}>
                  <td>
                    <code>{entry.method}</code>
                  </td>
                  <td>{entry.title}</td>
                  <td>{entry.surface}</td>
                  <td>
                    <span className={`stability stability--${entry.stability}`}>
                      {entry.stability}
                    </span>
                  </td>
                  <td className="muted">{entry.markers.join(", ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

// ─── Framework Tab ───────────────────────────────────────────────────────────

function FrameworkTab({
  framework,
  expandedPO,
  onExpandPO,
}: {
  framework: FrameworkOverview | null;
  expandedPO: string | null;
  onExpandPO: (name: string) => void;
}) {
  if (!framework) {
    return <p className="muted">Loading framework data...</p>;
  }

  return (
    <div className="framework-overview">
      {/* Framework metadata */}
      <div className="framework-meta">
        <div className="meta-row">
          <span className="meta-label">Repository</span>
          <span>{framework.source_repo}</span>
        </div>
        <div className="meta-row">
          <span className="meta-label">Profile</span>
          <span>{framework.profile || "—"}</span>
        </div>
        <div className="meta-row">
          <span className="meta-label">Base Class</span>
          <code>{framework.base_class || "—"}</code>
        </div>
        <div className="meta-row">
          <span className="meta-label">Structure</span>
          <span className="muted">
            apps: <code>{framework.structure.apps_dir}</code>
            {" | "}tests: <code>{framework.structure.tests_dir}</code>
            {" | "}core: <code>{framework.structure.core_dir}</code>
          </span>
        </div>
      </div>

      {/* Page Objects */}
      <section className="framework-section">
        <h3>Page Objects ({framework.page_objects.length})</h3>
        <table className="registry-table">
          <thead>
            <tr>
              <th>Class</th>
              <th>Module</th>
              <th>Domain</th>
              <th>Actions</th>
              <th>Selectors</th>
            </tr>
          </thead>
          <tbody>
            {framework.page_objects.map((po) => (
              <PageObjectRow
                key={po.class_name}
                po={po}
                expanded={expandedPO === po.class_name}
                onToggle={() => onExpandPO(po.class_name)}
              />
            ))}
            {framework.page_objects.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">
                  No page objects discovered. Run "Sync Now" with the repo cloned locally.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>

      {/* Base Actions */}
      {framework.available_base_actions.length > 0 && (
        <section className="framework-section">
          <h3>Base Page Actions</h3>
          <p className="muted">
            Inherited from <code>{framework.base_class}</code> — available on all page objects.
          </p>
          <div className="action-grid">
            {framework.available_base_actions.map((action) => (
              <code key={action} className="action-chip">{action}</code>
            ))}
          </div>
        </section>
      )}

      {/* Generation Rules */}
      {framework.generation_rules.length > 0 && (
        <section className="framework-section">
          <h3>Generation Rules</h3>
          <ul className="rules-list">
            {framework.generation_rules.map((rule, i) => (
              <li key={i}>{rule}</li>
            ))}
          </ul>
        </section>
      )}

      {/* Dependencies & Markers */}
      <div className="framework-footer">
        {framework.dependencies.length > 0 && (
          <section className="framework-section">
            <h3>Dependencies</h3>
            <div className="action-grid">
              {framework.dependencies.map((dep) => (
                <code key={dep} className="dep-chip">{dep}</code>
              ))}
            </div>
          </section>
        )}
        {framework.markers.length > 0 && (
          <section className="framework-section">
            <h3>Available Markers</h3>
            <div className="action-grid">
              {framework.markers.map((m) => (
                <span key={m} className="marker-chip">{m}</span>
              ))}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}

// ─── Page Object Row ─────────────────────────────────────────────────────────

function PageObjectRow({
  po,
  expanded,
  onToggle,
}: {
  po: PageObjectEntry;
  expanded: boolean;
  onToggle: () => void;
}) {
  return (
    <>
      <tr
        className={`registry-row ${expanded ? "registry-row--expanded" : ""}`}
        onClick={onToggle}
      >
        <td><code>{po.class_name}</code></td>
        <td className="muted">{po.module}</td>
        <td>{po.domain}</td>
        <td>{po.actions.length}</td>
        <td>{po.selectors_count}</td>
      </tr>
      {expanded && (
        <tr className="po-detail-row">
          <td colSpan={5}>
            <div className="po-detail">
              {po.elements_module && (
                <p className="muted">
                  Elements: <code>{po.elements_module}</code>
                </p>
              )}
              <div className="action-grid">
                {po.actions.map((action) => (
                  <code key={action} className="action-chip">{action}</code>
                ))}
              </div>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

// ─── Shared Components ───────────────────────────────────────────────────────

function StabilityBar({ pct }: { pct: number }) {
  const level = pct >= 80 ? "high" : pct >= 50 ? "medium" : "low";
  return (
    <span className={`stability-bar stability-bar--${level}`}>
      {pct}%
    </span>
  );
}
