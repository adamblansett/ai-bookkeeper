from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.categorization.models import ChartOfAccount, LedgerTransaction, VendorRule
from app.core.audit import record_audit_event
from app.core.config import Settings
from app.receipts.models import Receipt

COA_SEED = [
    ("1000", "Operating Cash", "asset", 0.0, "Balance Sheet"),
    ("3100", "Owner Draw / Personal", "equity", 0.0, "Non-Deductible"),
    ("4000", "Consulting & SaaS Revenue", "revenue", 0.0, "Gross Receipts"),
    ("6100", "Cloud & Software Subscriptions", "expense", 100.0, "Schedule C - Office/Software"),
    ("6200", "Contractors & Prof. Services", "expense", 100.0, "Schedule C - Contract Labor"),
    ("6300", "Business Travel & Lodging", "expense", 100.0, "Schedule C - Travel"),
    ("6400", "Business Meals (50%)", "expense", 50.0, "Schedule C - Meals"),
    ("6500", "Office Supplies & Hardware", "expense", 100.0, "Schedule C - Supplies"),
    ("6900", "General Operating Expense", "expense", 100.0, "Schedule C - Other"),
]


async def seed_demo_data(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """Idempotently populate Chart of Accounts, vendor rules, ledger lines, and receipts."""
    async with session_factory() as db:
        coa_count = (
            await db.execute(select(func.count()).select_from(ChartOfAccount))
        ).scalar_one()
        if coa_count == 0:
            for code, name, acc_type, pct, tax_line in COA_SEED:
                db.add(
                    ChartOfAccount(
                        code=code,
                        name=name,
                        account_type=acc_type,
                        deductibility_pct=pct,
                        tax_line=tax_line,
                    )
                )
            await db.flush()

        tx_count = (
            await db.execute(select(func.count()).select_from(LedgerTransaction))
        ).scalar_one()
        if tx_count > 0:
            await db.commit()
            return

        rules = [
            VendorRule(
                vendor_pattern="Amazon Web Services",
                coa_code="6100",
                confidence=0.98,
                is_1099_eligible=False,
            ),
            VendorRule(
                vendor_pattern="Figma",
                coa_code="6100",
                confidence=0.97,
                is_1099_eligible=False,
            ),
            VendorRule(
                vendor_pattern="Apex Bookkeeping Advisory",
                coa_code="6200",
                confidence=0.96,
                is_1099_eligible=True,
            ),
            VendorRule(
                vendor_pattern="Delta Air Lines",
                coa_code="6300",
                confidence=0.95,
                is_1099_eligible=False,
            ),
        ]
        db.add_all(rules)

        receipt_aws = Receipt(
            vendor="Amazon Web Services",
            receipt_date="2026-11-03",
            subtotal=412.50,
            tax_amount=0.0,
            total_amount=412.50,
            raw_ocr_text="Vendor: Amazon Web Services\nDate: 2026-11-03\nTotal: $412.50",
            status="unmatched",
        )
        receipt_meal = Receipt(
            vendor="Capital Grille",
            receipt_date="2026-11-12",
            subtotal=128.00,
            tax_amount=10.24,
            total_amount=138.24,
            raw_ocr_text="Vendor: Capital Grille\nDate: 2026-11-12\nTax: $10.24\nTotal: $138.24",
            status="unmatched",
        )
        db.add_all([receipt_aws, receipt_meal])

        transactions = [
            LedgerTransaction(
                tx_date="2026-11-01",
                period="2026-11",
                vendor="Stripe Payout",
                description="Monthly SaaS & consulting client settlement",
                amount=12500.00,
                tx_type="income",
                coa_code="4000",
                confidence=0.99,
                classification_source="vendor_rule",
                classification_rationale="Operating client settlement.",
                status="categorized",
            ),
            LedgerTransaction(
                tx_date="2026-11-03",
                period="2026-11",
                vendor="Amazon Web Services",
                description="Production VPC & PostgreSQL hosting",
                amount=412.50,
                tx_type="expense",
                coa_code="6100",
                confidence=0.98,
                classification_source="vendor_rule",
                classification_rationale="Matched rule 'Amazon Web Services'.",
                status="categorized",
            ),
            LedgerTransaction(
                tx_date="2026-11-08",
                period="2026-11",
                vendor="Apex Bookkeeping Advisory",
                description="Q4 fractional accounting contractor retainer",
                amount=850.00,
                tx_type="expense",
                coa_code="6200",
                confidence=0.96,
                classification_source="vendor_rule",
                classification_rationale="Matched contractor rule.",
                is_1099_contractor=True,
                contractor_tin_on_file=True,
                status="categorized",
            ),
            LedgerTransaction(
                tx_date="2026-11-12",
                period="2026-11",
                vendor="Capital Grille",
                description="Client onboarding dinner meeting",
                amount=138.24,
                tx_type="expense",
                coa_code=None,
                confidence=0.0,
                classification_source="unclassified",
                status="pending",
            ),
            LedgerTransaction(
                tx_date="2026-11-18",
                period="2026-11",
                vendor="Jordan Dev Studio",
                description="Freelance frontend UI sprint contractor",
                amount=750.00,
                tx_type="expense",
                coa_code="6200",
                confidence=0.90,
                classification_source="manual",
                classification_rationale="Contractor payout requiring W-9 verification.",
                is_1099_contractor=True,
                contractor_tin_on_file=False,
                status="categorized",
            ),
            LedgerTransaction(
                tx_date="2026-11-21",
                period="2026-11",
                vendor="Delta Air Lines",
                description="Client workshop round-trip airfare",
                amount=486.00,
                tx_type="expense",
                coa_code=None,
                confidence=0.0,
                classification_source="unclassified",
                status="pending",
            ),
        ]
        db.add_all(transactions)
        await db.flush()

        await record_audit_event(
            db,
            actor="system-seed",
            action="demo_seeded",
            entity_type="workspace",
            entity_id=settings.app_slug,
            summary="Initialized sample COA, vendor rules, ledger transactions, and receipts.",
        )
        await db.commit()
