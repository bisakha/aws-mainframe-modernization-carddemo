"""Pure-Python port of the business rules in app/cbl/CBACT04C.cbl (job INTCALC).

The rule IDs (R1..R7) and open questions (OQ1) refer to
docs/rules/interest-calc.md. Line references "Lnnn" are physical lines of
app/cbl/CBACT04C.cbl.

The function does no I/O and doesn't read the clock. Everything CBACT04C reads
from files or the system comes in as arguments, and everything it writes comes
back in the result. All money and rates are decimal.Decimal; a float anywhere
raises TypeError.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import ROUND_DOWN, Decimal, localcontext
from typing import Iterable, Mapping, Sequence

__all__ = [
    "Account",
    "AccountNotFound",
    "CategoryBalance",
    "InterestCalcAbend",
    "InterestRunResult",
    "InterestTxn",
    "ParmError",
    "RateNotFound",
    "UnconfirmedCobolBehavior",
    "XrefNotFound",
    "calculate_interest",
]

_CENT = Decimal("0.01")
_MONTHS_X_PERCENT = Decimal(1200)
_DEFAULT_GROUP = "DEFAULT"


# --------------------------------------------------------------------------
# Records (copybook layouts, only the fields the rules use)
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class CategoryBalance:
    """CVTRA01Y TRAN-CAT-BAL-RECORD."""

    acct_id: int        # TRANCAT-ACCT-ID 9(11)
    type_cd: str        # TRANCAT-TYPE-CD X(02)
    cat_cd: int         # TRANCAT-CD      9(04)
    balance: Decimal    # TRAN-CAT-BAL    S9(09)V99


@dataclass(frozen=True)
class Account:
    """CVACT01Y ACCOUNT-RECORD (fields read or changed by CBACT04C)."""

    acct_id: int                # ACCT-ID 9(11)
    group_id: str               # ACCT-GROUP-ID X(10)
    curr_bal: Decimal           # ACCT-CURR-BAL S9(10)V99
    curr_cyc_credit: Decimal    # ACCT-CURR-CYC-CREDIT S9(10)V99
    curr_cyc_debit: Decimal     # ACCT-CURR-CYC-DEBIT S9(10)V99


@dataclass(frozen=True)
class InterestTxn:
    """CVTRA05Y TRAN-RECORD as written to SYSTRAN(+1) by 1300-B-WRITE-TX."""

    tran_id: str
    type_cd: str
    cat_cd: str
    source: str
    desc: str
    amount: Decimal
    merchant_id: int
    merchant_name: str
    merchant_city: str
    merchant_zip: str
    card_num: str
    orig_ts: str
    proc_ts: str


@dataclass(frozen=True)
class InterestRunResult:
    accounts: dict[int, Account]    # full account master after the run
    updated_acct_ids: list[int]     # in the order they were rewritten
    transactions: list[InterestTxn]  # SYSTRAN(+1), in write order


# --------------------------------------------------------------------------
# Abends (CBACT04C: CALL 'CEE3ABD', code 999, L628-632)
# --------------------------------------------------------------------------
class InterestCalcAbend(Exception):
    """Base class: a condition on which CBACT04C would stop the run."""


class AccountNotFound(InterestCalcAbend):
    """R2.1: ACCTFILE read for TRANCAT-ACCT-ID did not return status 00."""


class XrefNotFound(InterestCalcAbend):
    """R2.2: XREFFILE read by account id did not find a record."""


class RateNotFound(InterestCalcAbend):
    """R4.3: neither the account group nor DEFAULT has a DISCGRP record."""


class ParmError(InterestCalcAbend):
    """R6.18: PARM-DATE must be 10 characters. CBACT04C doesn't check it;
    the port refuses rather than build malformed TRAN-IDs."""


class UnconfirmedCobolBehavior(InterestCalcAbend):
    """OQ1: CBACT04C's behavior for an account with more than one card can't
    be confirmed from the source. Raised instead of guessing."""


# --------------------------------------------------------------------------
# COBOL arithmetic helpers
# --------------------------------------------------------------------------
def _require_decimal(value: object, what: str) -> Decimal:
    if isinstance(value, float) or not isinstance(value, Decimal):
        raise TypeError(f"{what} must be decimal.Decimal, got {type(value).__name__}")
    return value


def _store(value: Decimal, int_digits: int) -> Decimal:
    """Store into PIC S9(int_digits)V99 without ROUNDED and without
    ON SIZE ERROR: drop digits past the cent (toward zero, R5.7) and drop
    high-order integer digits (R5.9)."""
    truncated = value.quantize(_CENT, rounding=ROUND_DOWN)
    limit = Decimal(10) ** int_digits
    wrapped = abs(truncated) % limit
    return wrapped if truncated >= 0 else -wrapped


def _store_s9_9v99(value: Decimal) -> Decimal:
    return _store(value, 9)


def _store_s9_10v99(value: Decimal) -> Decimal:
    return _store(value, 10)


def _db2_timestamp(now: datetime) -> str:
    """Z-GET-DB2-FORMAT-TIMESTAMP (L613-626): YYYY-MM-DD-HH.MM.SS.hh0000,
    where hh is hundredths of a second (COB-MIL) and '0000' is DB2-REST."""
    hundredths = now.microsecond // 10_000
    return f"{now:%Y-%m-%d-%H.%M.%S}.{hundredths:02d}0000"


# --------------------------------------------------------------------------
# The run
# --------------------------------------------------------------------------
def calculate_interest(
    category_balances: Iterable[CategoryBalance],
    accounts: Mapping[int, Account],
    cards_by_acct: Mapping[int, Sequence[str]],
    rates: Mapping[tuple[str, str, int], Decimal],
    parm_date: str,
    now: datetime,
    *,
    reproduce_last_account_defect: bool = True,
) -> InterestRunResult:
    """Apply CBACT04C's interest rules.

    category_balances: TCATBALF records, in the order CBACT04C would read
        them (key order). They are processed in the order given (R1.1).
    accounts: ACCTFILE keyed by account id.
    cards_by_acct: card numbers per account id, as found through the
        CARDXREF alternate index.
    rates: DISCGRP annual percentage rates keyed by (group, type, category).
        Group ids are compared without trailing spaces.
    parm_date: the 10-character JCL PARM (yyyymmddhh).
    now: the clock value used for TRAN-ORIG-TS / TRAN-PROC-TS.
    reproduce_last_account_defect: True by default, matching CBACT04C
        exactly: the last account's balance and cycle totals are not
        rewritten (finding F1 in docs/rules/interest-calc.md). Passing False
        applies the fix. That fix needs business sign-off before it is used.
    """
    if not isinstance(parm_date, str) or len(parm_date) != 10:
        raise ParmError(f"PARM-DATE must be exactly 10 characters, got {parm_date!r}")

    rate_table: dict[tuple[str, str, int], Decimal] = {}
    for (group, type_cd, cat_cd), rate in rates.items():
        rate_table[(group.rstrip(), type_cd, cat_cd)] = _require_decimal(
            rate, f"rate for {(group, type_cd, cat_cd)}"
        )

    # Working copy of ACCTFILE: a later READ sees earlier REWRITEs.
    master: dict[int, Account] = {}
    for acct_id, acct in accounts.items():
        for field in ("curr_bal", "curr_cyc_credit", "curr_cyc_debit"):
            _require_decimal(getattr(acct, field), f"account {acct_id} {field}")
        master[acct_id] = acct

    updated: list[int] = []
    txns: list[InterestTxn] = []

    current: Account | None = None   # ACCOUNT-RECORD
    card_num = ""                    # XREF-CARD-NUM
    last_acct: int | None = None     # WS-LAST-ACCT-NUM (starts as spaces)
    total_int = Decimal("0.00")      # WS-TOTAL-INT
    suffix = 0                       # WS-TRANID-SUFFIX 9(06)
    ts = _db2_timestamp(now)

    def rewrite_account() -> None:
        """1050-UPDATE-ACCOUNT (L350-370): R6.1-R6.3."""
        assert current is not None
        new = replace(
            current,
            curr_bal=_store_s9_10v99(current.curr_bal + total_int),
            curr_cyc_credit=Decimal("0.00"),
            curr_cyc_debit=Decimal("0.00"),
        )
        master[new.acct_id] = new
        updated.append(new.acct_id)

    with localcontext() as ctx:
        ctx.prec = 50  # wide enough that no intermediate result is rounded

        for rec in category_balances:
            bal = _require_decimal(rec.balance, f"balance for account {rec.acct_id}")

            # R1.3-R1.5: account change (L194-205)
            if rec.acct_id != last_acct:
                if current is not None:                 # L195-199
                    rewrite_account()
                total_int = Decimal("0.00")             # L200
                last_acct = rec.acct_id                 # L201

                # R2.1: 1100-GET-ACCT-DATA (L372-391)
                if rec.acct_id not in master:
                    raise AccountNotFound(f"ACCOUNT NOT FOUND: {rec.acct_id:011d}")
                current = master[rec.acct_id]

                # R2.2: 1110-GET-XREF-DATA (L393-413)
                cards = cards_by_acct.get(rec.acct_id) or ()
                if len(cards) == 0:
                    raise XrefNotFound(f"ACCOUNT NOT FOUND: {rec.acct_id:011d}")
                if len(cards) > 1:
                    raise UnconfirmedCobolBehavior(
                        f"account {rec.acct_id:011d} has {len(cards)} cards. "
                        "CBACT04C reads CARDXREF by a NONUNIQUEKEY alternate key "
                        "declared without WITH DUPLICATES (L38) and accepts only "
                        "status 00 (L393-411); what it does here is not confirmed. "
                        "See OQ1 in docs/rules/interest-calc.md."
                    )
                card_num = cards[0]

            assert current is not None

            # R3/R4: 1200-GET-INTEREST-RATE (L210-213, L415-460)
            key = (current.group_id.rstrip(), rec.type_cd, rec.cat_cd)
            rate = rate_table.get(key)
            if rate is None:
                rate = rate_table.get((_DEFAULT_GROUP, rec.type_cd, rec.cat_cd))
                if rate is None:
                    raise RateNotFound(
                        "ERROR READING DEFAULT DISCLOSURE GROUP: "
                        f"group {current.group_id!r} and DEFAULT have no rate for "
                        f"type {rec.type_cd!r} category {rec.cat_cd:04d}"
                    )

            # R5.1: zero rate, no interest and no transaction (L214)
            if rate == 0:
                continue

            # R5.2, R5.7, R5.9: 1300-COMPUTE-INTEREST (L464-465)
            monthly = _store_s9_9v99(bal * rate / _MONTHS_X_PERCENT)
            # R5.8: ADD WS-MONTHLY-INT TO WS-TOTAL-INT (L467)
            total_int = _store_s9_9v99(total_int + monthly)

            # R6.8-R6.16: 1300-B-WRITE-TX (L473-515)
            suffix = (suffix + 1) % 1_000_000           # R6.19
            txns.append(
                InterestTxn(
                    tran_id=f"{parm_date}{suffix:06d}",
                    type_cd="01",
                    cat_cd="0005",
                    source="System",
                    desc=f"Int. for a/c {current.acct_id:011d}",
                    amount=monthly,
                    merchant_id=0,
                    merchant_name="",
                    merchant_city="",
                    merchant_zip="",
                    card_num=card_num,
                    orig_ts=ts,
                    proc_ts=ts,
                )
            )
            # R5.6: 1400-COMPUTE-FEES is a stub (L518-520).

        # R6.7 / finding F1: CBACT04C never rewrites the last account
        # (L188, L219-220). The rewrite below is the opt-in fix.
        if current is not None and not reproduce_last_account_defect:
            rewrite_account()

    return InterestRunResult(accounts=master, updated_acct_ids=updated, transactions=txns)
