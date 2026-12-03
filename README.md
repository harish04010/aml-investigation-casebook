# AML Investigation Casebook

Transaction-monitoring rules tuned to what an investigations team can actually work, and four anti-money-laundering alerts followed from first flag to final decision. Two end in a Suspicious Activity Report, two are closed with documented reasoning. Built on IBM's synthetic AML dataset: 5,078,345 transactions, 5,177 of them laundering.

**Live:** https://aml-investigation-casebook.vercel.app · part of [Harish Gopu's portfolio](https://harish04010-portfolio.vercel.app)

The page is a guided, plain-language walk-through for readers with no banking background, with technical detail in expandable sections. Illustrations were generated for the page.

![The casebook](docs/hero.png)

## What's in it

| | |
|---|---|
| **Monitoring rules** | Five account-level rules, each named for the red flag it looks for: funnel account, rapid dispersal, pass-through, round-tripping and structuring. Every threshold is swept and scored. |
| **Tuning to capacity** | For each alert budget, every combination of thresholds is tried on September 1–5 and the one reaching the most laundering schemes is kept, then tested on September 6 onward. |
| **Below-the-line testing** | Measures what a slightly looser threshold would add, the way banks check that a threshold isn't too strict. |
| **Alert queue** | The production alerts, prioritized, with laundering schemes reached by pattern. |
| **Four case files** | Profile, timeline, counterparty flows, red flags or mitigating factors, decision, and for the two escalations a SAR narrative. IBM's label is sealed until after each decision. |

## Results

| | Tuning period (Sep 1–5) | Unseen test period (Sep 6 on) |
|---|---|---|
| Alerts (budget 600) | 576 | 518 |
| Precision | 12.3% | 16.2% |
| Laundering schemes reached | 80 of 179 (45%) | 91 of 191 (48%) |

- **Across the whole period,** the chosen rules raise 863 alerts at 14.6% precision, about ten times the 1.5% base rate. They reach 183 of the 370 schemes.
- **Round-tripping at a $5,000 minimum leg is the standout rule:** 44 alerts, 79.5% precision.
- **Below the line:** one notch looser would add 1,008 funnel alerts at 4.4% precision, and 1,130 round-trip alerts reaching only 18 more schemes. Both bands support the chosen thresholds.
- **All four case decisions match IBM's labels:** two SARs on laundering networks, two closures on legitimate businesses.

## The case files

| Case | Alert | What the evidence showed | Outcome |
|---|---|---|---|
| A | Round-tripping | Two sole proprietorships in Spain and Finland exchanged 48 ACH transfers in 14 days ($446,758), money moving both ways on 9 days. The Finnish account took cheques from one partnership, converted $1.53M to dollars and paid it to another. | SAR |
| B | Funnel account | A quiet Pittsburgh account received 15 ACH payments from 15 senders at 15 banks in five days, then converted to rupees at 23:59 and wired abroad. The smaller wire ($145,329.06) equals the deposits to within a cent. | SAR |
| C | Funnel account | The "many senders" were 18 card payments of $0.47–$720 spread over every day, with money staying in the account: a small merchant. Includes a tuning recommendation. | Closed |
| D | Round-tripping | Two partnerships trading with each other: uneven amounts both ways, regular customer receipts, and the largest payment went out *before* the money came in. | Closed |

## Things I caught and fixed

1. **Bank IDs lose leading zeros in one file.** Transactions write bank "010", the accounts file writes "10". Joining on the raw values matched almost none of the 515,088 accounts to their owners; normalizing both sides matched all of them.
2. **Account numbers aren't unique on their own.** As in IBM's reference code, an account is bank plus account number, read as text throughout.
3. **Payment type is a trap.** ACH carries 87% of the laundering but 12% of transactions. A rule on ACH would score well here and be useless at a real bank, so no rule uses payment type.
4. **The data contains no structuring.** Laundering is no more common just below $10,000 than above it. The structuring rule is kept and shown to catch nothing, and the page explains why a bank would still keep it on.
5. **A few hubs sit in many schemes.** Eleven accounts each appear in 15 or more of the 370 schemes. That inflates "schemes reached", so the page says so, and the hubs became Case A.
6. **A testing bug that looked like overfitting.** Scoring the test period by each account's *first* alert date hid hubs that kept firing later, and coverage fell from about 45% to 13–19%. Counting every alert date restored it to 42–51%.
7. **A date sort in the narrative.** "September 14" sorted before "September 9" as text, so one SAR first said the transfers ended on the 9th. Dates are now compared as dates.

## Run it

```bash
pip install -r requirements.txt
# download from Kaggle into data/raw/: HI-Small_Trans.csv (gzip it to HI-Small_Trans.csv.gz), HI-Small_Patterns.txt, HI-Small_accounts.csv
python -m aml.build        # loads into DuckDB, tunes, builds the case files, writes site/data.json (about 3 minutes)
pytest -q                  # 7 tests; run on a small handmade dataset in IBM's file formats
python -m http.server -d site
```

The raw data isn't in this repository: the transactions file is over GitHub's 100 MB limit. The live page runs from the committed `site/data.json`.

## Limits

- **The data is synthetic.** Real labeled laundering data isn't public, because SARs are confidential by law. IBM's generator is the closest standard ([Altman et al., NeurIPS 2023](https://arxiv.org/abs/2306.16424)).
- **The case files are training exercises.** Entities are fictional, the SAR narratives aren't real filings, and the cases were chosen from the queue to show a range of outcomes.
- **No customer due diligence data.** A real investigation would also use KYC records, expected activity and adverse-media checks.

## Data and license

Code: MIT. Data: [IBM Transactions for Anti Money Laundering](https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml), © IBM, CDLA-Sharing-1.0. The transaction excerpts inside `site/data.json` come from that data and stay under CDLA-Sharing-1.0. File parsing follows IBM's [Multi-GNN](https://github.com/IBM/Multi-GNN) reference code.
