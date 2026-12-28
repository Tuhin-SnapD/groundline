import { useEffect, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { DiagnosticsView } from "./components/DiagnosticsView";
import { DocumentsView } from "./components/DocumentsView";
import { EvaluationView } from "./components/EvaluationView";
import { SearchQAView } from "./components/SearchQAView";
import { Sidebar } from "./components/Sidebar";
import { TenancySecurityView } from "./components/TenancySecurityView";
import {
  AUDIT_EVENTS,
  COLLECTIONS,
  DOCUMENTS,
  EVALUATION_RUNS,
  QUERY_SCENARIOS,
  TENANTS,
} from "./data/mockConsoleData";
import type { DocumentRecord, NavTab, RetrievalMode } from "./types";

const TAB_TITLES: Record<NavTab, { title: string; subtitle: string }> = {
  qa: {
    title: "Search & Grounded Question Answering",
    subtitle:
      "Hybrid dense + sparse BM25 retrieval (RRF), server-injected ACL pre-filters, and strict CitationVerifier provenance",
  },
  documents: {
    title: "Document Ingestion, Versioning & Lifecycles",
    subtitle:
      "SHA-256 deduplication, versioned chunking recipes, Redis Streams DLQ diagnostics, and Release 1 ACL inheritance",
  },
  diagnostics: {
    title: "Retrieval Diagnostics & Operational Observability",
    subtitle:
      "Per-stage latency waterfalls, Postgres hydration ACL revalidation drops, and OpenTelemetry trace correlation",
  },
  evaluation: {
    title: "Reproducible Evaluation & Regression Gates",
    subtitle:
      "Pinned checksummed datasets, deterministic IR/citation metrics, and opt-in external LLM-as-judge isolation",
  },
  security: {
    title: "Multi-Tenancy, ACL Truth Table & Audit Trail",
    subtitle:
      "Transaction-scoped PostgreSQL FORCE RLS, CollectionGate AND DocumentGate evaluation, and append-only audit_events",
  },
};

export function App() {
  const [activeTab, setActiveTab] = useState<NavTab>("qa");
  const [selectedTenantId, setSelectedTenantId] = useState(TENANTS[0].id);
  const [selectedScenarioId, setSelectedScenarioId] = useState(QUERY_SCENARIOS[0].id);
  const [retrievalMode, setRetrievalMode] = useState<RetrievalMode>("hybrid");
  const [rerankEnabled, setRerankEnabled] = useState(true);
  const [documents, setDocuments] = useState<DocumentRecord[]>(DOCUMENTS);
  const [apiLiveStatus, setApiLiveStatus] = useState<"connected" | "preview">("preview");

  useEffect(() => {
    let active = true;
    fetch("/health/ready")
      .then((res) => {
        if (active && res.ok) setApiLiveStatus("connected");
      })
      .catch(() => {
        if (active) setApiLiveStatus("preview");
      });
    return () => {
      active = false;
    };
  }, []);

  const selectedTenant = TENANTS.find((t) => t.id === selectedTenantId) ?? TENANTS[0];
  const activeScenario =
    QUERY_SCENARIOS.find((s) => s.id === selectedScenarioId) ?? QUERY_SCENARIOS[0];

  const handleRetryFailed = (docId: string) => {
    setDocuments((prev) =>
      prev.map((d) =>
        d.id === docId
          ? {
              ...d,
              versionStatus: "processing",
              errorCode: undefined,
              errorDetail: undefined,
            }
          : d
      )
    );
  };

  const failedCount = documents.filter((d) => d.versionStatus === "failed").length;
  const header = TAB_TITLES[activeTab];

  return (
    <div className="app-shell">
      <Sidebar
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        tenants={TENANTS}
        selectedTenant={selectedTenant}
        onSelectTenant={setSelectedTenantId}
        documentCount={documents.length}
        failedCount={failedCount}
        apiLiveStatus={apiLiveStatus}
      />

      <main className="main-col">
        <header className="topbar">
          <div className="topbar-title-wrap">
            <div className="topbar-title">{header.title}</div>
            <div className="topbar-sub">{header.subtitle}</div>
          </div>
          <div className="topbar-pills">
            <span className="pill emerald mono">
              <ShieldCheck size={13} />
              {selectedTenant.slug} · FORCE RLS
            </span>
            <span className="pill cyan mono">P95 Retrieval: 142ms</span>
            <span className="pill mono">API v1</span>
          </div>
        </header>

        <div className="content-pad">
          {activeTab === "qa" && (
            <SearchQAView
              tenant={selectedTenant}
              scenarios={QUERY_SCENARIOS}
              activeScenario={activeScenario}
              onSelectScenario={setSelectedScenarioId}
              retrievalMode={retrievalMode}
              onChangeMode={setRetrievalMode}
              rerankEnabled={rerankEnabled}
              onToggleRerank={() => setRerankEnabled((v) => !v)}
            />
          )}

          {activeTab === "documents" && (
            <DocumentsView
              collections={COLLECTIONS}
              documents={documents}
              onRetryFailed={handleRetryFailed}
            />
          )}

          {activeTab === "diagnostics" && <DiagnosticsView scenarios={QUERY_SCENARIOS} />}

          {activeTab === "evaluation" && <EvaluationView runs={EVALUATION_RUNS} />}

          {activeTab === "security" && (
            <TenancySecurityView tenant={selectedTenant} auditEvents={AUDIT_EVENTS} />
          )}
        </div>
      </main>
    </div>
  );
}
export default App;
