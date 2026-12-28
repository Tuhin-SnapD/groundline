import {
  Activity,
  BarChart3,
  FileText,
  Lock,
  SearchCheck,
  ShieldCheck,
} from "lucide-react";
import type { NavTab, TenantWorkspace } from "../types";

interface SidebarProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  tenants: TenantWorkspace[];
  selectedTenant: TenantWorkspace;
  onSelectTenant: (tenantId: string) => void;
  documentCount: number;
  failedCount: number;
  apiLiveStatus: "connected" | "preview";
}

export function Sidebar({
  activeTab,
  onSelectTab,
  tenants,
  selectedTenant,
  onSelectTenant,
  documentCount,
  failedCount,
  apiLiveStatus,
}: SidebarProps) {
  const navItems: Array<{
    id: NavTab;
    label: string;
    icon: typeof SearchCheck;
    badge?: string;
  }> = [
    { id: "qa", label: "Search & Grounded QA", icon: SearchCheck },
    {
      id: "documents",
      label: "Ingestion & Documents",
      icon: FileText,
      badge: failedCount > 0 ? `${documentCount} (${failedCount} fail)` : `${documentCount}`,
    },
    { id: "diagnostics", label: "Retrieval Diagnostics", icon: Activity },
    { id: "evaluation", label: "Evaluation Runs", icon: BarChart3, badge: "3" },
    { id: "security", label: "Tenancy, ACL & Audit", icon: ShieldCheck },
  ];

  return (
    <aside className="sidebar">
      <div className="brand-row">
        <div className="brand-mark">GL</div>
        <div>
          <div className="brand-title">Groundline</div>
          <div className="brand-sub">Knowledge Intelligence</div>
        </div>
      </div>

      <div className="tenant-box">
        <div className="tenant-label">
          <span>{selectedTenant.orgName}</span>
          <span className="mono" style={{ color: "#34d399" }}>
            RLS ON
          </span>
        </div>
        <select
          className="tenant-select"
          aria-label="Active Tenant Workspace"
          value={selectedTenant.id}
          onChange={(e) => onSelectTenant(e.target.value)}
        >
          {tenants.map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
        </select>
        <div className="tenant-meta">
          <Lock size={12} color="#34d399" />
          <span className="mono">{selectedTenant.roleName}</span>
          <span>·</span>
          <span>{selectedTenant.activePrincipals.length} principals</span>
        </div>
      </div>

      <nav className="nav-list" aria-label="Console Navigation">
        {navItems.map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              className={`nav-btn ${activeTab === item.id ? "active" : ""}`}
              onClick={() => onSelectTab(item.id)}
            >
              <span className="nav-btn-left">
                <Icon size={15} />
                <span>{item.label}</span>
              </span>
              {item.badge && <span className="nav-count">{item.badge}</span>}
            </button>
          );
        })}
      </nav>

      <div className="sidebar-footer">
        <div className="tenant-label">
          <span>Core Infrastructure</span>
          <span className="mono">
            {apiLiveStatus === "connected" ? "LIVE API" : "SPEC DEMO"}
          </span>
        </div>
        {[
          { name: "PostgreSQL 16 (RLS)", detail: "groundline_app" },
          { name: "Qdrant (Dense+Sparse)", detail: "1536d RRF" },
          { name: "Redis 7 Streams", detail: "XACK / PEL" },
          { name: "RustFS (S3)", detail: "private bucket" },
        ].map((svc) => (
          <div className="infra-row" key={svc.name}>
            <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <span className="status-dot up" />
              {svc.name}
            </span>
            <span className="mono" style={{ fontSize: 10.5, color: "#64748b" }}>
              {svc.detail}
            </span>
          </div>
        ))}
      </div>
    </aside>
  );
}
