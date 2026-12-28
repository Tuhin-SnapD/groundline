import { useState } from "react";
import { KeyRound, ShieldCheck } from "lucide-react";
import type { AuditEventRecord, TenantWorkspace } from "../types";

interface TenancySecurityViewProps {
  tenant: TenantWorkspace;
  auditEvents: AuditEventRecord[];
}

export function TenancySecurityView({ tenant, auditEvents }: TenancySecurityViewProps) {
  const [collectionVisibility, setCollectionVisibility] = useState<"tenant" | "restricted">(
    "restricted"
  );
  const [docInherit, setDocInherit] = useState(false);
  const [docVisibility, setDocVisibility] = useState<"tenant" | "restricted">("restricted");
  const [userInCollection, setUserInCollection] = useState(true);
  const [userInDoc, setUserInDoc] = useState(true);
  const [emptyPrincipals, setEmptyPrincipals] = useState(false);

  const collectionGate = collectionVisibility === "tenant" || (!emptyPrincipals && userInCollection);
  const effectiveDocVisibility = docInherit ? collectionVisibility : docVisibility;
  const effectiveDocMatch = docInherit ? userInCollection : userInDoc;
  const documentGate =
    effectiveDocVisibility === "tenant" || (!emptyPrincipals && effectiveDocMatch);
  const allowed = !emptyPrincipals && collectionGate && documentGate;

  return (
    <>
      <div className="qa-grid">
        <div className="card">
          <div className="card-header">
            <div className="card-title">
              <ShieldCheck size={15} color="#10b981" />
              <span>ACL Truth-Table Simulator (`CollectionGate AND DocumentGate`)</span>
            </div>
            <span className={`pill mono ${allowed ? "emerald" : "rose"}`}>
              {allowed ? "ALLOW (PRE-FILTER + HYDRATION)" : "DENY (FAIL CLOSED)"}
            </span>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <button
                type="button"
                className="btn-secondary"
                onClick={() =>
                  setCollectionVisibility((v) => (v === "tenant" ? "restricted" : "tenant"))
                }
              >
                Collection: <span className="mono">{collectionVisibility}</span>
              </button>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setDocInherit((v) => !v)}
              >
                inherit_collection_acl: <span className="mono">{String(docInherit)}</span>
              </button>
              {!docInherit && (
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() =>
                    setDocVisibility((v) => (v === "tenant" ? "restricted" : "tenant"))
                  }
                >
                  Document: <span className="mono">{docVisibility}</span>
                </button>
              )}
            </div>

            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setUserInCollection((v) => !v)}
              >
                P ∩ Collection ACL: <span className="mono">{String(userInCollection)}</span>
              </button>
              {!docInherit && (
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => setUserInDoc((v) => !v)}
                >
                  P ∩ Document ACL: <span className="mono">{String(userInDoc)}</span>
                </button>
              )}
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setEmptyPrincipals((v) => !v)}
              >
                Empty Principals (P=∅): <span className="mono">{String(emptyPrincipals)}</span>
              </button>
            </div>

            <div className="filter-banner" style={{ marginBottom: 0 }}>
              SET LOCAL app.current_tenant_id = &quot;{tenant.id}&quot;; -- role: groundline_app
              (NOBYPASSRLS)
              <br />
              CollectionGate={String(collectionGate)} AND DocumentGate={String(documentGate)} =&gt;{" "}
              {allowed ? "PERMIT" : "DENY"}
            </div>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <div className="card-title">
              <KeyRound size={15} color="#22d3ee" />
              <span>Active AuthContext & Scoped Principals</span>
            </div>
            <span className="pill emerald mono">FORCE RLS</span>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div className="infra-row">
              <span>Tenant Workspace</span>
              <span className="mono" style={{ color: "#f1f5f9" }}>
                {tenant.name}
              </span>
            </div>
            <div className="infra-row">
              <span>RBAC Role</span>
              <span className="mono" style={{ color: "#67e8f9" }}>
                {tenant.roleName}
              </span>
            </div>
            <div className="infra-row">
              <span>Resolved Principals</span>
              <span className="mono" style={{ fontSize: 11 }}>
                {tenant.activePrincipals.join(", ")}
              </span>
            </div>
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <div className="card-title">
            <ShieldCheck size={15} color="#22d3ee" />
            <span>Append-Only Security & Lifecycle Audit Log (`audit_events` · 365d Retention)</span>
          </div>
          <span className="pill mono">INSERT + SELECT only for groundline_app</span>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Time</th>
                <th>Actor</th>
                <th>Action</th>
                <th>Resource</th>
                <th>Outcome</th>
                <th>Detail & Trace</th>
              </tr>
            </thead>
            <tbody>
              {auditEvents.map((ev) => (
                <tr key={ev.id}>
                  <td className="mono">{ev.timestamp}</td>
                  <td className="mono">{ev.actor}</td>
                  <td className="mono" style={{ color: "#f1f5f9" }}>
                    {ev.action}
                  </td>
                  <td className="mono">{ev.resource}</td>
                  <td>
                    <span
                      className={`pill mono ${
                        ev.outcome === "allowed"
                          ? "emerald"
                          : ev.outcome === "purged"
                            ? "amber"
                            : "rose"
                      }`}
                    >
                      {ev.outcome}
                    </span>
                  </td>
                  <td>
                    <div>{ev.detail}</div>
                    <div className="mono" style={{ fontSize: 10.5, color: "#64748b" }}>
                      trace_id={ev.traceId}
                    </div>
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
