# CLAUDE.md

This file gives Claude Code (claude.ai/code) guidance for working in this repository.

## What this is

CardDemo is AWS's sample **mainframe credit-card application**. It exists to exercise migration and modernization tooling, so it mixes coding styles on purpose. Don't "normalize" style differences between programs unless someone asks. It is source only: nothing here builds or runs locally. Programs are uploaded to a z/OS (or Micro Focus / UniKix) environment, compiled there and run under CICS or as JCL batch.

- Language: Enterprise COBOL, plus two HLASM utilities (`app/asm`: `MVSWAIT` timer, `COBDATFT` date formatting)
- Online: CICS with BMS maps (pseudo-conversational)
- Data: VSAM KSDS with alternate indexes. Optional modules add Db2, IMS DB and MQ.
- Batch: JCL and PROCs. Scheduler definitions are in `app/scheduler` (CA-7 and Control-M).
- Default HLQ in all JCL, CSD and docs: `AWS.M2.CARDDEMO.*`. Load library: `AWS.M2.CARDDEMO.LOADLIB`.

## Repository layout

```
app/
  cbl/        COBOL programs (CO* = CICS online, CB* = batch, CS* = utilities)
  cpy/        Copybooks: record layouts (CV*), commarea/common (CO*, CS*)
  bms/        BMS mapset source        cpy-bms/  generated symbolic maps (one per mapset)
  jcl/        Batch jobs               proc/     REPROC (IDCAMS REPRO), TRANREPT (report proc)
  csd/        CARDDEMO.CSD: CICS resource definitions (group CARDDEMO)
  asm/ maclib/  Assembler programs and macros
  ctl/ catlg/ Control cards; LISTCAT of the reference environment
  data/ASCII  Readable sample data      data/EBCDIC  Binary sample datasets (upload in BINARY mode)
  scheduler/  CardDemo.ca7, CardDemo.controlm
  app-authorization-ims-db2-mq/  Optional: card authorizations (MQ -> CICS -> IMS + Db2)
  app-transaction-type-db2/      Optional: transaction type maintenance in Db2
  app-vsam-mq/                   Optional: MQ inquiry of date/account (CODATE01, COACCT01)
samples/jcl, samples/proc   Compile JCL/PROCs (BATCMP, CICCMP, BMSCMP, CICDBCMP, IMSMQCMP; BUILD*.prc)
samples/m2                  Prebuilt runtime bundles for AWS M2 (Micro Focus, UniKix)
scripts/                    Helpers that FTP JCL to a remote JES over an SSH tunnel (localhost:2121)
diagrams/                   Screen shots, flow diagrams, data model (CARDDEMO-DataModel.drawio)
docs/                       Developer docs (transaction-flow.md: end-to-end Mermaid diagram)
```

Each optional module has the same subfolder layout (cbl, cpy, bms, csd, jcl, ddl/dcl, ims) and its own README. The base app runs without them. Main-menu option 11 and admin-menu options 5 and 6 only work when the matching module is installed.

## Conventions

- **Naming.** The program `XXXXXXXC` is driven by mapset `XXXXXXX` (e.g. `COACTVWC` ↔ `COACTVW.bms` ↔ `cpy-bms/COACTVW.CPY`). Transaction IDs are 4 characters (`CC00`, `CAVW`, …). See the README inventory table.
- **Source format.** Fixed 80-column records: sequence area in columns 1–6, indicator in column 7, code in columns 8–72. Keep edits inside those columns and don't introduce tabs. File extensions mix case (`.cbl`/`.CBL`, `.jcl`/`.JCL`, `.cpy`/`.CPY`). Match the case already used when you reference a file.
- **Copybooks are the schema.** Record layouts in `cpy/CV*.cpy` are shared by the online programs, batch programs and the fixed-length sample data. If you change a layout, every program that copies it, the record length in the JCL/IDCAMS `DEFINE`s and the sample data all have to change with it.
- **File status.** Batch programs check the file status after every I/O and abend through `CALL 'CEE3ABD'` (paragraph `9999-ABEND-PROGRAM`). Online programs check `RESP`/`RESP2`.
- **Local syntax check (optional).** With GnuCOBOL installed: `cobc -fsyntax-only -I app/cpy --std=ibm app/cbl/<PGM>.cbl`. Programs that contain `EXEC CICS`/`EXEC SQL` need the real precompilers, so they won't check cleanly this way.

## Data files (VSAM)

| CICS file | Dataset (`AWS.M2.CARDDEMO.`) | Key | Copybook | LRECL | Contents |
|---|---|---|---|---|---|
| `USRSEC`   | `USRSEC.VSAM.KSDS`   | user id X(8) | `CSUSR01Y` | 80 | Sign-on users: password, type `A`dmin/`U`ser |
| `ACCTDAT`  | `ACCTDATA.VSAM.KSDS` | `ACCT-ID` 9(11) | `CVACT01Y` | 300 | Account: balance, credit limits, cycle credit/debit, group id |
| `CARDDAT`  | `CARDDATA.VSAM.KSDS` | `CARD-NUM` X(16) | `CVACT02Y` | 150 | Card: account id, CVV, name, expiry, status |
| `CARDAIX`  | `CARDDATA.VSAM.AIX.PATH` | `CARD-ACCT-ID` | | | Cards by account |
| `CUSTDAT`  | `CUSTDATA.VSAM.KSDS` | `CUST-ID` 9(9) | `CVCUS01Y` | 500 | Customer: name, address, SSN, FICO |
| `CCXREF`   | `CARDXREF.VSAM.KSDS` | `XREF-CARD-NUM` | `CVACT03Y` | 50 | Card → customer + account cross-reference |
| `CXACAIX`  | `CARDXREF.VSAM.AIX.PATH` | `XREF-ACCT-ID` | | | Account → card |
| `TRANSACT` | `TRANSACT.VSAM.KSDS` | `TRAN-ID` X(16) | `CVTRA05Y` | 350 | Posted transactions (AIX on processed timestamp, built by `TRANIDX`) |
| (batch) | `TCATBALF.VSAM.KSDS` | acct + type + category | `CVTRA01Y` | 50 | Balance per account per transaction category |
| (batch) | `DISCGRP.VSAM.KSDS`  | group + type + category | `CVTRA02Y` | 50 | Disclosure groups: interest rate (falls back to group `DEFAULT`) |
| (batch) | `TRANTYPE.VSAM.KSDS` / `TRANCATG.VSAM.KSDS` | type / type+cat | `CVTRA03Y` / `CVTRA04Y` | 60 | Reference descriptions |
| (input) | `DALYTRAN.PS` (sequential) | | `CVTRA06Y` | 350 | Daily transactions waiting to be posted |

The entity model: **Customer 1—n Account 1—n Card**, joined through `CARDXREF` (card → cust + acct). Transactions are keyed by card number. Load jobs (`ACCTFILE`, `CARDFILE`, `CUSTFILE`, `XREFFILE`, `TRANFILE`, `DISCGRP`, `TCATBALF`, `TRANCATG`, `TRANTYPE`, `DUSRSECJ`) run IDCAMS DELETE/DEFINE/REPRO from the `*.PS` flat files. GDGs (`DEFGDGB`, `DEFGDGD`) hold the backup, system-transaction, reject and report generations.

## Online architecture (CICS)

- **Commarea.** Every program passes `CARDDEMO-COMMAREA` (`cpy/COCOM01Y.cpy`): from/to tran and program, user id and type, a context flag (`CDEMO-PGM-ENTER`/`REENTER`), and the selected customer, account and card, plus the last map. Programs often append their own working area after it.
- **Pseudo-conversational pattern.** If `EIBCALEN = 0`, the program does a first-time setup. Otherwise it copies the commarea, sends the map on first entry, and on re-entry `RECEIVE MAP`, evaluates `EIBAID` (Enter / PF3 back / PF7–PF8 page), and finishes with `EXEC CICS RETURN TRANSID(...) COMMAREA(...)`.
- **Navigation.** Navigation uses `EXEC CICS XCTL`. PF3 returns to `CDEMO-FROM-PROGRAM`.
  - `COSGN00C` (CC00) reads `USRSEC` and XCTLs to `COADM01C` (admin) or `COMEN01C` (user).
  - `COMEN01C` builds the menu from the `cpy/COMEN02Y.cpy` table (option no., name, program, user type). `COADM01C` uses `cpy/COADM02Y.cpy`. To add a menu option, edit the table and the count.
- **Main programs.**
  - Account: `COACTVWC` view (xref AIX → account → customer). `COACTUPC` update (account and customer, with heavy field validation).
  - Card: `COCRDLIC` list (browses `CARDDAT`/`CARDAIX`, filters by account for non-admin users). `COCRDSLC` view. `COCRDUPC` update.
  - Transactions: `COTRN00C` list (browses `TRANSACT`). `COTRN01C` view. `COTRN02C` add.
  - `COBIL00C`: bill payment.
  - `CORPT00C`: report request. It writes JCL card images to TD queue `JOBS` (internal reader), which submits PROC `TRANREPT`.
  - Users: `COUSR00C`–`COUSR03C` list, add, update and delete `USRSEC` (admin).
  - `CSUTLDTC`: date validation via `CEEDAYS`. Called by `COTRN02C` and `CORPT00C`.

## How transactions flow

For a Mermaid diagram of the whole flow, with the programs, copybooks and files at each step, see [docs/transaction-flow.md](docs/transaction-flow.md).

**1. Online add (`COTRN02C`, CT02).** The user enters an account id or card number. The program resolves the other one through `CXACAIX`/`CCXREF` and validates the fields and dates. It then gets the next id: `STARTBR TRANSACT` at `HIGH-VALUES`, `READPREV`, and adds 1. It `WRITE`s straight to `TRANSACT`. **Account balances are not updated.**

**2. Bill payment (`COBIL00C`, CB00).** The program reads `ACCTDAT` by account (through `CXACAIX` for the card). On confirmation it writes a `TRANSACT` record (type `02`, category `2`, amount = full current balance, id = last id + 1) and `REWRITE`s the account with the balance reduced to zero. This is the only online path that changes a balance.

**3. Nightly batch posting** (order taken from `scripts/run_full_batch.sh` and the README):

```
CLOSEFIL   take VSAM files away from CICS (CEMT via SDSF/IEFBR14)
ACCTFILE…  (optional) refresh masters from the *.PS seed data
TRANBKP    REPRO TRANSACT → TRANSACT.BKUP(+1); redefine empty TRANSACT
POSTTRAN   CBTRN02C: DALYTRAN.PS → TRANSACT, ACCTDATA, TCATBALF; rejects → DALYREJS(+1)
INTCALC    CBACT04C PARM=yyyymmddhh: interest per TCATBAL using DISCGRP → SYSTRAN(+1)
TRANBKP    backup again
COMBTRAN   SORT TRANSACT.BKUP(0) + SYSTRAN(0) by TRAN-ID → reload TRANSACT
CREASTMT   CBSTM03A/CBSTM03B: statements (STATEMNT.PS text + STATEMNT.HTML)
TRANIDX    rebuild AIX on TRANSACT
OPENFIL    return files to CICS
```

- **`CBTRN02C` (posting).** For each daily record it checks four things. It looks up the card in `XREFFILE` (reason 100 *invalid card*), then reads the account (101 *account not found*). It computes `cyc_credit − cyc_debit + amt` and rejects if that is greater than `ACCT-CREDIT-LIMIT` (102 *overlimit*). It rejects if the account expiry date is before the transaction's original date (103). A rejected record is written to `DALYREJS` with an 80-byte reason trailer, and the job ends with RC=4. A valid record is posted:
  - It upserts `TCATBALF` for (acct, type, cat) by adding the amount.
  - It adds the amount to `ACCT-CURR-BAL`, and to `ACCT-CURR-CYC-CREDIT` if the amount is ≥ 0, otherwise to `ACCT-CURR-CYC-DEBIT`.
  - It writes the `TRANSACT` record with `TRAN-PROC-TS` set to the current Db2-format timestamp.
- **`CBACT04C` (interest).** It walks `TCATBALF` in order. For each category balance it looks up the rate in `DISCGRP` by the account's group id, falling back to `DEFAULT`. Monthly interest is `bal × rate / 1200`. It writes a system transaction (type `01`, cat `05`, id = PARM date + suffix) to `SYSTRAN`. When the account id changes, it adds the accumulated interest to the account balance and resets the cycle credit and debit. `1400-COMPUTE-FEES` is a stub ("To be implemented").
- **Reports.** `TRANREPT` (proc, or submitted from CICS by `CORPT00C`) backs up `TRANSACT`, sorts and filters by date range into `TRANSACT.DALY(+1)`, then runs `CBTRN03C`. That program enriches each line from `CARDXREF`, `TRANTYPE` and `TRANCATG` and prints with page, account and grand totals to `TRANREPT(+1)`.
- **Statements.** `CBSTM03A` drives the run and `CALL`s the subroutine `CBSTM03B` for all file I/O, passing an operation code. It produces text and HTML statements per card/account.

## Other batch programs

- `CBACT01C`, `CBACT02C`, `CBACT03C`, `CBCUS01C`: dump account, card, xref and customer files (`READ*` JCL). `CBACT01C` also writes array/OCCURS and VB-record variants and calls `COBDATFT`.
- `CBTRN01C`: an early prototype of daily-transaction validation (reads `DALYTRAN`, looks up the xref and account). It doesn't post.
- `CBEXPORT` / `CBIMPORT` (`CBEXPORT.jcl`, `CBIMPORT.jcl`, `cpy/CVEXPORT.cpy`): a "branch migration" example. `CBEXPORT` writes all entities into one multi-record-type export file, and `CBIMPORT` splits it back into separate files with validation.
- `COBSWAIT` (`WAITSTEP`): calls `MVSWAIT` to sleep for a set time.
- Utility JCL: `ESDSRRDS`, `FTPJCL`, `TXT2PDF1`, `INTRDRJ1`/`INTRDRJ2`, `PRTCATBL`, `REPTFILE`, `DALYREJS`, `DEFCUST`, `CBADMCDJ` (CSD build).

## Optional modules (brief)

- **Authorizations (`app-authorization-ims-db2-mq`).** `COPAUA0C` (CP00) is MQ-triggered. It reads the account, customer and card through the VSAM xref, applies approve/decline rules, replies on MQ, and stores the result in the IMS `DBPAUTP0` database (pending summary → detail segments). `COPAUS0C` (CPVS) shows the summary and `COPAUS1C` (CPVD) the details. Marking a record as fraud inserts a row into Db2 `AUTHFRDS` (through `COPAUS2C`). `CBPAUP0C` (`CBPAUP0J`) is a batch IMS BMP that purges expired authorizations.
- **Transaction types (`app-transaction-type-db2`).** Db2 tables `TRANSACTION_TYPE` and `TRANSACTION_TYPE_CATEGORY`. `COTRTLIC` (CTLI) lists them with cursors and can update or delete. `COTRTUPC` (CTTU) adds or edits. `COBTUPDT` (`MNTTRDB2`) does batch maintenance. `TRANEXTR` unloads the tables back to `TRANTYPE.PS`/`TRANCATG.PS` so the VSAM reference files stay in sync.
- **VSAM-MQ (`app-vsam-mq`).** `CODATE01` (CDRD) returns the system date and `COACCT01` (CDRA) returns account details. Both use the MQ request/reply pattern.

## Gotchas

- The README's online/batch inventory tables and the setup job order are authoritative. Keep them updated when you add programs or jobs. Also update `csd/*.csd` and `app/scheduler/*` when a new transaction or job is added.
- Sign-on for testing: `ADMIN001` / `PASSWORD` (admin), `USER0001` / `PASSWORD` (user). Passwords are stored in plain text in `USRSEC` by design.
- `ACCT-EXPIRAION-DATE` and `CARD-EXPIRAION-DATE` are misspelled in the copybooks. Keep the spelling, because programs reference those names.
- The EBCDIC files contain packed/zoned numerics. Always move them in binary mode, and don't edit them as text. The ASCII copies are for reading only.
- `scripts/*.sh` assume an FTP tunnel to a specific remote host on `localhost:2121` and submit JCL with `quote site filetype=JES`. They aren't general-purpose.
