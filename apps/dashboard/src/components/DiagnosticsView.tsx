import { Activity, Layers } from "lucide-react";
import type { QueryScenario } from "../types";

interface DiagnosticsViewProps {
  scenarios: QueryScenario[];
}

export function DiagnosticsView({ scenarios }: DiagnosticsViewProps) {
  return (
    <>
      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">API Platform Overhead (P95)</div>
          <div className="kpi-val" style={{ color: "#10b981" }}>
            28 ms
          </div>
          <div className="kpi-sub">NFR-01 Target: &lt; 100 ms (excl. providers)</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Hybrid Retrieval (P95)</div>
          <div className="kpi-val" style={{ color: "#22d3ee" }}>
            142 ms
          </div>
          <div className="kpi-sub">NFR-01 Target: &lt; 500 ms (reference profile)</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Hydration ACL Drops</div>
          <div className="kpi-val" style={{ color: "#f59e0b" }}>
            1
          </div>
          <div className="kpi-sub">Stale Qdrant candidates blocked by Postgres SoR</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Citation Resolution Rate</div>
          <div className="kpi-val" style={{ color: "#10b981" }}>
            100.0%
          </div>
          <div className="kpi-sub">Zero unresolvable chunk references</div>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <div className="card-title">
            <Activity size={15} color="#22d3ee" />
            <span>Persisted Retrieval & Reranking Runs (PostgreSQL Diagnostics)</span>
          </div>
          <span className="pill mono">GET /api/v1/retrieval-runs/&#123;run_id&#125;</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Run ID & Query</th>
                <th>Dense / Sparse</th>
                <th>Hydration Guard</th>
                <th>Rerank</th>
                <th>LLM & Total</th>
              </tr>
            </thead>
            <tbody>
              {scenarios.map((s) => (
                <tr key={s.retrievalRunId}>
                  <td>
                    <div style={{ color: "#f1f5f9", fontWeight: 500 }}>{s.label}</div>
                    <div className="mono" style={{ fontSize: 10.5, color: "#64748b" }}>
                      {s.retrievalRunId}
                    </div>
                  </td>
                  <td className="mono">
                    {s.latencyMs.densePrefetch}ms / {s.latencyMs.sparsePrefetch}ms
                  </td>
                  <td>
                    <span className="mono">{s.latencyMs.hydrationAcl}ms</span>
                    {s.hydrationDroppedCount > 0 ? (
                      <div className="mono" style={{ fontSize: 10.5, color: "#fcd34d" }}>
                        dropped {s.hydrationDroppedCount} stale ACL
                      </div>
                    ) : (
                      <div className="mono" style={{ fontSize: 10.5, color: "#34d399" }}>
                        0 stale drops
                      </div>
                    )}
                  </td>
                  <td className="mono">
                    {s.latencyMs.rerank > 0 ? `${s.latencyMs.rerank}ms` : "skipped"}
                  </td>
                  <td className="mono" style={{ color: "#f1f5f9" }}>
                    {s.latencyMs.generation}ms ({s.latencyMs.total}ms total)
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <div className="card-title">
            <Layers size={15} color="#10b981" />
            <span>OpenTelemetry & Worker Pipeline Guarantees</span>
          </div>
        </div>
        <div style={{ color: "#94a3b8", fontSize: 12.5 }}>
          Every API request propagates <span className="mono">X-Request-ID</span> and W3C{" "}
          <span className="mono">traceparent</span> across Redis Streams into{" "}
          <span className="mono">worker-ingestion</span> and <span className="mono">worker-eval</span>,
          correlating PostgreSQL <span className="mono">RetrievalRun</span> diagnostics with Prometheus
          histograms and Grafana dashboards.
        </div>
      </div>
    </>
  );
}
