"""Tests for interest_calc, one or more per rule in docs/rules/interest-calc.md.

Rate table values mirror app/data/ASCII/discgrp.txt (15.00 / 25.00 / 0.00).
"""

import inspect
from datetime import datetime
from decimal import Decimal as D

import pytest

from interest_calc import (
    Account,
    AccountNotFound,
    CategoryBalance,
    InterestCalcAbend,
    ParmError,
    RateNotFound,
    UnconfirmedCobolBehavior,
    XrefNotFound,
    calculate_interest,
)

PARM = "2022071800"
NOW = datetime(2022, 7, 18, 23, 5, 9, 123456)
GROUP_A = "A000000000"

RATES = {
    (GROUP_A, "01", 1): D("15.00"),
    (GROUP_A, "01", 2): D("25.00"),
    (GROUP_A, "02", 1): D("0.00"),
    ("DEFAULT", "01", 1): D("15.00"),
    ("DEFAULT", "01", 2): D("25.00"),
    ("DEFAULT", "01", 3): D("25.00"),
    ("DEFAULT", "02", 1): D("0.00"),
    ("ZEROAPR", "01", 1): D("0.00"),
    ("ZEROAPR", "01", 2): D("0.00"),
}


def acct(acct_id, group=GROUP_A, bal="1000.00", credit="300.00", debit="-50.00"):
    return Account(acct_id, group, D(bal), D(credit), D(debit))


def cb(acct_id, type_cd, cat_cd, bal):
    return CategoryBalance(acct_id, type_cd, cat_cd, D(bal))


def cards_for(*acct_ids):
    return {a: [f"{a:016d}"] for a in acct_ids}


def run(balances, accounts, cards=None, rates=RATES, **kw):
    accounts = {a.acct_id: a for a in accounts}
    cards = cards if cards is not None else cards_for(*accounts)
    return calculate_interest(balances, accounts, cards, rates, PARM, NOW, **kw)


def run_fixed(balances, accounts, **kw):
    """Opt in to the F1 fix so the last (often the only) account is rewritten.
    Used by tests of the R6.1-R6.3 update arithmetic."""
    return run(balances, accounts, reproduce_last_account_defect=False, **kw)


def one_amount(bal, rate):
    """Run a single category at a given rate and return the interest amount."""
    rates = {(GROUP_A, "01", 1): D(rate)}
    result = run([cb(1, "01", 1, bal)], [acct(1)], rates=rates)
    assert len(result.transactions) == 1
    return result.transactions[0].amount


# ---------------------------------------------------------------- R3 / R4
def test_R3_1_uses_account_group_rate():
    rates = dict(RATES)
    rates[(GROUP_A, "01", 3)] = D("12.00")      # group 12 %, DEFAULT 25 %
    r = run([cb(1, "01", 3, "1200.00")], [acct(1)], rates=rates)
    assert r.transactions[0].amount == D("12.00")


def test_R3_1_group_id_trailing_spaces_ignored():
    r = run([cb(1, "01", 1, "1200.00")], [acct(1, group="A000000000")],
            rates={("A000000000 ", "01", 1): D("15.00")})
    assert r.transactions[0].amount == D("15.00")


def test_R3_4_rate_looked_up_per_category():
    r = run([cb(1, "01", 1, "1200.00"), cb(1, "01", 2, "1200.00")], [acct(1)])
    assert [t.amount for t in r.transactions] == [D("15.00"), D("25.00")]


def test_R4_2_missing_group_falls_back_to_default():
    # GROUP_A has no (01, 3); DEFAULT has 25 %
    r = run([cb(1, "01", 3, "1200.00")], [acct(1)])
    assert r.transactions[0].amount == D("25.00")


def test_R4_2_unknown_group_uses_default():
    r = run([cb(1, "01", 1, "1200.00")], [acct(1, group="NOSUCHGRP")])
    assert r.transactions[0].amount == D("15.00")


def test_R4_2_fallback_keeps_type_and_category():
    rates = {("DEFAULT", "01", 1): D("15.00")}  # DEFAULT only for 01/0001
    with pytest.raises(RateNotFound):
        run([cb(1, "01", 2, "100.00")], [acct(1, group="NOSUCHGRP")], rates=rates)


def test_R4_3_missing_default_raises_RateNotFound():
    with pytest.raises(RateNotFound):
        run([cb(1, "09", 9, "100.00")], [acct(1)])


def test_R4_5_blank_group_uses_default():
    r = run([cb(1, "01", 2, "1200.00")], [acct(1, group="          ")])
    assert r.transactions[0].amount == D("25.00")


def test_R4_group_rate_zero_does_not_fall_back():
    # GROUP_A (02, 1) exists with 0 %: found, so no DEFAULT lookup, no interest.
    r = run([cb(1, "02", 1, "1000.00")], [acct(1)])
    assert r.transactions == []


# ---------------------------------------------------------------- R5
def test_R5_2_basic_formula():
    assert one_amount("1234.56", "15.00") == D("15.43")


def test_R5_1_zero_rate_no_txn_but_account_rewritten_and_cycles_zeroed():
    r = run_fixed([cb(1, "01", 1, "500.00")], [acct(1, group="ZEROAPR")])
    assert r.transactions == []
    a = r.accounts[1]
    assert a.curr_bal == D("1000.00")
    assert a.curr_cyc_credit == 0 and a.curr_cyc_debit == 0
    assert r.updated_acct_ids == [1]


def test_R5_4_negative_balance_gives_negative_interest():
    r = run_fixed([cb(1, "01", 1, "-1200.00")], [acct(1)])
    assert r.transactions[0].amount == D("-15.00")
    assert r.accounts[1].curr_bal == D("985.00")


@pytest.mark.parametrize(
    "bal, rate, expected",
    [
        ("70.00", "25.00", "1.45"),      # exact 1.458333..., ROUNDED would be 1.46
        ("-70.00", "25.00", "-1.45"),    # toward zero, not floor (-1.46)
        ("0.01", "15.00", "0.00"),       # truncates to zero, txn still written
        ("0.07", "25.00", "0.00"),       # 0.001458...
        ("120.00", "10.00", "1.00"),     # exact, nothing to drop
        ("1234.56", "15.00", "15.43"),   # 15.432
        ("999.99", "0.01", "0.00"),      # smallest nonzero rate
        ("-0.01", "15.00", "0.00"),      # negative tiny -> 0.00, not -0.01
    ],
)
def test_R5_7_truncation_toward_zero(bal, rate, expected):
    amount = one_amount(bal, rate)
    assert amount == D(expected)
    assert amount.as_tuple().exponent == -2


def test_R5_7_zero_amount_txn_still_written_when_rate_nonzero():
    r = run([cb(1, "01", 1, "0.01")], [acct(1)])
    assert len(r.transactions) == 1
    assert r.transactions[0].amount == D("0.00")


def test_R5_8_truncate_per_category_then_sum():
    r = run_fixed([cb(1, "01", 2, "70.00"), cb(1, "01", 3, "70.00")], [acct(1)])
    assert [t.amount for t in r.transactions] == [D("1.45"), D("1.45")]
    # sum of truncated = 2.90; truncating the exact sum would give 2.91
    assert r.accounts[1].curr_bal == D("1002.90")


def test_R5_9_size_overflow_drops_high_order_digits():
    # 999,999,999.99 * 9999.99 / 1200 = 8,333,324,999.9166...
    # S9(9)V99 keeps 333,324,999.91
    assert one_amount("999999999.99", "9999.99") == D("333324999.91")


def test_R5_9_negative_overflow_keeps_sign():
    assert one_amount("-999999999.99", "9999.99") == D("-333324999.91")


def test_R5_9_account_balance_overflow_wraps_at_10_digits():
    r = run_fixed([cb(1, "01", 1, "1200.00")], [acct(1, bal="9999999999.00")])
    # 9,999,999,999.00 + 15.00 = 10,000,000,014.00 -> S9(10)V99 keeps 14.00
    assert r.accounts[1].curr_bal == D("14.00")


@pytest.mark.parametrize("where", ["balance", "rate", "account"])
def test_decimal_only_rejects_float(where):
    balances = [CategoryBalance(1, "01", 1, 100.0 if where == "balance" else D("100"))]
    rates = {(GROUP_A, "01", 1): 15.0 if where == "rate" else D("15")}
    a = Account(1, GROUP_A, 1000.0 if where == "account" else D("1000"), D(0), D(0))
    with pytest.raises(TypeError):
        calculate_interest(balances, {1: a}, cards_for(1), rates, PARM, NOW)


# ---------------------------------------------------------------- R1 / R6
def test_R1_R6_multiple_accounts_and_categories():
    balances = [
        cb(1, "01", 1, "1200.00"),   # 15.00
        cb(1, "01", 2, "1200.00"),   # 25.00
        cb(2, "01", 1, "2400.00"),   # 30.00
    ]
    r = run_fixed(balances, [acct(1), acct(2, bal="50.00")])
    assert r.accounts[1].curr_bal == D("1040.00")
    assert r.accounts[2].curr_bal == D("80.00")
    for a in (1, 2):
        assert r.accounts[a].curr_cyc_credit == 0
        assert r.accounts[a].curr_cyc_debit == 0
    assert r.updated_acct_ids == [1, 2]


def test_R6_6_other_account_fields_unchanged():
    before = acct(1, group="ZEROAPR")
    r = run([cb(1, "01", 1, "100.00")], [before])
    assert r.accounts[1].group_id == before.group_id
    assert r.accounts[1].acct_id == before.acct_id


def test_R1_6_account_without_category_balance_untouched():
    untouched = acct(9, bal="7.00")
    r = run([cb(1, "01", 1, "1200.00")], [acct(1), untouched])
    assert r.accounts[9] == untouched
    assert 9 not in r.updated_acct_ids


def test_R1_empty_input_changes_nothing():
    a = acct(1)
    r = run([], [a])
    assert r.accounts == {1: a} and r.updated_acct_ids == [] and r.transactions == []


def test_R1_noncontiguous_account_is_rewritten_twice_on_updated_record():
    # Out-of-order input: COBOL would re-read the account and see its own rewrite.
    balances = [cb(1, "01", 1, "1200.00"), cb(2, "01", 1, "1200.00"),
                cb(1, "01", 1, "1200.00")]
    r = run_fixed(balances, [acct(1), acct(2)])
    assert r.updated_acct_ids == [1, 2, 1]
    assert r.accounts[1].curr_bal == D("1030.00")


def test_inputs_not_mutated():
    accounts = {1: acct(1)}
    original = dict(accounts)
    calculate_interest([cb(1, "01", 1, "1200.00")], accounts, cards_for(1), RATES, PARM, NOW)
    assert accounts == original


# ---------------------------------------------------------------- F1 / R6.7
def test_F1_default_is_true():
    param = inspect.signature(calculate_interest).parameters["reproduce_last_account_defect"]
    assert param.default is True


def test_F1_default_reproduces_cobol_last_account_not_rewritten():
    a2 = acct(2)
    r = run([cb(1, "01", 1, "1200.00"), cb(2, "01", 1, "1200.00")], [acct(1), a2])
    a1 = r.accounts[1]
    assert a1.curr_bal == D("1015.00")
    assert a1.curr_cyc_credit == 0 and a1.curr_cyc_debit == 0
    assert r.accounts[2] == a2                       # balance and cycle totals unchanged
    assert r.updated_acct_ids == [1]
    assert [t.desc[-11:] for t in r.transactions] == ["00000000001", "00000000002"]


def test_F1_default_single_account_run_updates_nothing():
    a1 = acct(1)
    r = run([cb(1, "01", 1, "1200.00"), cb(1, "01", 2, "1200.00")], [a1])
    assert r.accounts[1] == a1
    assert r.updated_acct_ids == []
    assert [t.amount for t in r.transactions] == [D("15.00"), D("25.00")]


def test_F1_default_noncontiguous_last_record_account_not_rewritten_again():
    balances = [cb(1, "01", 1, "1200.00"), cb(2, "01", 1, "1200.00"),
                cb(1, "01", 1, "1200.00")]
    r = run(balances, [acct(1), acct(2)])
    assert r.updated_acct_ids == [1, 2]
    assert r.accounts[1].curr_bal == D("1015.00")    # second pass never rewritten
    assert len(r.transactions) == 3


def test_F1_fix_opt_in_rewrites_last_account():
    r = run([cb(1, "01", 1, "1200.00"), cb(2, "01", 1, "1200.00")], [acct(1), acct(2)],
            reproduce_last_account_defect=False)
    assert r.updated_acct_ids == [1, 2]
    assert r.accounts[2].curr_bal == D("1015.00")
    assert r.accounts[2].curr_cyc_credit == 0 and r.accounts[2].curr_cyc_debit == 0


def test_R6_8_to_R6_16_transaction_fields():
    r = run([cb(1, "01", 1, "1200.00")], [acct(1)], cards={1: ["4111222233334444"]})
    t = r.transactions[0]
    assert t.tran_id == "2022071800000001" and len(t.tran_id) == 16
    assert t.type_cd == "01"
    assert t.cat_cd == "0005"
    assert t.source == "System"
    assert t.desc == "Int. for a/c 00000000001"
    assert t.amount == D("15.00")
    assert (t.merchant_id, t.merchant_name, t.merchant_city, t.merchant_zip) == (0, "", "", "")
    assert t.card_num == "4111222233334444"
    assert t.orig_ts == t.proc_ts == "2022-07-18-23.05.09.120000"


def test_R6_8_suffix_runs_across_accounts():
    r = run([cb(1, "01", 1, "1.00"), cb(1, "02", 1, "1.00"), cb(2, "01", 1, "1.00")],
            [acct(1), acct(2)])
    # the zero-rate category (02/1) writes nothing and takes no suffix
    assert [t.tran_id[-6:] for t in r.transactions] == ["000001", "000002"]


def test_R6_19_suffix_wraps_after_999999():
    n = 1_000_001
    balances = (cb(1, "01", 1, "1.00") for _ in range(n))
    r = run(balances, [acct(1)])
    assert r.transactions[999_998].tran_id.endswith("999999")
    assert r.transactions[999_999].tran_id.endswith("000000")
    assert r.transactions[1_000_000].tran_id.endswith("000001")


@pytest.mark.parametrize("parm", ["", "20220718", "20220718001", None])
def test_R6_18_parm_must_be_10_chars(parm):
    with pytest.raises(ParmError):
        calculate_interest([], {}, {}, RATES, parm, NOW)


# ---------------------------------------------------------------- R2 / OQ1
def test_R2_1_account_not_found():
    with pytest.raises(AccountNotFound):
        run([cb(5, "01", 1, "1.00")], [acct(1)])


def test_R2_2_missing_xref_raises_XrefNotFound():
    with pytest.raises(XrefNotFound):
        run([cb(1, "01", 1, "1.00")], [acct(1)], cards={})


def test_R2_2_empty_card_list_raises_XrefNotFound():
    with pytest.raises(XrefNotFound):
        run([cb(1, "01", 1, "1.00")], [acct(1)], cards={1: []})


def test_R2_3_single_card_used():
    r = run([cb(1, "01", 1, "1200.00")], [acct(1)], cards={1: ["5500000000000004"]})
    assert r.transactions[0].card_num == "5500000000000004"


def test_R2_multiple_cards_raises_unconfirmed():
    with pytest.raises(UnconfirmedCobolBehavior) as exc:
        run([cb(1, "01", 1, "1200.00")], [acct(1)],
            cards={1: ["4111111111111111", "4222222222222222"]})
    assert "00000000001" in str(exc.value)
    assert "OQ1" in str(exc.value)


def test_R2_multiple_cards_raises_even_if_rate_zero():
    # The xref read happens on the account change (L204-205), before the rate lookup.
    with pytest.raises(UnconfirmedCobolBehavior):
        run([cb(1, "01", 1, "1200.00")], [acct(1, group="ZEROAPR")],
            cards={1: ["4111111111111111", "4222222222222222"]})


def test_R7_all_abends_share_base_class():
    for exc in (AccountNotFound, XrefNotFound, RateNotFound, ParmError,
                UnconfirmedCobolBehavior):
        assert issubclass(exc, InterestCalcAbend)
