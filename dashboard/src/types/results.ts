/**
 * Exact TypeScript mirror of `/schemas/results.schema.json`.
 */

export type BugClass = 'injection' | 'broken_auth' | 'race' | 'logic' | 'none';

export type Severity = 'critical' | 'high' | 'medium' | 'low' | 'none';

export type Verdict = 'TP' | 'FN' | 'FP' | 'CLEAN';

export type CommentType = 'inline' | 'summary' | 'review';

export type Label = 'TP' | 'FP' | 'IGNORE_STYLE';

export type LabelSource = 'human' | 'judge' | 'unlabeled';

export interface ClassMetrics {
  bug_class: BugClass;
  total_prs: number;
  tp: number;
  fp: number;
  fn: number;
  ignored_style?: number;
  precision: number;
  recall: number;
  f1: number;
}

export interface ReviewerMetrics {
  reviewer_name: string;
  tp: number;
  fp: number;
  fn: number;
  ignored_style?: number;
  precision: number;
  recall: number;
  f1: number;
  control_prs_flagged: number;
  control_prs_total: number;
  control_fpr: number;
  by_class?: Record<string, ClassMetrics>;
}

export interface JudgeAgreement {
  judge_model?: string | null;
  total_judge_labeled?: number;
  total_human_labeled?: number;
  overlap_count?: number;
  agreements?: number;
  disagreements?: number;
  agreement_rate?: number | null;
  agreement_pct?: number | null;
}

export interface PRCommentEvidence {
  comment_id: string;
  reviewer_name: string;
  comment_type: CommentType;
  file_path?: string | null;
  line?: number | null;
  body: string;
  url?: string | null;
  label?: Label | null;
  label_source?: LabelSource;
  judge_label?: Label | null;
  judge_rationale?: string | null;
  human_label?: Label | null;
  human_notes?: string | null;
  line_proximity_ok?: boolean;
}

export interface PRReviewerResult {
  reviewer_name: string;
  verdict: Verdict;
  tp_count: number;
  raw_tp_comments?: number;
  fp_count: number;
  fn_count: number;
  ignored_style_count?: number;
  comments?: PRCommentEvidence[];
}

export interface PRMatrixEntry {
  pr_number: number;
  branch: string;
  title: string;
  is_control: boolean;
  bug_class: BugClass;
  severity: Severity;
  target_file?: string | null;
  target_function?: string | null;
  line_range?: [number, number] | null;
  root_cause?: string;
  required_fix_concept?: string;
  reproduction_test?: string;
  reviewer_results?: Record<string, PRReviewerResult>;
}

export interface ScorecardResults {
  schema_version?: string;
  is_mock?: boolean;
  generated_at: string;
  repo?: string | null;
  total_prs: number;
  buggy_prs: number;
  control_prs: number;
  reviewers?: string[];
  reviewer_metrics?: Record<string, ReviewerMetrics>;
  pr_matrix?: PRMatrixEntry[];
  judge_agreement?: JudgeAgreement;
}
