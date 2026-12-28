import { AlertCircle, RefreshCw, Shield, Upload } from "lucide-react";
import type { CollectionItem, DocumentRecord } from "../types";

interface DocumentsViewProps {
  collections: CollectionItem[];
  documents: DocumentRecord[];
  onRetryFailed: (docId: string) => void;
}

export function DocumentsView({ collections, documents, onRetryFailed }: DocumentsViewProps) {
  return (
    <>
      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Collections</div>
          <div className="kpi-val">{collections.length}</div>
          <div className="kpi-sub">Pinned to versioned IndexConfiguration</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Indexed Chunks</div>
          <div className="kpi-val">
            {collections.reduce((sum, c) => sum + c.chunkCount, 0).toLocaleString()}
          </div>
          <div className="kpi-sub">PostgreSQL SoR + Qdrant dense/sparse</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Active Pipeline</div>
          <div className="kpi-val" style={{ color: "#10b981" }}>
            {documents.filter((d) => d.versionStatus === "indexed").length} / {documents.length}
          </div>
          <div className="kpi-sub">Zero-downtime version cutover</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">DLQ Failures</div>
          <div className="kpi-val" style={{ color: "#fb7185" }}>
            {documents.filter((d) => d.versionStatus === "failed").length}
          </div>
          <div className="kpi-sub">Explicit error reporting (no silent drops)</div>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <div className="card-title">
            <Upload size={15} color="#22d3ee" />
            <span>Document Inventory, Versions & Ingestion Jobs</span>
          </div>
          <span className="pill mono">POST /api/v1/collections/&#123;id&#125;/documents · 202 Accepted</span>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Document & SHA-256</th>
                <th>Collection</th>
                <th>Version & Chunking</th>
                <th>ACL Policy</th>
                <th>Status / Diagnostics</th>
              </tr>
            </thead>
            <tbody>
              {documents.map((doc) => (
                <tr key={doc.id}>
                  <td>
                    <div style={{ color: "#f1f5f9", fontWeight: 600 }}>{doc.title}</div>
                    <div className="mono" style={{ fontSize: 10.5, color: "#64748b" }}>
                      {doc.format} · {doc.filename} · sha256:{doc.sha256Short}
                    </div>
                  </td>
                  <td>{doc.collectionName}</td>
                  <td>
                    <div className="mono">
                      v{doc.versionNumber} · {doc.chunkCount} chunks
                    </div>
                    <div className="mono" style={{ fontSize: 10.5, color: "#64748b" }}>
                      {doc.chunkStrategy}
                    </div>
                  </td>
                  <td>
                    <span
                      className={`pill mono ${doc.visibility === "restricted" ? "amber" : "emerald"}`}
                    >
                      <Shield size={11} />
                      {doc.visibility} (acl_v{doc.aclVersion})
                    </span>
                    <div className="mono" style={{ fontSize: 10.5, color: "#64748b", marginTop: 4 }}>
                      {doc.inheritCollectionAcl
                        ? "inherit_collection_acl=true"
                        : doc.aclPrincipals.join(", ")}
                    </div>
                  </td>
                  <td>
                    {doc.versionStatus === "indexed" && (
                      <span className="pill emerald mono">indexed · active</span>
                    )}
                    {doc.versionStatus === "processing" && (
                      <span className="pill cyan mono">processing (v{doc.versionNumber})</span>
                    )}
                    {doc.versionStatus === "failed" && (
                      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <span className="pill rose mono">
                            <AlertCircle size={11} />
                            {doc.errorCode}
                          </span>
                          <button
                            type="button"
                            className="btn-secondary"
                            onClick={() => onRetryFailed(doc.id)}
                          >
                            <RefreshCw size={11} />
                            Retry
                          </button>
                        </div>
                        <span style={{ fontSize: 11, color: "#fda4af" }}>{doc.errorDetail}</span>
                      </div>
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
