export type DatasetStatus = "uploaded" | "processing" | "ready" | "failed";

export interface Coercion {
  column: string;
  original_name: string;
  action: string;
  converted: number;
  failed: number;
  failure_examples: string[];
  detail: string;
}

export interface Dataset {
  dataset_id: string;
  filename: string;
  status: DatasetStatus;
  created_at: string;
  table?: string | null;
  row_count?: number | null;
  column_count?: number | null;
  error?: string | null;
  ingestion?: {
    encoding?: string | null;
    delimiter?: string | null;
    header_detected?: boolean;
    sheet?: string | null;
    sheets?: string[];
    column_map?: Record<string, string>;
    coercions?: Coercion[];
  } | null;
}

export interface ColumnProfile {
  name: string;
  original_name: string;
  duck_type: string;
  semantic_type: "numeric" | "categorical" | "date" | "identifier" | "text";
  null_count: number;
  null_ratio: number;
  distinct_count: number;
  min: unknown;
  max: unknown;
  mean: number | null;
  median?: number | null;
  top_values: { value: string; count: number }[];
  samples: string[];
}

export interface QualityFlag {
  kind: string;
  severity: "info" | "warning";
  column?: string;
  message: string;
}

export interface Profile {
  dataset_id: string;
  table: string;
  row_count: number;
  column_count: number;
  duplicate_rows: number;
  columns: ColumnProfile[];
  quality_flags: QualityFlag[];
}

export interface Step {
  index: number;
  at: string;
  kind: "plan" | "schema" | "sql" | "sql_error" | "chart" | "tool_error" | "note" | "finish";
  purpose?: string;
  sql?: string;
  error?: string;
  attempt?: number;
  result_id?: string;
  row_count?: number;
  columns?: string[];
  chart_id?: string;
  text?: string;
}

export interface EvidenceResult {
  result_id: string;
  sql: string;
  purpose: string;
  columns: string[];
  rows: unknown[][];
  row_count: number;
  truncated: boolean;
}

export interface Finding {
  statement: string;
  result_id: string | null;
  contribution: string;
}

export interface Chart {
  chart_id: string;
  result_id: string;
  type: string;
  truncated: boolean;
  spec: { data: unknown[]; layout: Record<string, unknown> };
}

export interface Analysis {
  analysis_id: string;
  dataset_id: string;
  question: string;
  status: "queued" | "running" | "complete" | "refused" | "incomplete" | "failed";
  created_at: string;
  plan: { steps: string[]; assumptions: string[]; answerable: boolean; refusal_reason: string } | null;
  steps: Step[];
  evidence: EvidenceResult[];
  charts: Chart[];
  definitions?: { term: string; definition: string; score: number }[];
  result: {
    answerable: boolean;
    refusal_reason: string;
    headline: string;
    findings: Finding[];
    caveats: string[];
    follow_ups: string[];
  } | null;
  stop_reason?: string | null;
  error?: string | null;
  tokens_used?: number;
}

export interface Definition {
  term: string;
  definition: string;
  embedded?: boolean;
}
