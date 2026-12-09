# Business rules: interest calculation (`CBACT04C`)

This page lists the business rules in `app/cbl/CBACT04C.cbl`, the program run by
`app/jcl/INTCALC.jcl` (step `STEP15`, `PARM='2022071800'`). The job is submitted
by `scripts/run_interest_calc.sh`. Control-M schedules it monthly
(`app/scheduler/CardDemo.controlm`, folder `MONTHLY-InterestCalculation`).

Line numbers refer to the physical lines of `app/cbl/CBACT04C.cbl`, written
here as `L<n>`.

## Inputs and outputs

| DD | Dataset (`AWS.M2.CARDDEMO.`) | Copybook | Open mode | Role |
|---|---|---|---|---|
| `TCATBALF` | `TCATBALF.VSAM.KSDS` | `CVTRA01Y` | INPUT, sequential (L28–32, L236) | Drives the run: one record per account + type + category |
| `XREFFILE` / `XREFFIL1` | `CARDXREF.VSAM.KSDS` / `.AIX.PATH` | `CVACT03Y` | INPUT, random by alternate key (L34–39, L254) | Gives the card number put on each interest transaction |
| `ACCTFILE` | `ACCTDATA.VSAM.KSDS` | `CVACT01Y` | I-O, random (L41–45, L291) | Account group id; balance update |
| `DISCGRP` | `DISCGRP.VSAM.KSDS` | `CVTRA02Y` | INPUT, random (L47–51, L272) | Interest rates |
| `TRANSACT` | `SYSTRAN(+1)` (new GDG generation) | `CVTRA05Y` | OUTPUT, sequential (L53–56, L309) | One generated interest transaction per category |

`TCATBALF` is opened INPUT only. **Category balances are never changed by this
program.**

---

## R1. Processing order and grouping by account

| # | Rule | Lines |
|---|---|---|
| R1.1 | The program processes every `TCATBALF` record in key order (account id, then type, then category). | L188–191, L326 |
| R1.2 | File status `10` on the read means end of file. Any other status except `00` abends. | L327–345 |
| R1.3 | A new account starts when `TRANCAT-ACCT-ID` differs from `WS-LAST-ACCT-NUM`. Because the file is in key order, all categories of one account are contiguous. | L194 |
| R1.4 | When a new account starts, the previous account is written back first (see R6). The first account in the run has no predecessor, which `WS-FIRST-TIME` handles. | L195–199 |
| R1.5 | When a new account starts, the interest total is reset to 0, and the account record and its xref record are read. | L200–205 |
| R1.6 | Only accounts that have at least one `TCATBALF` record are touched. Accounts with no category balances get no interest and no cycle reset. | L188–222 (by construction) |

## R2. Account and card lookup

| # | Rule | Lines |
|---|---|---|
| R2.1 | The account is read from `ACCTFILE` by `TRANCAT-ACCT-ID`. If it is missing (status `23`) or any other status except `00` comes back, the program abends. A `TCATBALF` record with no matching account stops the whole run. | L202–203, L372–391 |
| R2.2 | The card is read from `XREFFILE` through the alternate key `XREF-ACCT-ID`, using the account id. If it is not found, or any status except `00` comes back, the program abends. | L204–205, L393–413 |
| R2.3 | Every interest transaction for the account uses `XREF-CARD-NUM` from the record this read returned. When an account has more than one card, which record that is isn't confirmed: see [OQ1](#oq1-account-with-more-than-one-card). | L495 |

### Accounts with more than one card: what the source confirms

| Fact | Where |
|---|---|
| `XREF-FILE` is random access with prime key `FD-XREF-CARD-NUM` and `ALTERNATE RECORD KEY IS FD-XREF-ACCT-ID`. The clause has **no `WITH DUPLICATES`**. It is the only `ALTERNATE RECORD KEY` in any program under `app/`. | L34–39 (L38) |
| The alternate index **does** allow duplicates: it is defined `KEYS(11,25) NONUNIQUEKEY`, and the reference environment's catalog lists it as `NONUNIQKEY`. | `app/jcl/XREFFILE.jcl:74–75`; `app/catlg/LISTCAT.txt:486–488` |
| `OPEN INPUT XREF-FILE` accepts only status `00`. Anything else abends. | L254–270 |
| `READ XREF-FILE … KEY IS FD-XREF-ACCT-ID`: on `INVALID KEY` it only displays a message. Then **only status `00` is accepted**, so any other status, including `02` (duplicate key), abends with code 999. | L393–413 |
| No sample data has an account with more than one card. `app/data/ASCII/cardxref.txt` and `app/data/EBCDIC/AWS.M2.CARDDEMO.CARDXREF.PS` each hold 50 records with 50 different account ids. | sample data |

What actually happens at run time for an account with two or more cards
can't be worked out from these files. It is recorded as
[OQ1](#oq1-account-with-more-than-one-card).

## R3. How the interest rate is looked up

| # | Rule | Lines |
|---|---|---|
| R3.1 | The rate key is (account group, transaction type, transaction category). The values are `ACCT-GROUP-ID` from the account record, and `TRANCAT-TYPE-CD` and `TRANCAT-CD` from the category balance record. | L210–212 |
| R3.2 | The key is read from `DISCGRP` (`DIS-GROUP-RECORD`, `CVTRA02Y`). | L213, L415–420 |
| R3.3 | The rate is `DIS-INT-RATE PIC S9(04)V99`: an **annual percentage rate**. For example, `0015.00` means 15% a year. The sample data has 15.00%, 25.00% and 0.00% (`app/data/ASCII/discgrp.txt`). | `CVTRA02Y` |
| R3.4 | The lookup happens once for every category balance record, not once per account. Different categories of the same account can have different rates. | L210–213 inside the loop |

## R4. What happens when no rate is found

| # | Rule | Lines |
|---|---|---|
| R4.1 | When the account group's key is not found (status `23`), the program logs `DISCLOSURE GROUP RECORD MISSING` / `TRY WITH DEFAULT GROUP CODE` and carries on. | L417–419, L422 |
| R4.2 | It then retries with group id `'DEFAULT'` (padded with spaces to 10 bytes), **keeping the same type and category**. | L436–438, L443–444 |
| R4.3 | If the `DEFAULT` record for that type and category is also missing, or any other status comes back, the program abends with `ERROR READING DEFAULT DISCLOSURE GROUP`. There is no further fallback and no assumed 0% rate. | L446–459 |
| R4.4 | On the first read, any status other than `00` or `23` abends. | L422–435 |
| R4.5 | An account with a blank `ACCT-GROUP-ID` looks up group `spaces`. That key normally doesn't exist, so the account falls through to `DEFAULT`. | follows from R3.1 / R4.2 |

## R5. The interest formula

| # | Rule | Lines |
|---|---|---|
| R5.1 | **A rate of zero means no interest.** If `DIS-INT-RATE = 0`, no interest is calculated and no transaction is written for that category. Groups such as `ZEROAPR` work this way. | L214 |
| R5.2 | **Monthly interest = `TRAN-CAT-BAL × DIS-INT-RATE / 1200`**. Dividing by 1200 is ÷ 12 (annual to monthly) and ÷ 100 (percent to fraction). It is simple interest for one month: no day count, no compounding inside the period. | L464–465 |
| R5.3 | The balance used is the whole category balance, `TRAN-CAT-BAL PIC S9(09)V99`. There is no minimum balance, no grace period and no check on payment status. | L465 |
| R5.4 | **Negative balances are not excluded.** A credit category balance gives negative interest, which lowers the account balance. | L465 (no sign check) |
| R5.5 | Interest for every category of an account is added up in `WS-TOTAL-INT`. | L467 |
| R5.6 | **Fees are not implemented.** `1400-COMPUTE-FEES` is a stub (`* To be implemented`). | L216, L518–520 |

### Rounding versus truncation

| # | Rule | Lines |
|---|---|---|
| R5.7 | **Truncation, not rounding.** The `COMPUTE` has no `ROUNDED` phrase, so the result is truncated to 2 decimal places, the precision of `WS-MONTHLY-INT PIC S9(09)V99` (L168). Digits after the cent are dropped, which moves the result toward zero for both positive and negative amounts. | L464–465 |
| R5.8 | Truncation happens **per category, before summing** (R5.5). The account total is the sum of truncated amounts. It isn't the truncated sum of exact amounts, so an account can lose up to just under 1 cent per category. | L464–467 |
| R5.9 | There is no `ON SIZE ERROR`. If the result needs more than 9 integer digits, the high-order digits are silently lost. That requires balance × rate > 1.2 × 10¹², for example a category balance above about 120 million at the maximum rate of 9999.99%. It can't happen at rates up to 120%, because `TRAN-CAT-BAL` itself can't go above 999,999,999.99. | L464–465 |
| R5.10 | `ADD WS-TOTAL-INT TO ACCT-CURR-BAL` (S9(9)V99 into S9(10)V99) and `MOVE WS-MONTHLY-INT TO TRAN-AMT` (S9(9)V99 to S9(9)V99) have the same scale, so they don't truncate any further. | L352, L490 |

Worked examples:

| Category balance | Rate | Exact | Stored (truncated) | If it were `ROUNDED` |
|---:|---:|---:|---:|---:|
| 1,234.56 | 15.00 | 15.432 | 15.43 | 15.43 |
| 70.00 | 25.00 | 1.458333… | **1.45** | 1.46 |
| −70.00 | 25.00 | −1.458333… | **−1.45** | −1.46 |

## R6. Fields updated

### Account master (`ACCTFILE`, `CVACT01Y`): `1050-UPDATE-ACCOUNT`

| # | Field | Change | Lines |
|---|---|---|---|
| R6.1 | `ACCT-CURR-BAL` | `+ WS-TOTAL-INT`: all categories' interest for the account | L352 |
| R6.2 | `ACCT-CURR-CYC-CREDIT` | set to 0 (new billing cycle) | L353 |
| R6.3 | `ACCT-CURR-CYC-DEBIT` | set to 0 (new billing cycle) | L354 |
| R6.4 | (record) | `REWRITE`. Any status other than `00` abends. | L356–370 |

- R6.5: The rewrite happens even when the total interest is 0, for example when
  every category has a 0% rate. The cycle credit and debit are still reset.
- R6.6: No other account field changes. The credit limits, dates, status and
  group stay the same.
- R6.7: The last account in `TCATBALF` key order is **not** rewritten, so its
  balance and cycle totals stay as they were. Its interest transactions are
  still written. This is a defect: see
  [finding F1](#f1-the-last-accounts-interest-is-never-added-to-its-balance).

### Generated transaction (`SYSTRAN(+1)`, `CVTRA05Y`): `1300-B-WRITE-TX`

One record is written for every category whose rate isn't 0 (R5.1).

| # | Field | Value | Lines |
|---|---|---|---|
| R6.8 | `TRAN-ID` X(16) | `PARM-DATE` (10 bytes from the JCL PARM) followed by `WS-TRANID-SUFFIX` 9(6), which goes up by 1 for each transaction across the whole run | L474–480 |
| R6.9 | `TRAN-TYPE-CD` | `'01'` | L482 |
| R6.10 | `TRAN-CAT-CD` 9(4) | `'05'`, stored as `0005` | L483 |
| R6.11 | `TRAN-SOURCE` | `'System'` | L484 |
| R6.12 | `TRAN-DESC` | `'Int. for a/c '` followed by the 11-digit `ACCT-ID` | L485–489 |
| R6.13 | `TRAN-AMT` | `WS-MONTHLY-INT` for this category (truncated, R5.7) | L490 |
| R6.14 | `TRAN-MERCHANT-ID` / `-NAME` / `-CITY` / `-ZIP` | 0 / spaces / spaces / spaces | L491–494 |
| R6.15 | `TRAN-CARD-NUM` | `XREF-CARD-NUM` from R2.2 | L495 |
| R6.16 | `TRAN-ORIG-TS`, `TRAN-PROC-TS` | Current system time in the form `YYYY-MM-DD-HH.MM.SS.hh0000`, where `hh` is hundredths of a second | L496–498, L613–626 |
| R6.17 | (record) | `WRITE`. Any status other than `00` abends. | L500–514 |

Notes:
- R6.18: The PARM isn't checked, and `PARM-LENGTH` (L177) is never used. The
  date in the ID comes from the JCL, not from the system clock. With a
  hard-coded PARM, each run makes the same IDs (`2022071800000001`, …).
  `COMBTRAN` later sorts these records into `TRANSACT` by `TRAN-ID`, so a rerun
  with the same PARM would produce duplicate keys.
- R6.19: The suffix is 9(6) and has no size check. A run that writes more than
  999,999 interest transactions would wrap to `000000`.
- R6.20: The interest is added to the account balance **directly** (R6.1). The
  SYSTRAN records are not run through `CBTRN02C`, so `TCATBALF` and the account
  cycle totals don't include the interest.

### Not updated

- `TCATBALF`: opened INPUT (L236). Category balances are not reset after
  interest is charged.
- `CARDXREF`, `DISCGRP`: read only.

## R7. Error handling

| # | Rule | Lines |
|---|---|---|
| R7.1 | Any OPEN, READ, REWRITE, WRITE or CLOSE status not allowed above makes the program display the status (`9910-DISPLAY-IO-STATUS`) and abend through `CALL 'CEE3ABD'` with code 999. | L628–632 |
| R7.2 | The only statuses tolerated are `10` (end of file on `TCATBALF`) and `23` (no rate for the account's group in `DISCGRP`, which triggers the `DEFAULT` retry). | L330, L422, L436 |
| R7.3 | Updates are not committed or rolled back as a unit. If the program abends partway through, the accounts already rewritten keep their changes, and SYSTRAN(+1) is deleted by `DISP=(NEW,CATLG,DELETE)` in `INTCALC.jcl`. | L356, `INTCALC.jcl` |

## Findings

### F1. The last account's interest is never added to its balance

**Status: Needs business sign-off before fixing.**

**How it happens** (line numbers in `app/cbl/CBACT04C.cbl`):

| Step | Code | Lines |
|---|---|---|
| 1 | The main loop is `PERFORM UNTIL END-OF-FILE = 'Y'`, which checks its condition **before** each pass. | L188 |
| 2 | Inside the `IF END-OF-FILE = 'N'` branch, `1000-TCATBALF-GET-NEXT` reads the next record. | L189–190 |
| 3 | When that read returns status `10` (end of file), `END-OF-FILE` is set to `'Y'`. | L326, L330–331, L339–340 |
| 4 | The inner `IF END-OF-FILE = 'N'` is now false, so the pass ends. | L191, L218 |
| 5 | The loop condition is checked again, is true, and the loop exits. The `ELSE PERFORM 1050-UPDATE-ACCOUNT` branch, the only rewrite meant for the final account, can't be reached. | L219–220, L222 |
| 6 | Otherwise `1050-UPDATE-ACCOUNT` runs only when the account id changes, which rewrites the *previous* account. | L194–196, L350–370 |

**Effect** on the last account in `TCATBALF` key order:
- `ACCT-CURR-BAL` doesn't get that account's interest (`WS-TOTAL-INT`, L352).
- `ACCT-CURR-CYC-CREDIT` and `ACCT-CURR-CYC-DEBIT` aren't reset to 0 (L353–354).
- Its interest transactions **are** written to `SYSTRAN(+1)` (L500), and
  `COMBTRAN` later merges them into `TRANSACT`. The transaction history then
  shows interest that the account balance doesn't include.
- If `TCATBALF` holds only one account, the run updates no account at all.
- An empty `TCATBALF` is unaffected: nothing is read and nothing is owed.

**Evidence.** Found by reading the code. It hasn't been run, because no COBOL
compiler is available in this environment (`cobc` isn't installed). The Python
port reproduces it by default, tested by `test_F1_default_*` in
`modernization/interest_calc/tests/test_interest_calc.py`.

**The fix if approved (not applied).** After the loop, perform
`1050-UPDATE-ACCOUNT` once when at least one `TCATBALF` record was read, and
remove the unreachable `ELSE` branch. The COBOL is unchanged. In the Python
port the fix is opt-in: `calculate_interest(..., reproduce_last_account_defect=False)`.
The default (`True`) matches CBACT04C exactly.

**Questions for sign-off.**
1. Should the fix be applied, so that every account's balance includes its
   interest?
2. Going forward only, or should past runs be corrected? Each past run left
   one account without its interest and with cycle totals that weren't reset.
3. Until then, should reconciliations treat the SYSTRAN interest for the last
   account as a known difference?

## Open questions

### OQ1. Account with more than one card

**Question.** When an account has two or more cards in `CARDXREF`, what does
CBACT04C do? The confirmed facts are in R2 above. The program reads a
`NONUNIQUEKEY` alternate index through a `SELECT` that doesn't declare
`WITH DUPLICATES` (L38), and it accepts only file status `00` (L254–270,
L400–411). How the compiler and runtime handle that mismatch decides the
result, and the program might run under z/OS Enterprise COBOL, Micro Focus or
UniKix (`samples/m2`). Possible outcomes:

- **(a)** `OPEN` fails with status `39` (the file's attributes don't match the
  program's declaration). The job would then abend at L254–270 on *every* run,
  even when each account has only one card.
- **(b)** The `READ` returns status `02` (record found, and another record with
  the same alternate key follows). The job abends at L400–411.
- **(c)** The `READ` returns status `00` with one of the records. It isn't
  confirmed which one. The order of prime keys inside a non-unique AIX entry is
  ascending after `BLDINDEX` (`XREFFILE.jcl:100`), but may follow insertion
  order for records added later through `UPGRADE`.

**How to settle it.** On the target runtime, load `CARDXREF` with an account
that has two cards. Rebuild the AIX with `BLDINDEX`, add a third card for the
same account afterwards, and run `INTCALC`. Record:
- the file status of `OPEN XREF-FILE`;
- the file status of the keyed `READ`;
- which card number appears as `TRAN-CARD-NUM` in `SYSTRAN(+1)`.

**Python port, until this is settled.**
`modernization/interest_calc/interest_calc.py` raises
`UnconfirmedCobolBehavior` for any account with more than one card, and the
message names the account. It doesn't pick a card and returns no result.
Outcome (a) isn't modelled. Tests:
`test_R2_multiple_cards_raises_unconfirmed` and
`test_R2_multiple_cards_raises_even_if_rate_zero`.
