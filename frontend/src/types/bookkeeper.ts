export interface HealthStatus {
  status: string;
  service: string;
  app_name: string;
  version: string;
  environment: string;
  llm_provider: string;
}

export interface DashboardSummary {
  total_transactions: number;
  pending_transactions: number;
  unmatched_receipts: number;
  total_revenue: number;
  total_expenses: number;
  deductible_expenses: number;
  contractors_requiring_1099: number;
  open_exceptions: number;
  signed_off_workpapers: number;
}

export interface ChartOfAccount {
  code: string;
  name: string;
  account_type: string;
  deductibility_pct: number;
  tax_line: string;
}

export interface SplitLine {
  id: string;
  transaction_id: string;
  coa_code: string;
  amount: number;
  memo: string;
}

export interface LedgerTransaction {
  id: string;
  tx_date: string;
  period: string;
  vendor: string;
  description: string;
  amount: number;
  tx_type: 'expense' | 'income';
  coa_code: string | null;
  confidence: number;
  classification_source: string;
  classification_rationale: string;
  is_split: boolean;
  is_1099_contractor: boolean;
  contractor_tin_on_file: boolean;
  is_personal: boolean;
  status: string;
  receipt_id: string | null;
  splits: SplitLine[];
}

export interface ReceiptItem {
  id: string;
  vendor: string;
  receipt_date: string;
  subtotal: number;
  tax_amount: number;
  total_amount: number;
  raw_ocr_text: string;
  matched_transaction_id: string | null;
  match_confidence: number;
  match_method: string;
  status: string;
}

export interface MissingReceiptReminder {
  transaction_id: string;
  tx_date: string;
  vendor: string;
  amount: number;
  period: string;
  threshold: number;
  reason: string;
}

export interface Contractor1099Summary {
  vendor: string;
  total_paid: number;
  threshold: number;
  requires_1099_nec: boolean;
  tin_on_file: boolean;
  filing_status: string;
}

export interface TaxExceptionItem {
  exception_id: string;
  category: string;
  severity: string;
  period: string;
  transaction_id: string;
  vendor: string;
  amount: number;
  message: string;
}

export interface WorkpaperPack {
  id: string;
  period: string;
  status: string;
  total_revenue: number;
  total_expenses: number;
  net_income: number;
  deductible_expenses: number;
  trial_balance_debits: number;
  trial_balance_credits: number;
  trial_balance_balanced: boolean;
  open_high_exceptions: number;
  signed_off_by: string | null;
  signoff_notes: string;
  pack_hash: string;
}

export interface AuditLogEntry {
  id: string;
  sequence_num: number;
  actor: string;
  action: string;
  entity_type: string;
  entity_id: string;
  summary: string;
  prev_hash: string;
  entry_hash: string;
  created_at: string;
}

export interface AuditVerifyResult {
  valid: boolean;
  total_entries: number;
  latest_hash: string | null;
  broken_at_sequence: number | null;
}
