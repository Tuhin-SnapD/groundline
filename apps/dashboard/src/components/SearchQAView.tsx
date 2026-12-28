import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Filter,
  Play,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import type { QueryScenario, RetrievalMode, TenantWorkspace } from "../types";

interface SearchQAViewProps {
  tenant: TenantWorkspace;
  scenarios: QueryScenario[];
  activeScenario: QueryScenario;
  onSelectScenario: (id: string) => void;
  retrievalMode: RetrievalMode;
  onChangeMode: (mode: RetrievalMode) => void;
  rerankEnabled: boolean;
  onToggleRerank: () => void;
}

export function SearchQAView({
  tenant,
  scenarios,
  activeScenario,
  onSelectScenario,
  retrievalMode,
  onChangeMode,
  rerankEnabled,
  onToggleRerank,
}: SearchQAViewProps) {
  const [queryInput, setQueryInput] = useState(activeScenario.query);
  const [highlightedCitation, setHighlightedCitation] = useState<number | null>(1);

  const handleSelectScenario = (scenario: QueryScenario) => {
    onSelectScenario(scenario.id);
    setQueryInput(scenario.query);
    setHighlightedCitation(scenario.citations[0]?.citationIndex ?? null);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const matched = scenarios.find((s) =>
      s.query.toLowerCase().includes(queryInput.trim().toLowerCase().slice(0, 18))
    );
    if (matched) {
      onSelectScenario(matched.id);
    }
  };

  const totalMs =
    activeScenario.latencyMs.authRls +
    (retrievalMode !== "sparse" ? activeScenario.latencyMs.densePrefetch : 0) +
    (retrievalMode !== "dense" ? activeScenario.latencyMs.sparsePrefetch : 0) +
    activeScenario.latencyMs.hydrationAcl +
    (rerankEnabled ? activeScenario.latencyMs.rerank : 0) +
    activeScenario.latencyMs.generation;

  const displayedPassages = [...activeScenario.passages].sort((a, b) => {
    if (rerankEnabled) return a.finalRank - b.finalRank;
    if (retrievalMode === "dense") return (a.denseRank ?? 99) - (b.denseRank ?? 99);
    if (retrievalMode === "sparse") return (a.sparseRank ?? 99) - (b.sparseRank ?? 99);
    return b.fusedScore - a.fusedScore;
  });

  const highlightedPassageId = activeScenario.citations.find(
    (c) => c.citationIndex === highlightedCitation
  )?.retrievedPassageId;

  return (
    <>
      <div className="card">
        <form className="query-form" onSubmit={handleSubmit}>
          <div className="query-input-row">
            <input
              className="query-input"
              aria-label="Grounded knowledge query"
              value={queryInput}
              onChange={(e) => setQueryInput(e.target.value)}
              placeholder="Ask across authorized enterprise collections..."
            />
            <button type="submit" className="btn-primary">
              <Play size={14} />
              Execute /api/v1/qa
            </button>
          </div>

          <div className="controls-strip">
            <div className="preset-strip">
              <span style={{ fontSize: 11, color: "#64748b" }}>Scenarios:</span>
              {scenarios.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  className={`preset-chip ${activeScenario.id === s.id ? "active" : ""}`}
                  onClick={() => handleSelectScenario(s)}
                >
                  {s.label}
                </button>
              ))}
            </div>

            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <div className="segmented" role="group" aria-label="Retrieval Mode">
                {(["hybrid", "dense", "sparse"] as RetrievalMode[]).map((m) => (
                  <button
                    key={m}
                    type="button"
                    className={`seg-btn ${retrievalMode === m ? "active" : ""}`}
                    onClick={() => onChangeMode(m)}
                  >
                    {m === "hybrid" ? "Hybrid (RRF k=60)" : m === "dense" ? "Dense" : "Sparse BM25"}
                  </button>
                ))}
              </div>

              <button
                type="button"
                className="btn-secondary"
                onClick={onToggleRerank}
                style={{
                  borderColor: rerankEnabled ? "rgba(34,211,238,0.45)" : undefined,
                  color: rerankEnabled ? "#67e8f9" : undefined,
                }}
              >
                <Sparkles size={13} />
                Reranker: {rerankEnabled ? "ON (v3.5)" : "OFF"}
              </button>
            </div>
          </div>
        </form>
      </div>

      <div className="qa-grid">
        {/* Left: Grounded Answer & Citation Verification */}
        <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="card-header" style={{ marginBottom: 0 }}>
            <div className="card-title">
              {activeScenario.evidenceStatus === "sufficient" ? (
                <CheckCircle2 size={16} color="#10b981" />
              ) : (
                <ShieldAlert size={16} color="#f59e0b" />
              )}
              <span>Grounded Answer & Citation Integrity</span>
            </div>
            <div style={{ display: "flex", gap: 6 }}>
              {activeScenario.evidenceStatus === "sufficient" ? (
                <span className="pill emerald mono">
                  {activeScenario.citations.length}/{activeScenario.citations.length} CITATIONS VERIFIED
                </span>
              ) : (
                <span className="pill amber mono">INSUFFICIENT EVIDENCE · ABSTAINED</span>
              )}
            </div>
          </div>

          <div className="answer-prose">
            {activeScenario.answerSegments.map((seg, idx) =>
              seg.citationIndex ? (
                <button
                  key={idx}
                  type="button"
                  className={`cite-badge ${
                    highlightedCitation === seg.citationIndex ? "selected" : ""
                  }`}
                  onClick={() => setHighlightedCitation(seg.citationIndex ?? null)}
                  title={`Highlight source passage [${seg.citationIndex}]`}
                >
                  {seg.text}
                </button>
              ) : (
                <span key={idx}>{seg.text}</span>
              )
            )}
          </div>

          <div>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                fontSize: 11.5,
                color: "#94a3b8",
                marginBottom: 4,
              }}
            >
              <span>
                Pipeline Waterfall ·{" "}
                <span className="mono">{activeScenario.usage.llmModel}</span>
              </span>
              <span className="mono" style={{ color: "#f1f5f9" }}>
                Total {totalMs} ms · {activeScenario.usage.promptTokens} in /{" "}
                {activeScenario.usage.completionTokens} out tok
              </span>
            </div>
            <div className="waterfall-bar" aria-label="Pipeline Latency Breakdown">
              <div
                className="wf-seg"
                style={{ width: "4%", background: "#34d399" }}
                title="Auth & Postgres RLS"
              />
              <div
                className="wf-seg"
                style={{ width: "14%", background: "#22d3ee" }}
                title="Qdrant Dense + Sparse + RRF"
              />
              <div
                className="wf-seg"
                style={{ width: "6%", background: "#60a5fa" }}
                title="Postgres Hydration & ACL Revalidation"
              />
              {rerankEnabled && activeScenario.latencyMs.rerank > 0 && (
                <div
                  className="wf-seg"
                  style={{ width: "18%", background: "#f59e0b" }}
                  title="Reranker"
                />
              )}
              {activeScenario.latencyMs.generation > 0 && (
                <div
                  className="wf-seg"
                  style={{ width: "58%", background: "#818cf8" }}
                  title="LLM Generation + Citation Verifier"
                />
              )}
            </div>
            <div className="legend-row mono">
              <span>Auth/RLS {activeScenario.latencyMs.authRls}ms</span>
              <span>
                Qdrant{" "}
                {(retrievalMode !== "sparse" ? activeScenario.latencyMs.densePrefetch : 0) +
                  (retrievalMode !== "dense" ? activeScenario.latencyMs.sparsePrefetch : 0)}
                ms
              </span>
              <span>Hydration ACL {activeScenario.latencyMs.hydrationAcl}ms</span>
              {rerankEnabled && <span>Rerank {activeScenario.latencyMs.rerank}ms</span>}
              <span>LLM {activeScenario.latencyMs.generation}ms</span>
            </div>
          </div>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Ref</th>
                  <th>Source Document</th>
                  <th>Chunk & Location</th>
                  <th>Verifier</th>
                </tr>
              </thead>
              <tbody>
                {activeScenario.citations.length === 0 ? (
                  <tr>
                    <td colSpan={4} style={{ textAlign: "center", color: "#94a3b8" }}>
                      Zero citations emitted — `insufficient_evidence_policy=abstain_explicitly` prevented hallucination.
                    </td>
                  </tr>
                ) : (
                  activeScenario.citations.map((c) => (
                    <tr
                      key={c.citationIndex}
                      onClick={() => setHighlightedCitation(c.citationIndex)}
                      style={{
                        cursor: "pointer",
                        background:
                          highlightedCitation === c.citationIndex
                            ? "rgba(34, 211, 238, 0.08)"
                            : undefined,
                      }}
                    >
                      <td className="mono" style={{ color: "#67e8f9", fontWeight: 600 }}>
                        [{c.citationIndex}]
                      </td>
                      <td>
                        <div style={{ color: "#f1f5f9", fontWeight: 500 }}>
                          {c.documentTitle}
                        </div>
                        <div className="mono" style={{ fontSize: 10.5, color: "#64748b" }}>
                          v{c.versionNumber} · {c.documentId.slice(0, 14)}…
                        </div>
                      </td>
                      <td>
                        <div>{c.sourceLocationLabel}</div>
                        <div className="mono" style={{ fontSize: 10.5, color: "#64748b" }}>
                          {c.chunkId.slice(0, 18)}…
                        </div>
                      </td>
                      <td>
                        <span className="pill emerald mono">{c.verificationStatus}</span>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Right: Retrieval Observability & Authorization Pre-Filter */}
        <div className="card">
          <div className="card-header">
            <div className="card-title">
              <Filter size={15} color="#22d3ee" />
              <span>Retrieval Observability & Pre-Filters</span>
            </div>
            <span className="mono" style={{ fontSize: 11, color: "#64748b" }}>
              run {activeScenario.retrievalRunId.slice(-12)}
            </span>
          </div>

          <div className="filter-banner">
            tenant_id=&quot;{tenant.slug}&quot; AND status=&quot;active&quot; AND
            CollectionGate(principals) AND DocumentGate(principals)
          </div>

          {activeScenario.hydrationDroppedCount > 0 && activeScenario.hydrationDropReason && (
            <div className="hydration-alert">
              <AlertTriangle size={15} color="#f59e0b" style={{ flexShrink: 0, marginTop: 1 }} />
              <span>{activeScenario.hydrationDropReason}</span>
            </div>
          )}

          <div className="passage-list">
            {displayedPassages.length === 0 ? (
              <div
                style={{
                  padding: 18,
                  border: "1px dashed #2c3d5c",
                  borderRadius: 8,
                  color: "#94a3b8",
                  textAlign: "center",
                }}
              >
                0 authorized passages passed similarity & ACL pre-filters.
              </div>
            ) : (
              displayedPassages.map((p, idx) => (
                <div
                  key={p.retrievedPassageId}
                  className={`passage-card ${
                    highlightedPassageId === p.retrievedPassageId ? "highlighted" : ""
                  }`}
                >
                  <div className="passage-head">
                    <span className="passage-doc">
                      #{idx + 1} · {p.documentTitle}{" "}
                      <span className="mono" style={{ fontSize: 11, color: "#64748b" }}>
                        (v{p.versionNumber})
                      </span>
                    </span>
                    <span className="pill cyan mono" style={{ fontSize: 10.5 }}>
                      {p.aclBadge}
                    </span>
                  </div>

                  <div className="passage-text">{p.content}</div>

                  <div className="score-strip">
                    <div className="score-cell">
                      Dense
                      <strong>
                        #{p.denseRank ?? "-"} · {p.denseScore?.toFixed(2) ?? "-"}
                      </strong>
                    </div>
                    <div className="score-cell">
                      Sparse BM25
                      <strong>
                        #{p.sparseRank ?? "-"} · {p.sparseScore?.toFixed(2) ?? "-"}
                      </strong>
                    </div>
                    <div className="score-cell">
                      RRF Fused
                      <strong>{p.fusedScore.toFixed(4)}</strong>
                    </div>
                    <div className="score-cell">
                      Rerank
                      <strong>
                        {rerankEnabled && p.rerankScore !== null
                          ? p.rerankScore.toFixed(2)
                          : "bypassed"}
                      </strong>
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </>
  );
}
