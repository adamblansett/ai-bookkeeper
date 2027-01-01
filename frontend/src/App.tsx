import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  FileCheck2,
  LayoutDashboard,
  Receipt,
  Scale,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { bookkeeperApi } from './api/client';
import type {
  AuditLogEntry,
  AuditVerifyResult,
  ChartOfAccount,
  Contractor1099Summary,
  DashboardSummary,
  HealthStatus,
  LedgerTransaction,
  MissingReceiptReminder,
  ReceiptItem,
  TaxExceptionItem,
  WorkpaperPack,
} from './types/bookkeeper';

type TabId = 'overview' | 'transactions' | 'receipts' | 'tax' | 'workpapers' | 'audit';

const TABS: Array<{ id: TabId; label: string; icon: typeof LayoutDashboard }> = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'transactions', label: 'Transactions & COA', icon: Scale },
  { id: 'receipts', label: 'Receipts', icon: Receipt },
  { id: 'tax', label: 'Tax & 1099s', icon: AlertTriangle },
  { id: 'workpapers', label: 'Workpapers & CPA Sign-Off', icon: FileCheck2 },
  { id: 'audit', label: 'Audit Trail', icon: ShieldCheck },
];

export default function App() {
  const [activeTab, setActiveTab] = useState<TabId>('overview');
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [offline, setOffline] = useState(false);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [coaList, setCoaList] = useState<ChartOfAccount[]>([]);
  const [transactions, setTransactions] = useState<LedgerTransaction[]>([]);
  const [receipts, setReceipts] = useState<ReceiptItem[]>([]);
  const [missingReceipts, setMissingReceipts] = useState<MissingReceiptReminder[]>([]);
  const [contractors, setContractors] = useState<Contractor1099Summary[]>([]);
  const [exceptions, setExceptions] = useState<TaxExceptionItem[]>([]);
  const [workpapers, setWorkpapers] = useState<WorkpaperPack[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLogEntry[]>([]);
  const [auditVerify, setAuditVerify] = useState<AuditVerifyResult | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [periodInput, setPeriodInput] = useState('2026-11');
  const [reviewerInput, setReviewerInput] = useState('CPA Reviewer');

  const refreshData = useCallback(async () => {
    try {
      const [
        sumRes,
        coaRes,
        txRes,
        recRes,
        missRes,
        c1099Res,
        excRes,
        wpRes,
        audRes,
      ] = await Promise.all([
        bookkeeperApi.getDashboardSummary(),
        bookkeeperApi.listCoa(),
        bookkeeperApi.listTransactions(),
        bookkeeperApi.listReceipts(),
        bookkeeperApi.listMissingReceipts(),
        bookkeeperApi.get1099Summary(),
        bookkeeperApi.listExceptions(),
        bookkeeperApi.listWorkpapers(),
        bookkeeperApi.listAuditLogs(),
      ]);
      setSummary(sumRes);
      setCoaList(coaRes);
      setTransactions(txRes);
      setReceipts(recRes);
      setMissingReceipts(missRes);
      setContractors(c1099Res);
      setExceptions(excRes);
      setWorkpapers(wpRes);
      setAuditLogs(audRes);
    } catch {
      // Keep preview resilient if domain API is offline in tests or static preview.
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function bootstrap() {
      try {
        const response = await fetch('/api/v1/health');
        if (!response.ok) {
          if (!cancelled) setOffline(true);
          return;
        }
        const payload = (await response.json()) as HealthStatus;
        if (!cancelled) {
          setHealth(payload);
          setOffline(false);
        }
        await refreshData();
      } catch {
        if (!cancelled) setOffline(true);
      }
    }
    void bootstrap();
    return () => {
      cancelled = true;
    };
  }, [refreshData]);

  async function handleClassifyPending() {
    setErrorMsg(null);
    try {
      const res = await bookkeeperApi.classifyPending();
      setBanner(`Classified ${res.processed_count} pending transactions.`);
      await refreshData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Classification failed.');
    }
  }

  async function handleMatchReceipts() {
    setErrorMsg(null);
    try {
      const res = await bookkeeperApi.matchReceipts();
      setBanner(`Matched ${res.matched_count} receipts (${res.unmatched_count} remaining).`);
      await refreshData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Receipt matching failed.');
    }
  }

  async function handleGenerateWorkpaper() {
    setErrorMsg(null);
    try {
      const wp = await bookkeeperApi.generateWorkpaper(periodInput);
      setBanner(`Generated ${wp.period} workpaper pack (Net Income $${wp.net_income.toFixed(2)}).`);
      await refreshData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Workpaper generation failed.');
    }
  }

  async function handleSignoffWorkpaper(id: string) {
    setErrorMsg(null);
    try {
      const wp = await bookkeeperApi.signoffWorkpaper(
        id,
        reviewerInput,
        'Period-end tie-out reviewed and approved.'
      );
      setBanner(`Workpaper ${wp.period} signed off by ${wp.signed_off_by}.`);
      await refreshData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Sign-off blocked.');
    }
  }

  async function handleVerifyAudit() {
    setErrorMsg(null);
    try {
      const res = await bookkeeperApi.verifyAuditChain();
      setAuditVerify(res);
      setBanner(
        res.valid
          ? `SHA-256 audit chain verified across ${res.total_entries} entries.`
          : `Audit chain broken at sequence ${res.broken_at_sequence}.`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Audit verification failed.');
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-indigo-600">
              Phase 3 — Self-Hosted Accounting &amp; CPA Workbench
            </p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-slate-900">
              AI Bookkeeper &amp; Tax Prep Assistant
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              COA categorization, receipt matching, 1099 &amp; deductibility tracking, and
              SHA-256 workpaper packs behind CPA sign-off.
            </p>
          </div>
          <div className="flex items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3.5 py-1.5 text-xs font-medium">
            <Activity
              className={`h-3.5 w-3.5 ${
                health?.status === 'ok'
                  ? 'text-emerald-600'
                  : offline
                  ? 'text-amber-600'
                  : 'text-slate-400'
              }`}
            />
            <span>
              {health?.status === 'ok'
                ? `API Healthy (${health.llm_provider})`
                : offline
                ? 'Offline Preview'
                : 'Checking API...'}
            </span>
          </div>
        </div>
        <nav className="mx-auto flex max-w-6xl gap-1 overflow-x-auto px-6">
          {TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`flex items-center gap-2 border-b-2 px-3.5 py-3 text-sm font-medium whitespace-nowrap transition-colors ${
                  active
                    ? 'border-indigo-600 text-indigo-600'
                    : 'border-transparent text-slate-600 hover:text-slate-900'
                }`}
              >
                <Icon className="h-4 w-4" />
                {tab.label}
              </button>
            );
          })}
        </nav>
      </header>

      <main className="mx-auto max-w-6xl space-y-6 px-6 py-8">
        {banner && (
          <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{banner}</span>
          </div>
        )}
        {errorMsg && (
          <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{errorMsg}</span>
          </div>
        )}

        {activeTab === 'overview' && (
          <section className="space-y-6">
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <p className="text-xs font-medium uppercase text-slate-500">Total Revenue</p>
                <p className="mt-2 text-2xl font-bold text-slate-900">
                  ${(summary?.total_revenue ?? 0).toLocaleString()}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <p className="text-xs font-medium uppercase text-slate-500">Deductible Expenses</p>
                <p className="mt-2 text-2xl font-bold text-emerald-700">
                  ${(summary?.deductible_expenses ?? 0).toLocaleString()}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  of ${(summary?.total_expenses ?? 0).toLocaleString()} gross
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <p className="text-xs font-medium uppercase text-slate-500">Pending Review</p>
                <p className="mt-2 text-2xl font-bold text-amber-600">
                  {summary?.pending_transactions ?? 0} txns / {summary?.unmatched_receipts ?? 0}{' '}
                  receipts
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <p className="text-xs font-medium uppercase text-slate-500">Open Tax Exceptions</p>
                <p className="mt-2 text-2xl font-bold text-rose-600">
                  {summary?.open_exceptions ?? 0}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {summary?.contractors_requiring_1099 ?? 0} contractors &ge; $600
                </p>
              </div>
            </div>

            <div className="flex flex-wrap gap-3">
              <button
                type="button"
                onClick={() => void handleClassifyPending()}
                className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
              >
                <Sparkles className="h-4 w-4" />
                Classify Pending Transactions
              </button>
              <button
                type="button"
                onClick={() => void handleMatchReceipts()}
                className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"
              >
                <Receipt className="h-4 w-4" />
                Auto-Match Receipts
              </button>
              <button
                type="button"
                onClick={() => void handleGenerateWorkpaper()}
                className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"
              >
                <FileCheck2 className="h-4 w-4" />
                Generate {periodInput} Workpaper
              </button>
            </div>
          </section>
        )}

        {activeTab === 'transactions' && (
          <section className="space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold">Ledger Transactions ({transactions.length})</h2>
              <button
                type="button"
                onClick={() => void handleClassifyPending()}
                className="rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700"
              >
                Classify Pending
              </button>
            </div>
            <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
              <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                <thead className="bg-slate-50 text-xs uppercase text-slate-500">
                  <tr>
                    <th className="px-4 py-3">Date</th>
                    <th className="px-4 py-3">Vendor</th>
                    <th className="px-4 py-3">Amount</th>
                    <th className="px-4 py-3">COA</th>
                    <th className="px-4 py-3">Source</th>
                    <th className="px-4 py-3">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {transactions.map((tx) => (
                    <tr key={tx.id}>
                      <td className="px-4 py-3 text-slate-600">{tx.tx_date}</td>
                      <td className="px-4 py-3 font-medium text-slate-900">
                        {tx.vendor}
                        <p className="text-xs font-normal text-slate-500">{tx.description}</p>
                      </td>
                      <td className="px-4 py-3 font-mono">${tx.amount.toFixed(2)}</td>
                      <td className="px-4 py-3 font-mono text-xs">{tx.coa_code ?? '—'}</td>
                      <td className="px-4 py-3 text-xs text-slate-600">
                        {tx.classification_source}
                      </td>
                      <td className="px-4 py-3">
                        <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
                          {tx.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <h3 className="text-sm font-semibold text-slate-800">
                Chart of Accounts ({coaList.length})
              </h3>
              <div className="mt-2 grid gap-2 sm:grid-cols-3">
                {coaList.map((c) => (
                  <div key={c.code} className="rounded-lg border border-slate-100 bg-slate-50 p-2.5 text-xs">
                    <span className="font-mono font-semibold">{c.code}</span> · {c.name} (
                    {c.deductibility_pct}% ded.)
                  </div>
                ))}
              </div>
            </div>
          </section>
        )}

        {activeTab === 'receipts' && (
          <section className="space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold">Receipts &amp; Missing-Receipt Reminders</h2>
              <button
                type="button"
                onClick={() => void handleMatchReceipts()}
                className="rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700"
              >
                Run Receipt Matcher
              </button>
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <h3 className="text-sm font-semibold">Ingested Receipts ({receipts.length})</h3>
                <ul className="mt-3 space-y-2 text-sm">
                  {receipts.map((r) => (
                    <li
                      key={r.id}
                      className="flex items-center justify-between rounded-lg border border-slate-100 p-3"
                    >
                      <div>
                        <p className="font-medium">{r.vendor}</p>
                        <p className="text-xs text-slate-500">
                          {r.receipt_date} · {r.match_method}
                        </p>
                      </div>
                      <div className="text-right">
                        <p className="font-mono font-semibold">${r.total_amount.toFixed(2)}</p>
                        <p className="text-xs text-slate-500">{r.status}</p>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
              <div className="rounded-xl border border-amber-200 bg-amber-50/40 p-4 shadow-sm">
                <h3 className="text-sm font-semibold text-amber-900">
                  Missing Receipts &ge; $75 ({missingReceipts.length})
                </h3>
                <ul className="mt-3 space-y-2 text-sm">
                  {missingReceipts.map((m) => (
                    <li
                      key={m.transaction_id}
                      className="rounded-lg border border-amber-200 bg-white p-3"
                    >
                      <div className="flex justify-between font-medium">
                        <span>{m.vendor}</span>
                        <span className="font-mono">${m.amount.toFixed(2)}</span>
                      </div>
                      <p className="mt-1 text-xs text-amber-800">{m.reason}</p>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </section>
        )}

        {activeTab === 'tax' && (
          <section className="grid gap-6 md:grid-cols-2">
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <h2 className="text-base font-semibold">1099-NEC Contractor Threshold Tracker</h2>
              <div className="mt-3 space-y-2">
                {contractors.map((c) => (
                  <div key={c.vendor} className="rounded-lg border border-slate-100 p-3 text-sm">
                    <div className="flex justify-between font-medium">
                      <span>{c.vendor}</span>
                      <span className="font-mono">${c.total_paid.toFixed(2)}</span>
                    </div>
                    <p className="mt-1 text-xs text-slate-600">
                      Status: <span className="font-semibold">{c.filing_status}</span> · TIN on
                      file: {c.tin_on_file ? 'Yes' : 'No'}
                    </p>
                  </div>
                ))}
              </div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <h2 className="text-base font-semibold">
                Flagged Exceptions ({exceptions.length})
              </h2>
              <div className="mt-3 space-y-2">
                {exceptions.map((e) => (
                  <div key={e.exception_id} className="rounded-lg border border-slate-100 p-3 text-sm">
                    <div className="flex items-center justify-between">
                      <span className="font-medium">{e.vendor}</span>
                      <span className="rounded bg-rose-100 px-2 py-0.5 text-xs font-semibold text-rose-800">
                        {e.severity}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-slate-600">{e.message}</p>
                  </div>
                ))}
              </div>
            </div>
          </section>
        )}

        {activeTab === 'workpapers' && (
          <section className="space-y-4">
            <div className="flex flex-wrap items-end gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <div>
                <label className="block text-xs font-medium text-slate-600">Period (YYYY-MM)</label>
                <input
                  value={periodInput}
                  onChange={(e) => setPeriodInput(e.target.value)}
                  className="mt-1 rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600">CPA Reviewer</label>
                <input
                  value={reviewerInput}
                  onChange={(e) => setReviewerInput(e.target.value)}
                  className="mt-1 rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                />
              </div>
              <button
                type="button"
                onClick={() => void handleGenerateWorkpaper()}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
              >
                Generate Workpaper
              </button>
            </div>

            <div className="space-y-3">
              {workpapers.map((wp) => (
                <div
                  key={wp.id}
                  className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-base font-semibold">Period {wp.period}</h3>
                      <p className="text-xs text-slate-500 font-mono">SHA-256: {wp.pack_hash}</p>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold">
                        {wp.status}
                      </span>
                      {wp.status !== 'signed_off' && (
                        <button
                          type="button"
                          onClick={() => void handleSignoffWorkpaper(wp.id)}
                          className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
                        >
                          CPA Sign-Off
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="mt-3 grid gap-3 text-xs sm:grid-cols-4">
                    <div>Revenue: ${wp.total_revenue.toFixed(2)}</div>
                    <div>Expenses: ${wp.total_expenses.toFixed(2)}</div>
                    <div>Net Income: ${wp.net_income.toFixed(2)}</div>
                    <div>
                      TB Balanced: {wp.trial_balance_balanced ? 'Yes' : 'No'} (High Exc:{' '}
                      {wp.open_high_exceptions})
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {activeTab === 'audit' && (
          <section className="space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold">Immutable SHA-256 Audit Trail</h2>
              <button
                type="button"
                onClick={() => void handleVerifyAudit()}
                className="rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700"
              >
                Verify Hash Chain
              </button>
            </div>
            {auditVerify && (
              <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs">
                Chain Valid: <strong>{String(auditVerify.valid)}</strong> · Entries:{' '}
                {auditVerify.total_entries}
              </div>
            )}
            <div className="space-y-2">
              {auditLogs.map((entry) => (
                <div key={entry.id} className="rounded-lg border border-slate-200 bg-white p-3 text-xs">
                  <div className="flex justify-between font-semibold">
                    <span>
                      #{entry.sequence_num} · {entry.action} ({entry.actor})
                    </span>
                    <span className="font-mono text-slate-500">
                      {entry.entry_hash.slice(0, 16)}...
                    </span>
                  </div>
                  <p className="mt-1 text-slate-600">{entry.summary}</p>
                </div>
              ))}
            </div>
          </section>
        )}
      </main>

      <footer
        role="contentinfo"
        className="border-t border-slate-200 bg-white/80 px-6 py-4 text-[11px] leading-relaxed text-slate-500"
      >
        <div className="mx-auto max-w-6xl">
          <strong className="font-semibold text-slate-700">Important Bookkeeping &amp; Tax Disclaimer:</strong>{' '}
          AI-assisted bookkeeping aid only—not financial, CPA, accounting, tax, or legal advice, and does not guarantee IRS or GAAP compliance. AI can make mistakes; verify all categorizations, deductions, 1099-NEC flags, and workpapers with a licensed CPA or tax professional. Provided &ldquo;as is&rdquo; under the MIT License at your own risk with no warranty or liability.
        </div>
      </footer>
    </div>
  );
}
