import { BarChart3, CheckCircle2, Lock, ShieldAlert } from "lucide-react";
import type { EvaluationRunRecord } from "../types";

interface EvaluationViewProps {
  runs: EvaluationRunRecord[];
}

export function EvaluationView({ runs }: EvaluationViewProps) {
  return (
    <>
      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Best Recall@10</div>
          <div className="kpi-val" style={{ color: "#10b981" }}>
            0.93
          </div>
          <div className="kpi-sub">+0.12 vs. Dense-Only Baseline</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Best nDCG@10</div>
          <div className="kpi-val" style={{ color: "#22d3ee" }}>
            0.89
          </div>
          <div className="kpi-sub">Hybrid RRF + Rerank (acme-eng-golden v2.1)</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Citation Validity</div>
          <div className="kpi-val" style={{ color: "#10b981" }}>
            100%
          </div>
          <div className="kpi-sub">Deterministic verification against RetrievalRun</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">External Judge Egress</div>
          <div className="kpi-val">OPT-IN</div>
          <div className="kpi-sub">external_judge_opt_in=false by default</div>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <div className="card-title">
            <BarChart3 size={15} color="#22d3ee" />
            <span>Reproducible Evaluation Runs & Regression Gates (FR-09)</span>
          </div>
          <span className="pill emerald mono">
            <Lock size={11} />
            Zero External Egress Default
          </span>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Run & Configuration</th>
                <th>Recall@10</th>
                <th>Precision@5</th>
                <th>MRR@10</th>
                <th>nDCG@10</th>
                <th>Citation Valid</th>
                <th>Judge / Isolation</th>
                <th>Gate Status</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td>
                    <div style={{ color: "#f1f5f9", fontWeight: 600 }}>{r.name}</div>
                    <div className="mono" style={{ fontSize: 10.5, color: "#64748b" }}>
                      {r.datasetName} ({r.datasetVersion}) · {r.retrievalMode}
                    </div>
                  </td>
                  <td className="mono">{r.metrics.recallAt10.toFixed(2)}</td>
                  <td className="mono">{r.metrics.precisionAt5.toFixed(2)}</td>
                  <td className="mono">{r.metrics.mrrAt10.toFixed(2)}</td>
                  <td className="mono" style={{ color: "#67e8f9", fontWeight: 600 }}>
                    {r.metrics.ndcgAt10.toFixed(2)}
                  </td>
                  <td className="mono">{(r.metrics.citationValidity * 100).toFixed(0)}%</td>
                  <td>
                    <div className="mono" style={{ fontSize: 11 }}>{r.judgeModel}</div>
                    <div className="mono" style={{ fontSize: 10.5, color: "#64748b" }}>
                      external_judge_opt_in={String(r.externalJudgeOptIn)}
                    </div>
                  </td>
                  <td>
                    {r.status === "succeeded" ? (
                      <span className="pill emerald mono">
                        <CheckCircle2 size={11} />
                        pass
                      </span>
                    ) : (
                      <span className="pill rose mono">
                        <ShieldAlert size={11} />
                        regression
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
