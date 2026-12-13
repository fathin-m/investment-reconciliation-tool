# Investment Transaction Reconciliation Tool

A small Python + pandas tool that checks whether a bank's own records of
investment transactions agree with the statement it receives from the
custodian, the party that actually holds and settles the securities.

Every difference (a **break**) is found, classified, given a priority and a
suggested next step, so an operations team knows what to fix first.

## The business problem

When a client buys or sells shares or funds, the transaction is recorded
twice: once in the bank's own books and once by the custodian. Both records
should be identical. When they are not, the client's position or cash can be
wrong, a trade can fail to settle, and the bank may break regulations.

Checking this by hand in Excel is slow and error-prone. Analysts need a quick,
repeatable answer to three questions:

1. Which transactions do not match?
2. Why don't they match?
3. Which ones are most urgent?

## User stories

### Story 1: Find missing transactions

> **As an** operations analyst,
> **I want** to see which transactions exist in only one of the two sources,
> **so that** no client trade is lost or booked without a real trade behind it.

**Acceptance criteria**

- **Given** a transaction in our records that is not on the custodian
  statement, **when** I run the reconciliation, **then** it is reported as
  `MISSING_AT_CUSTODIAN` with its full amount at risk.
- **Given** a transaction on the custodian statement that is not in our
  records, **when** I run the reconciliation, **then** it is reported as
  `MISSING_INTERNALLY`.
- **Given** the same transaction ID twice in one source, **when** I run the
  reconciliation, **then** it is reported once as `DUPLICATE` and the other
  fields are still compared once.

### Story 2: Find differences in matched transactions

> **As an** operations analyst,
> **I want** to see exactly which field differs for transactions that exist
> on both sides,
> **so that** I can investigate the cause instead of the whole transaction.

**Acceptance criteria**

- **Given** a matched transaction with a different quantity, price,
  settlement date, trade date, account, ISIN, side or currency, **when** I run
  the reconciliation, **then** the break shows the field, our value and the
  custodian's value.
- **Given** a quantity or price difference, **when** the net amount differs
  as a result, **then** only the cause (quantity or price) is reported, not a
  separate amount break.
- **Given** the custodian uses different column names, `B`/`S` codes and
  `DD-MM-YYYY` dates, **when** the files are loaded, **then** these are
  converted, and they never cause a break on their own.

### Story 3: Ignore small rounding differences

> **As an** operations analyst,
> **I want** to set a tolerance for differences in the net amount,
> **so that** I don't waste time on cent-level rounding.

**Acceptance criteria**

- **Given** a tolerance of 0.01 (the default), **when** a net amount differs
  by 0.01 or less, **then** the transaction counts as matched.
- **Given** a difference larger than the tolerance, **when** quantity and
  price agree, **then** it is reported as `AMOUNT_MISMATCH`.
- **Given** I pass `--tolerance`, **when** I run the tool, **then** that value
  is used and shown in the summary.

### Story 4: Get a prioritised report

> **As a** team lead in transaction processing,
> **I want** a report sorted by urgency with a suggested next step for every
> break,
> **so that** the team can start on the highest risks first.

**Acceptance criteria**

- **Given** breaks are found, **when** the report is written, **then** it is
  sorted HIGH, MEDIUM, LOW, and every row has a priority and a suggested
  action.
- **Given** any run, **when** it finishes, **then** a summary shows the number
  of matched transactions, breaks per type and the amount at risk per currency.
- **Given** any run, **then** the full list is saved as `reports/breaks.csv` so
  it can be opened in Excel.

The acceptance criteria are checked by automated tests in
[`test_reconcile.py`](test_reconcile.py), grouped per story.

## Break types

| Break type                 | Priority | Meaning                                         |
|----------------------------|----------|-------------------------------------------------|
| `MISSING_AT_CUSTODIAN`     | HIGH     | We booked it, the custodian has no record       |
| `MISSING_INTERNALLY`       | HIGH     | The custodian has it, we have no record         |
| `DUPLICATE`                | HIGH     | Same transaction ID appears twice in one source |
| `QUANTITY_MISMATCH`        | HIGH     | Number of units differs                         |
| `STATIC_DATA_MISMATCH`     | HIGH     | Account, ISIN, buy/sell or currency differs     |
| `PRICE_MISMATCH`           | MEDIUM   | Execution price differs                         |
| `AMOUNT_MISMATCH`          | MEDIUM   | Quantity and price agree, net amount does not   |
| `SETTLEMENT_DATE_MISMATCH` | MEDIUM   | Securities settle on a different day            |
| `TRADE_DATE_MISMATCH`      | LOW      | Booking date differs                            |

## How it works

1. **Load:** read both CSV files and map the custodian's columns, codes and
   date format to our own.
2. **Duplicates:** flag repeated transaction IDs, then keep one of each.
3. **Match:** an outer join (`pandas.merge`, `indicator=True`) on
   `transaction_id` splits the data into "both sides", "only ours" and "only
   the custodian's".
4. **Compare:** for matched transactions, compare every field. Amounts use the
   tolerance.
5. **Classify and report:** give each break a type, priority and suggested
   action, then write `reports/breaks.csv` and `reports/summary.txt`.

## Run it

Requires Python 3.10+ and pandas.

```bash
pip install -r requirements.txt
python reconcile.py
```

Options:

```bash
python reconcile.py --internal my_records.csv --custodian statement.csv \
                    --output reports --tolerance 0.05
```

Run the tests:

```bash
python -m unittest -v
```

## Example output

With the sample data in [`data/`](data), which has six problems built in:

```
INVESTMENT TRANSACTION RECONCILIATION
========================================
Internal records       : 18
Custodian records      : 19
Unique transactions    : 19
Fully matched          : 13
With one or more breaks: 6
Amount tolerance       : 0.01

Breaks by priority and type:
  HIGH    DUPLICATE                  1
  HIGH    MISSING_AT_CUSTODIAN       1
  HIGH    MISSING_INTERNALLY         1
  HIGH    QUANTITY_MISMATCH          1
  MEDIUM  PRICE_MISMATCH             1
  MEDIUM  SETTLEMENT_DATE_MISMATCH   1

Amount at risk (absolute differences):
  EUR 5,832.00
```

First rows of `reports/breaks.csv`:

| transaction_id | break_type           | priority | field    | internal_value | custodian_value | amount_difference |
|----------------|----------------------|----------|----------|----------------|-----------------|-------------------|
| T1004          | QUANTITY_MISMATCH    | HIGH     | quantity | 50             | 40              | -984.00           |
| T1012          | MISSING_AT_CUSTODIAN | HIGH     |          | 1857           |                 | 1857.00           |
| T1015          | DUPLICATE            | HIGH     | transaction_id |          | T1015           | 1986.00           |

Transaction T1016 differs by only €0.01, so it is correctly treated as matched.

## Project structure

```
investment-reconciliation/
├── data/
│   ├── internal_transactions.csv   # the bank's own records
│   └── custodian_statement.csv     # statement from the custodian
├── reports/                        # created when you run the tool
├── reconcile.py                    # the reconciliation logic
├── test_reconcile.py               # one test per acceptance criterion
└── requirements.txt
```

## Possible next steps

- Match on more than one key (for example ISIN + account + trade date) when
  the custodian has no shared transaction ID.
- Keep a history of breaks so the team can see how long each one stays open.
- Convert amounts to EUR so the total risk is in one currency.

The sample data is fictional. The ISINs belong to real, publicly traded
instruments to keep the data realistic.
