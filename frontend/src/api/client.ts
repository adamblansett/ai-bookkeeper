import type {
  AuditLogEntry,
  AuditVerifyResult,
  ChartOfAccount,
  Contractor1099Summary,
  DashboardSummary,
  LedgerTransaction,
  MissingReceiptReminder,
  ReceiptItem,
  TaxExceptionItem,
  WorkpaperPack,
} from '../types/bookkeeper';

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const err = (await res.json()) as { detail?: string };
      if (err.detail) detail = err.detail;
    } catch {
      // ignore parse failure
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const bookkeeperApi = {
  getDashboardSummary: (): Promise<DashboardSummary> =>
    requestJson('/api/v1/dashboard/summary'),
  listCoa: (): Promise<ChartOfAccount[]> => requestJson('/api/v1/categorization/coa'),
  listTransactions: (): Promise<LedgerTransaction[]> =>
    requestJson('/api/v1/categorization/transactions'),
  classifyPending: (): Promise<{ processed_count: number; categorized_count: number }> =>
    requestJson('/api/v1/categorization/classify', { method: 'POST', body: JSON.stringify({}) }),
  createTransaction: (payload: {
    tx_date: string;
    vendor: string;
    description: string;
    amount: number;
    tx_type: 'expense' | 'income';
  }): Promise<LedgerTransaction> =>
    requestJson('/api/v1/categorization/transactions', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listReceipts: (): Promise<ReceiptItem[]> => requestJson('/api/v1/receipts'),
  matchReceipts: (): Promise<{ matched_count: number; unmatched_count: number }> =>
    requestJson('/api/v1/receipts/match', { method: 'POST', body: JSON.stringify({}) }),
  listMissingReceipts: (): Promise<MissingReceiptReminder[]> =>
    requestJson('/api/v1/receipts/missing'),
  get1099Summary: (): Promise<Contractor1099Summary[]> =>
    requestJson('/api/v1/tax/1099-summary'),
  listExceptions: (): Promise<TaxExceptionItem[]> => requestJson('/api/v1/tax/exceptions'),
  listWorkpapers: (): Promise<WorkpaperPack[]> => requestJson('/api/v1/workpapers'),
  generateWorkpaper: (period: string): Promise<WorkpaperPack> =>
    requestJson('/api/v1/workpapers/generate', {
      method: 'POST',
      body: JSON.stringify({ period }),
    }),
  signoffWorkpaper: (id: string, reviewer: string, notes: string): Promise<WorkpaperPack> =>
    requestJson(`/api/v1/workpapers/${id}/signoff`, {
      method: 'POST',
      body: JSON.stringify({ reviewer, notes }),
    }),
  listAuditLogs: (): Promise<AuditLogEntry[]> => requestJson('/api/v1/audit'),
  verifyAuditChain: (): Promise<AuditVerifyResult> => requestJson('/api/v1/audit/verify'),
};
