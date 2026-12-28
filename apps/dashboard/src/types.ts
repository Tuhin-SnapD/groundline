export type NavTab = "qa" | "documents" | "diagnostics" | "evaluation" | "security";

export type RetrievalMode = "hybrid" | "dense" | "sparse";

export type InsufficientEvidencePolicy = "abstain_explicitly" | "return_partial_with_disclaimer";

export interface TenantWorkspace {
  id: string;
  orgName: string;
  name: string;
  slug: string;
  isolationTier: "shared_rls" | "dedicated_collection";
  activePrincipals: string[];
  roleName: string;
}

export interface CollectionItem {
  id: string;
  name: string;
  visibility: "tenant" | "restricted";
  aclPrincipals: string[];
  aclVersion: number;
  indexConfigName: string;
  documentCount: number;
  chunkCount: number;
}

export interface RetrievedPassageItem {
  retrievedPassageId: string;
  chunkId: string;
  documentId: string;
  documentTitle: string;
  documentVersionId: string;
  versionNumber: number;
  collectionName: string;
  content: string;
  sourceLocation: {
    pageStart?: number;
    sectionPath: string[];
    charRange: string;
  };
  aclBadge: string;
  denseRank: number | null;
  denseScore: number | null;
  sparseRank: number | null;
  sparseScore: number | null;
  fusedScore: number;
  rerankScore: number | null;
  finalRank: number;
}

export interface VerifiedCitation {
  citationIndex: number;
  documentId: string;
  documentTitle: string;
  documentVersionId: string;
  versionNumber: number;
  chunkId: string;
  retrievedPassageId: string;
  sourceLocationLabel: string;
  verificationStatus: "verified" | "flagged_unverified";
}

export interface QueryScenario {
  id: string;
  label: string;
  query: string;
  collectionScope: string[];
  evidenceStatus: "sufficient" | "insufficient";
  answerSegments: Array<{ text: string; citationIndex?: number }>;
  citations: VerifiedCitation[];
  passages: RetrievedPassageItem[];
  hydrationDroppedCount: number;
  hydrationDropReason?: string;
  latencyMs: {
    authRls: number;
    densePrefetch: number;
    sparsePrefetch: number;
    hydrationAcl: number;
    rerank: number;
    generation: number;
    total: number;
  };
  usage: {
    promptTokens: number;
    completionTokens: number;
    llmProvider: string;
    llmModel: string;
    rerankModel: string;
  };
  retrievalRunId: string;
}

export interface DocumentRecord {
  id: string;
  title: string;
  filename: string;
  format: "PDF" | "DOCX" | "MD" | "HTML" | "TXT";
  collectionName: string;
  versionNumber: number;
  sha256Short: string;
  chunkCount: number;
  chunkStrategy: "structure_aware" | "recursive" | "semantic";
  visibility: "tenant" | "restricted";
  inheritCollectionAcl: boolean;
  aclPrincipals: string[];
  aclVersion: number;
  lifecycleStatus: "active" | "deleting";
  versionStatus: "indexed" | "processing" | "failed";
  errorCode?: string;
  errorDetail?: string;
  updatedAt: string;
}

export interface EvaluationRunRecord {
  id: string;
  name: string;
  datasetName: string;
  datasetVersion: string;
  indexConfig: string;
  retrievalMode: string;
  rerankEnabled: boolean;
  externalJudgeOptIn: boolean;
  judgeModel: string;
  status: "succeeded" | "regression_flagged";
  metrics: {
    recallAt10: number;
    precisionAt5: number;
    mrrAt10: number;
    ndcgAt10: number;
    citationValidity: number;
    faithfulness: number | null;
    p95LatencyMs: number;
  };
  createdAt: string;
}

export interface AuditEventRecord {
  id: string;
  timestamp: string;
  actor: string;
  action: string;
  resource: string;
  outcome: "allowed" | "denied" | "purged";
  traceId: string;
  detail: string;
}
