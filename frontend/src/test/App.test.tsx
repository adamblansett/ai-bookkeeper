import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import App from '../App';

function createMockFetch() {
  return vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const jsonResp = (data: unknown) => ({
      ok: true,
      status: 200,
      json: async () => data,
    });

    if (url.endsWith('/api/v1/health')) {
      return jsonResp({
        status: 'ok',
        service: 'ai-bookkeeper',
        app_name: 'AI Bookkeeper & Tax Prep Assistant',
        version: '0.1.0',
        environment: 'test',
        llm_provider: 'mock',
      });
    }
    if (url.endsWith('/api/v1/dashboard/summary')) {
      return jsonResp({
        total_transactions: 6,
        pending_transactions: 2,
        unmatched_receipts: 2,
        total_revenue: 12500,
        total_expenses: 2636.74,
        deductible_expenses: 2567.62,
        contractors_requiring_1099: 2,
        open_exceptions: 3,
        signed_off_workpapers: 0,
      });
    }
    if (url.endsWith('/api/v1/categorization/coa')) {
      return jsonResp([
        {
          code: '6100',
          name: 'Cloud & Software Subscriptions',
          account_type: 'expense',
          deductibility_pct: 100,
          tax_line: 'Schedule C',
        },
      ]);
    }
    if (url.endsWith('/api/v1/categorization/transactions')) {
      return jsonResp([
        {
          id: 'tx-1',
          tx_date: '2026-11-03',
          period: '2026-11',
          vendor: 'Amazon Web Services',
          description: 'Production VPC hosting',
          amount: 412.5,
          tx_type: 'expense',
          coa_code: '6100',
          confidence: 0.98,
          classification_source: 'vendor_rule',
          classification_rationale: 'Matched rule',
          is_split: false,
          is_1099_contractor: false,
          contractor_tin_on_file: false,
          is_personal: false,
          status: 'categorized',
          receipt_id: null,
          splits: [],
        },
      ]);
    }
    if (url.endsWith('/api/v1/audit/verify')) {
      return jsonResp({ valid: true, total_entries: 1, latest_hash: 'abc', broken_at_sequence: null });
    }
    return jsonResp([]);
  });
}

describe('AI Bookkeeper & Tax Prep Assistant workbench', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('renders live API health, dashboard KPIs, and interactive workbench tabs', async () => {
    const mockFetch = createMockFetch();
    vi.stubGlobal('fetch', mockFetch);
    const user = userEvent.setup();

    render(<App />);

    expect(
      screen.getByRole('heading', { name: 'AI Bookkeeper & Tax Prep Assistant' })
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText(/API Healthy \(mock\)/i)).toBeInTheDocument();
    });
    expect(screen.getByText('$12,500')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Transactions & COA/i }));
    expect(await screen.findByText('Amazon Web Services')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Audit Trail/i }));
    await user.click(screen.getByRole('button', { name: /Verify Hash Chain/i }));
    expect(await screen.findByText(/SHA-256 audit chain verified/i)).toBeInTheDocument();
  });
});
