# CardDemo Transaction Flow

This diagram follows a credit card transaction from start to finish. It shows the three ways a transaction can start (a card authorization over MQ, an online CICS screen, or the daily batch file) and how it ends up in the posted balance, statement and report. Each program is labeled with the copybooks it uses, and each file with its record layout. Copybooks were traced from `COPY` statements; file wiring from `app/csd/CARDDEMO.CSD` and the batch JCL.

Programs are rectangles, VSAM/IMS/Db2 files are cylinders, and queues are double-bordered boxes. The step numbers show the order of the nightly batch run.

```mermaid
flowchart LR
  %% ---------- Sources ----------
  subgraph SRC["Transaction sources"]
    POS["Merchant / POS<br/>external, not in repo"]
    USR["CICS user<br/>3270 terminal"]
    DALY[("DALYTRAN.PS<br/>daily settled txns<br/>CVTRA06Y")]
  end

  %% ---------- Shared VSAM masters ----------
  subgraph MST["VSAM master files"]
    XREF[("CARDXREF KSDS + CXACAIX<br/>card to cust/acct<br/>CVACT03Y")]
    ACCT[("ACCTDATA KSDS<br/>balance, limit, cycle fields<br/>CVACT01Y")]
    CUST[("CUSTDATA KSDS<br/>CVCUS01Y")]
    TRAN[("TRANSACT KSDS<br/>posted transactions<br/>CVTRA05Y")]
    TCAT[("TCATBALF KSDS<br/>balance per acct/type/cat<br/>CVTRA01Y")]
    DISC[("DISCGRP KSDS<br/>interest rates<br/>CVTRA02Y")]
    TTYP[("TRANTYPE / TRANCATG<br/>CVTRA03Y / CVTRA04Y")]
  end

  %% ---------- Optional authorization module ----------
  subgraph AUTH["Authorization - optional IMS / Db2 / MQ module"]
    MQREQ[["MQ request queue"]]
    PAUA["COPAUA0C - tran CP00<br/>CCPAURQY CCPAURLY CCPAUERY<br/>CIPAUSMY CIPAUDTY"]
    MQRPY[["MQ reply queue"]]
    IMS[("IMS DBPAUTP0<br/>pending auth summary + detail")]
    PAUS["COPAUS0C / COPAUS1C / COPAUS2C<br/>CPVS summary, CPVD detail"]
    FRD[("Db2 AUTHFRDS<br/>fraud cases")]
    PURGE["CBPAUP0C - job CBPAUP0J<br/>purge expired auths"]
  end

  %% ---------- Online CICS ----------
  subgraph ONL["Online CICS - commarea COCOM01Y"]
    TRN02["COTRN02C - CT02 add txn<br/>CVTRA05Y CVACT03Y CVACT01Y<br/>calls CSUTLDTC"]
    BIL["COBIL00C - CB00 bill pay<br/>CVACT01Y CVACT03Y CVTRA05Y"]
    TRN00["COTRN00C / COTRN01C<br/>CT00 list, CT01 view<br/>CVTRA05Y"]
    RPT["CORPT00C - CR00 report request"]
    JOBS[["TD queue JOBS<br/>internal reader"]]
  end

  %% ---------- Nightly batch ----------
  subgraph BAT["Nightly batch"]
    POST["Step 1 - CBTRN02C - job POSTTRAN<br/>validate + post<br/>CVTRA06Y CVACT03Y CVACT01Y<br/>CVTRA01Y CVTRA05Y"]
    REJ[("DALYREJS GDG<br/>reject codes 100-103")]
    INT["Step 2 - CBACT04C - job INTCALC<br/>interest calc<br/>CVTRA01Y CVTRA02Y CVACT01Y<br/>CVACT03Y CVTRA05Y"]
    SYST[("SYSTRAN GDG<br/>interest txns type 01 cat 05")]
    BKP[("TRANSACT.BKUP GDG<br/>job TRANBKP")]
    COMB["Step 3 - SORT - job COMBTRAN<br/>merge by TRAN-ID, reload"]
    STMT["Step 4 - CBSTM03A + CBSTM03B<br/>job CREASTMT<br/>COSTM01 CUSTREC CVACT01Y CVACT03Y"]
    STMO[("STATEMNT.PS + STATEMNT.HTML")]
    RPTB["CBTRN03C - proc TRANREPT<br/>CVTRA05Y CVTRA07Y CVACT03Y<br/>CVTRA03Y CVTRA04Y"]
    REPT[("TRANREPT GDG<br/>transaction report")]
  end

  %% ---------- Authorization path ----------
  POS -->|"auth request"| MQREQ
  MQREQ -->|"MQ trigger"| PAUA
  PAUA -->|"read"| XREF
  PAUA -->|"read"| ACCT
  PAUA -->|"read"| CUST
  PAUA -->|"insert / update"| IMS
  PAUA -->|"approve / decline"| MQRPY
  MQRPY --> POS
  USR --> PAUS
  PAUS -->|"read / update"| IMS
  PAUS -->|"mark fraud"| FRD
  PURGE -->|"delete expired"| IMS
  POS -.->|"settled txns supplied externally<br/>no program in repo builds this file"| DALY

  %% ---------- Online path ----------
  USR --> TRN02
  TRN02 -->|"resolve acct and card"| XREF
  TRN02 -->|"WRITE, next id = last + 1<br/>balance NOT updated"| TRAN
  USR --> BIL
  BIL -->|"read"| XREF
  BIL -->|"REWRITE balance to 0"| ACCT
  BIL -->|"WRITE payment type 02"| TRAN
  USR --> TRN00
  TRN00 -->|"browse"| TRAN
  USR --> RPT
  RPT -->|"JCL card images"| JOBS
  JOBS -->|"submits"| RPTB

  %% ---------- Batch path ----------
  DALY --> POST
  POST -->|"card lookup"| XREF
  POST -->|"limit + expiry check,<br/>REWRITE balance + cycle"| ACCT
  POST -->|"upsert category balance"| TCAT
  POST -->|"WRITE posted txn"| TRAN
  POST -->|"rejected txns"| REJ

  TCAT --> INT
  DISC -->|"rate by group, else DEFAULT"| INT
  XREF --> INT
  INT -->|"add interest,<br/>reset cycle fields"| ACCT
  INT --> SYST

  TRAN -->|"REPRO backup"| BKP
  BKP --> COMB
  SYST --> COMB
  COMB -->|"reload"| TRAN

  TRAN -->|"sort by card into TRXFL"| STMT
  XREF --> STMT
  ACCT --> STMT
  CUST --> STMT
  STMT --> STMO

  TRAN -->|"filter by date range"| RPTB
  TTYP --> RPTB
  XREF --> RPTB
  RPTB --> REPT
```

## Things to know when reading it

- **Authorizations never become postings.** `COPAUA0C` stores approved authorizations only in IMS. No program turns them into `DALYTRAN.PS` records; that file is uploaded seed data. In a real issuer, a clearing/settlement step would connect the two (the dotted line).
- **Only batch posting keeps balances consistent.** `COTRN02C` writes to `TRANSACT` without touching the account. `COBIL00C` updates `ACCT-CURR-BAL` but not the cycle fields. Only `CBTRN02C` updates the balance, the cycle fields and `TCATBALF` together.
- **The over-limit check in `CBTRN02C` uses cycle activity, not the balance.** `app/cbl/CBTRN02C.cbl:403-413` checks `cycle credit - cycle debit + amount` against the limit, and `CBACT04C` resets those cycle fields to zero after interest. Refunds and payments are stored as negatives in cycle debit, so they raise the computed figure instead of lowering it.
- **`COMBTRAN` rebuilds `TRANSACT`** from the backup plus the interest transactions. Anything written to `TRANSACT` between `TRANBKP` and `COMBTRAN` would be lost; `CLOSEFIL` prevents this in the normal run by taking the files away from CICS first.
