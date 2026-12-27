import { expect, test, type Page, type Route } from '@playwright/test';
import type {
  AuditLogEntry,
  ChartOfAccount,
  Contractor1099Summary,
  DashboardSummary,
  LedgerTransaction,
  MissingReceiptReminder,
  ReceiptItem,
  TaxExceptionItem,
  WorkpaperPack,
} from '../src/types/bookkeeper';

interface MockBookkeeperState {
  summary: DashboardSummary;
  coa: ChartOfAccount[];
  transactions: LedgerTransaction[];
  receipts: ReceiptItem[];
  missingReceipts: MissingReceiptReminder[];
  contractors: Contractor1099Summary[];
  exceptions: TaxExceptionItem[];
  workpapers: WorkpaperPack[];
  auditLogs: AuditLogEntry[];
}

function createSeedState(): MockBookkeeperState {
  return {
    summary: {
      total_transactions: 6,
      pending_transactions: 2,
      unmatched_receipts: 2,
      total_revenue: 12500,
      total_expenses: 2636.74,
      deductible_expenses: 2567.62,
      contractors_requiring_1099: 2,
      open_exceptions: 3,
      signed_off_workpapers: 0,
    },
    coa: [
      {
        code: '4000',
        name: 'Consulting & SaaS Revenue',
        account_type: 'revenue',
        deductibility_pct: 0,
        tax_line: 'Gross Receipts',
      },
      {
        code: '6100',
        name: 'Cloud & Software Subscriptions',
        account_type: 'expense',
        deductibility_pct: 100,
        tax_line: 'Schedule C - Office/Software',
      },
      {
        code: '6200',
        name: 'Contractors & Prof. Services',
        account_type: 'expense',
        deductibility_pct: 100,
        tax_line: 'Schedule C - Contract Labor',
      },
      {
        code: '6400',
        name: 'Business Meals (50%)',
        account_type: 'expense',
        deductibility_pct: 50,
        tax_line: 'Schedule C - Meals',
      },
    ],
    transactions: [
      {
        id: 'tx-aws-1',
        tx_date: '2026-11-03',
        period: '2026-11',
        vendor: 'Amazon Web Services',
        description: 'OFX FITID-9001 Production VPC hosting',
        amount: 412.5,
        tx_type: 'expense',
        coa_code: '6100',
        confidence: 0.98,
        classification_source: 'vendor_rule',
        classification_rationale: 'Matched rule Amazon Web Services',
        is_split: false,
        is_1099_contractor: false,
        contractor_tin_on_file: false,
        is_personal: false,
        status: 'categorized',
        receipt_id: null,
        splits: [],
      },
      {
        id: 'tx-meal-2',
        tx_date: '2026-11-12',
        period: '2026-11',
        vendor: 'Capital Grille',
        description: 'Plaid sync: Client onboarding dinner',
        amount: 138.24,
        tx_type: 'expense',
        coa_code: null,
        confidence: 0,
        classification_source: 'unclassified',
        classification_rationale: '',
        is_split: false,
        is_1099_contractor: false,
        contractor_tin_on_file: false,
        is_personal: false,
        status: 'pending',
        receipt_id: null,
        splits: [],
      },
      {
        id: 'tx-delta-3',
        tx_date: '2026-11-21',
        period: '2026-11',
        vendor: 'Delta Air Lines',
        description: 'Client workshop round-trip airfare',
        amount: 486.0,
        tx_type: 'expense',
        coa_code: null,
        confidence: 0,
        classification_source: 'unclassified',
        classification_rationale: '',
        is_split: false,
        is_1099_contractor: false,
        contractor_tin_on_file: false,
        is_personal: false,
        status: 'pending',
        receipt_id: null,
        splits: [],
      },
    ],
    receipts: [
      {
        id: 'rcpt-1',
        vendor: 'Amazon Web Services',
        receipt_date: '2026-11-03',
        subtotal: 412.5,
        tax_amount: 0,
        total_amount: 412.5,
        matched_transaction_id: null,
        match_confidence: 0,
        match_method: 'unmatched',
        status: 'unmatched',
      },
      {
        id: 'rcpt-2',
        vendor: 'Capital Grille',
        receipt_date: '2026-11-12',
        subtotal: 128.0,
        tax_amount: 10.24,
        total_amount: 138.24,
        matched_transaction_id: null,
        match_confidence: 0,
        match_method: 'unmatched',
        status: 'unmatched',
      },
    ],
    missingReceipts: [
      {
        transaction_id: 'tx-delta-3',
        tx_date: '2026-11-21',
        vendor: 'Delta Air Lines',
        amount: 486.0,
        period: '2026-11',
        threshold: 75.0,
        reason: 'Expense >= $75.00 without an attached receipt.',
      },
    ],
    contractors: [
      {
        vendor: 'Apex Bookkeeping Advisory',
        total_paid: 850.0,
        threshold: 600.0,
        requires_1099_nec: true,
        tin_on_file: true,
        filing_status: 'ready_for_1099',
      },
      {
        vendor: 'Jordan Dev Studio',
        total_paid: 750.0,
        threshold: 600.0,
        requires_1099_nec: true,
        tin_on_file: false,
        filing_status: 'missing_w9_tin',
      },
    ],
    exceptions: [
      {
        exception_id: 'w9-jordan',
        category: 'missing_w9_tin',
        severity: 'high',
        period: '2026-11',
        transaction_id: 'tx-jordan-1',
        vendor: 'Jordan Dev Studio',
        amount: 750.0,
        message: '1099 contractor total $750.00 exceeds $600.00 with no W-9/TIN on file.',
      },
    ],
    workpapers: [],
    auditLogs: [
      {
        id: 'aud-2',
        sequence_num: 2,
        actor: 'ai-categorizer',
        action: 'transaction_classified',
        entity_type: 'ledger_transaction',
        entity_id: 'tx-aws-1',
        summary: 'Classified Amazon Web Services ($412.50) -> COA 6100 [vendor_rule, conf=0.98].',
        prev_hash: 'a'.repeat(64),
        entry_hash: 'b'.repeat(64),
        created_at: '2026-11-22T10:00:00Z',
      },
      {
        id: 'aud-1',
        sequence_num: 1,
        actor: 'system-seed',
        action: 'demo_seeded',
        entity_type: 'workspace',
        entity_id: 'ai-bookkeeper',
        summary: 'Initialized sample COA, vendor rules, ledger transactions, and receipts.',
        prev_hash: '0'.repeat(64),
        entry_hash: 'a'.repeat(64),
        created_at: '2026-11-01T08:00:00Z',
      },
    ],
  };
}

async function installBookkeeperRoutes(page: Page, state: MockBookkeeperState) {
  await page.route('**/api/v1/**', async (route: Route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const method = req.method();

    const json = (body: unknown, status = 200) =>
      route.fulfill({
        status,
        contentType: 'application/json',
        body: JSON.stringify(body),
      });

    if (method === 'GET' && path === '/api/v1/health') {
      return json({
        status: 'ok',
        service: 'ai-bookkeeper',
        app_name: 'AI Bookkeeper & Tax Prep Assistant',
        version: '1.2.0',
        environment: 'e2e',
        llm_provider: 'mock',
      });
    }
    if (method === 'GET' && path === '/api/v1/dashboard/summary') {
      return json(state.summary);
    }
    if (method === 'GET' && path === '/api/v1/categorization/coa') {
      return json(state.coa);
    }
    if (method === 'GET' && path === '/api/v1/categorization/transactions') {
      return json(state.transactions);
    }
    if (method === 'POST' && path === '/api/v1/categorization/classify') {
      let processed = 0;
      state.transactions = state.transactions.map((tx) => {
        if (tx.status !== 'pending') return tx;
        processed += 1;
        return {
          ...tx,
          coa_code: tx.vendor.includes('Delta') ? '6300' : '6400',
          confidence: 0.92,
          classification_source: 'llm:mock',
          status: 'categorized',
        };
      });
      state.summary.pending_transactions = 0;
      return json({ processed_count: processed, categorized_count: processed });
    }
    if (method === 'GET' && path === '/api/v1/receipts') {
      return json(state.receipts);
    }
    if (method === 'POST' && path === '/api/v1/receipts/match') {
      let matched = 0;
      state.receipts = state.receipts.map((rec, idx) => {
        if (rec.status === 'matched') return rec;
        matched += 1;
        return {
          ...rec,
          matched_transaction_id: state.transactions[idx]?.id ?? 'tx-matched',
          match_confidence: 0.97,
          match_method: 'deterministic',
          status: 'matched',
        };
      });
      state.summary.unmatched_receipts = 0;
      return json({ matched_count: matched, unmatched_count: 0 });
    }
    if (method === 'GET' && path === '/api/v1/receipts/missing') {
      return json(state.missingReceipts);
    }
    if (method === 'GET' && path === '/api/v1/tax/1099-summary') {
      return json(state.contractors);
    }
    if (method === 'GET' && path === '/api/v1/tax/exceptions') {
      return json(state.exceptions);
    }
    if (method === 'GET' && path === '/api/v1/workpapers') {
      return json(state.workpapers);
    }
    if (method === 'POST' && path === '/api/v1/workpapers/generate') {
      const payload = (req.postDataJSON() ?? {}) as { period?: string };
      const period = payload.period || '2026-11';
      const isCleanPeriod = period === '2026-12';
      const pack: WorkpaperPack = {
        id: isCleanPeriod ? 'wp-2026-12' : 'wp-2026-11',
        period,
        status: 'draft',
        total_revenue: isCleanPeriod ? 4200 : 12500,
        total_expenses: isCleanPeriod ? 450 : 2636.74,
        net_income: isCleanPeriod ? 3750 : 9863.26,
        deductible_expenses: isCleanPeriod ? 450 : 2567.62,
        trial_balance_debits: isCleanPeriod ? 4650 : 15136.74,
        trial_balance_credits: isCleanPeriod ? 4650 : 15136.74,
        trial_balance_balanced: true,
        open_high_exceptions: isCleanPeriod ? 0 : 1,
        pack_hash: (isCleanPeriod ? 'd' : 'c').repeat(64),
        signed_off_by: null,
        signoff_notes: '',
        signed_off_at: null,
      };
      state.workpapers = [pack, ...state.workpapers.filter((item) => item.id !== pack.id)];
      return json(pack, 201);
    }
    if (method === 'POST' && path.startsWith('/api/v1/workpapers/') && path.endsWith('/signoff')) {
      const id = path.split('/')[4];
      const payload = (req.postDataJSON() ?? {}) as { reviewer?: string; notes?: string };
      const pack = state.workpapers.find((item) => item.id === id);
      if (!pack) {
        return json({ detail: `Workpaper '${id}' not found.` }, 404);
      }
      if (pack.open_high_exceptions > 0) {
        return json(
          {
            detail: `Cannot sign off '${pack.period}': ${pack.open_high_exceptions} high-severity exceptions remain unresolved.`,
          },
          409
        );
      }
      pack.status = 'signed_off';
      pack.signed_off_by = payload.reviewer || 'CPA Reviewer';
      pack.signoff_notes = payload.notes || 'Approved';
      pack.signed_off_at = '2026-12-27T18:00:00Z';
      state.summary.signed_off_workpapers += 1;
      return json(pack, 200);
    }
    if (method === 'GET' && path === '/api/v1/audit') {
      return json(state.auditLogs);
    }
    if (method === 'GET' && path === '/api/v1/audit/verify') {
      return json({
        valid: true,
        total_entries: state.auditLogs.length,
        latest_hash: state.auditLogs[0]?.entry_hash ?? null,
        broken_at_sequence: null,
      });
    }

    return json([]);
  });
}

test.describe('AI Bookkeeper E2E Workbench', () => {
  test('renders dashboard KPIs and live API health status', async ({ page }) => {
    const state = createSeedState();
    await installBookkeeperRoutes(page, state);

    await page.goto('/');

    await expect(
      page.getByRole('heading', { name: 'AI Bookkeeper & Tax Prep Assistant' })
    ).toBeVisible();
    await expect(page.getByText('API Healthy (mock)')).toBeVisible();
    await expect(page.getByText('$12,500')).toBeVisible();
    await expect(page.getByText('$2,567.62')).toBeVisible();
    await expect(page.getByText('2 txns / 2 receipts')).toBeVisible();
    await expect(page.getByText('2 contractors ≥ $600')).toBeVisible();
  });

  test('categorizes pending bank-feed transactions and auto-matches receipts', async ({ page }) => {
    const state = createSeedState();
    await installBookkeeperRoutes(page, state);

    await page.goto('/');
    await expect(page.getByText('API Healthy (mock)')).toBeVisible();

    await page.getByRole('button', { name: 'Transactions & COA' }).click();
    await expect(page.getByText('Capital Grille')).toBeVisible();
    await expect(page.getByText('Delta Air Lines')).toBeVisible();

    await page.getByRole('button', { name: 'Classify Pending' }).click();
    await expect(page.getByText('Classified 2 pending transactions.')).toBeVisible();
    await expect(page.getByText('llm:mock').first()).toBeVisible();

    await page.getByRole('button', { name: 'Receipts' }).click();
    await expect(page.getByText('Missing Receipts ≥ $75 (1)')).toBeVisible();
    await page.getByRole('button', { name: 'Run Receipt Matcher' }).click();
    await expect(page.getByText('Matched 2 receipts (0 remaining).')).toBeVisible();
    await expect(page.getByText('deterministic').first()).toBeVisible();
  });

  test('tracks 1099-NEC contractors and enforces HTTP 409 CPA HITL workpaper gate', async ({
    page,
  }) => {
    const state = createSeedState();
    await installBookkeeperRoutes(page, state);

    await page.goto('/');
    await expect(page.getByText('API Healthy (mock)')).toBeVisible();

    // Verify 1099-NEC threshold tracker & missing W-9 exception
    await page.getByRole('button', { name: 'Tax & 1099s' }).click();
    await expect(page.getByText('1099-NEC Contractor Threshold Tracker')).toBeVisible();
    await expect(page.getByText('missing_w9_tin')).toBeVisible();
    await expect(page.getByText('ready_for_1099')).toBeVisible();

    // Generate 2026-11 workpaper and confirm HITL CPA sign-off is blocked with HTTP 409
    await page.getByRole('button', { name: 'Workpapers & CPA Sign-Off' }).click();
    await page.getByRole('button', { name: 'Generate Workpaper' }).click();
    await expect(page.getByText('Period 2026-11')).toBeVisible();
    await expect(page.getByText('TB Balanced: Yes (High Exc: 1)')).toBeVisible();

    await page.getByRole('button', { name: 'CPA Sign-Off', exact: true }).click();
    await expect(
      page.getByText(
        "Cannot sign off '2026-11': 1 high-severity exceptions remain unresolved."
      )
    ).toBeVisible();

    // Generate clean period 2026-12 and confirm HITL CPA sign-off succeeds
    const periodField = page.locator('input').first();
    await periodField.fill('2026-12');
    await page.getByRole('button', { name: 'Generate Workpaper' }).click();
    await expect(page.getByText('Period 2026-12')).toBeVisible();

    await page.getByRole('button', { name: 'CPA Sign-Off', exact: true }).first().click();
    await expect(
      page.getByText('Workpaper 2026-12 signed off by CPA Reviewer.')
    ).toBeVisible();
    await expect(page.getByText('signed_off')).toBeVisible();
  });

  test('verifies immutable SHA-256 audit hash chain integrity', async ({ page }) => {
    const state = createSeedState();
    await installBookkeeperRoutes(page, state);

    await page.goto('/');
    await expect(page.getByText('API Healthy (mock)')).toBeVisible();

    await page.getByRole('button', { name: 'Audit Trail' }).click();
    await expect(page.getByText('Immutable SHA-256 Audit Trail')).toBeVisible();
    await expect(page.getByText('#2 · transaction_classified (ai-categorizer)')).toBeVisible();

    await page.getByRole('button', { name: 'Verify Hash Chain' }).click();
    await expect(
      page.getByText('SHA-256 audit chain verified across 2 entries.')
    ).toBeVisible();
    await expect(page.getByText('Chain Valid: true · Entries: 2')).toBeVisible();
  });
});
