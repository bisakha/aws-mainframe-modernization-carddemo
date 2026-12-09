# interest_calc: Python port of CBACT04C

This is a pure-Python version of the interest rules in `app/cbl/CBACT04C.cbl`
(job `INTCALC`), as documented in
[`docs/rules/interest-calc.md`](../../docs/rules/interest-calc.md). It uses
only the standard library. All money and rates are `decimal.Decimal`, and
passing a `float` raises `TypeError`.

```python
from interest_calc import calculate_interest
result = calculate_interest(category_balances, accounts, cards_by_acct,
                            rates, parm_date="2022071800", now=datetime.now())
```

The function does no I/O. It never changes its inputs and returns
`InterestRunResult(accounts, updated_acct_ids, transactions)`. Where CBACT04C
would abend, the function raises a subclass of `InterestCalcAbend` instead.

## Run the tests

```
python3 -m pip install pytest
python3 -m pytest modernization/interest_calc -v
```

## Where the port differs from CBACT04C

| Topic | Behavior |
|---|---|
| R6.7: last account not rewritten | Reproduced by default, matching CBACT04C (finding F1, which needs business sign-off before fixing). Pass `reproduce_last_account_defect=False` to apply the fix. |
| R6.18: PARM not validated | The port raises `ParmError` unless `parm_date` is exactly 10 characters. |
| R7.3: partial updates on abend | The port raises before returning anything, so a failed run has no partial state. |
| R6.14: merchant name, city and zip | Returned as `""`, where COBOL writes spaces. |
| OQ1: account with more than one card | `UnconfirmedCobolBehavior` until the open question is settled. |

## Rule → test map

| Rule | Tests |
|---|---|
| R1 grouping | `test_R1_R6_multiple_accounts_and_categories`, `test_R1_6_*`, `test_R1_empty_input_*`, `test_R1_noncontiguous_*` |
| R2 account/card lookup | `test_R2_1_*`, `test_R2_2_*`, `test_R2_3_*` |
| OQ1 several cards | `test_R2_multiple_cards_raises_unconfirmed`, `test_R2_multiple_cards_raises_even_if_rate_zero` |
| R3 rate lookup | `test_R3_1_*`, `test_R3_4_*`, `test_R4_group_rate_zero_does_not_fall_back` |
| R4 DEFAULT fallback | `test_R4_2_*`, `test_R4_3_*`, `test_R4_5_*` |
| R5 formula | `test_R5_1_*`, `test_R5_2_*`, `test_R5_4_*` |
| R5.7–R5.10 truncation and overflow | `test_R5_7_*`, `test_R5_8_*`, `test_R5_9_*`, `test_decimal_only_rejects_float` |
| R6 fields updated | `test_R6_6_*`, `test_R6_8_*`, `test_R6_19_*`, `test_R6_18_*` |
| R6.7 / F1 last-account defect | `test_F1_*` (default reproduces it; `test_F1_fix_opt_in_*` covers the fix) |
| R7 abends | `test_R7_all_abends_share_base_class` |
