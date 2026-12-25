# OrderMind | MVP dataset

This is a fictional corrugated-box plant in Casablanca. The planning snapshot is 7 March 2027 at 08:00, local simulation time (fixed UTC+00). All amounts are MAD excluding tax. The 100 requests arrive together for a total of 1,608,000 boxes. There are no real orders, customers or live quotes.

Extract the archive and open **index.html** in a browser to find the source files. All paths are relative to this directory. The dataset follows [Data MVP](https://app.notion.com/p/Data-MVP-43c208a607db80a1bdafce52cdda53a4).

## Choose an input

| Folder | Contents | Starting point |
|---|---|---|
| 01_postgresql | 23 CSV tables in 7 subject folders and a self-contained import | catalog.csv, data_dictionary.csv, load.sql |
| 02_rag | 12 customer contracts, 4 general policies and 8 product specifications | manifest.csv, then the original PDF or TXT |
| 03_requests | 40 email messages, 30 purchase order PDFs and 30 JSON requests | manifest.csv |
| 04_external | 58 supplier offers and 1,428 carrier quotes using 170 shared daily pools | API.md |
| 00_checks | Extraction answers, test results and file hashes | validation.json |

## Use PostgreSQL

Run from this directory against a database where you can create a fresh schema named `ordermind`. The transactional import includes the data and constraints. Loading the CSVs again would duplicate the data. An existing schema causes the import to stop without overwriting it.

```sh
psql -X -v ON_ERROR_STOP=1 -d YOUR_DATABASE -f 01_postgresql/load.sql
psql -X -v ON_ERROR_STOP=1 -d YOUR_DATABASE -f 01_postgresql/examples.sql
```

Use `SET search_path TO ordermind, public;` in new sessions or qualify table names. The four views show free stock, net firm receipts, usable machine slots and order context. CSVs use commas, UTF-8, ISO dates, decimal points, true/false and empty fields for SQL NULL. Keep identifiers as text.

If pgvector is available, run `01_postgresql/optional_pgvector.sql` once after the main import. It creates an empty embedding table keyed by passage and model. Choose an embedding model and dimension when you index. The 116 passages in `02_rag/passages.jsonl` and the SQL table `document_chunks` contain the same text. Use one copy. Join by document_id to recover source, version, effective date and scope. Combine heading, clause and text when embedding.

## Evaluate the batch

1. For an extraction test, read only the files in the three source folders under `03_requests`. Use the manifest for routing. Keep `00_checks`, `pending_orders`, the file index, and pre-extracted contract terms out of extraction prompts. Use `00_checks/expected_extractions.jsonl` only for scoring. Each line separates the literal extraction from subsequent history resolution.
2. For an optimizer test, start with `pending_orders` after enrichment. The 20 repeat requests refer to the latest delivered order. Six ambiguous designs, four unspecified ceilings and four unclear freight terms need clarification. A blank price is unknown. The independent factory proposal starts at the negotiated price plus a synthetic freight allowance for inclusive orders. Use carrier quotes to cost actual freight. Field names map from delivery_city to destination and transport_included to shipping_included.
3. Read `contract_constraints` for the 12 validated contracts or re-extract them from their source passages. The other 38 customers use the general policies. Split thresholds use strict greater-than. Zero allows any positive size with consent. A null threshold with permission false prohibits splitting. P1 ranks highest. The contractual tier takes precedence.
4. Protect existing work. There are 70 orders ready to ship, 20 queued with reserved inputs, 50 already printed and 60 already cut. Work in progress has drawn its materials. The 150 bin reservations cover 70 finished quantities and 80 raw input lines. The 220 remaining operations already occupy the calendar. Existing outbound freight is separate from spot capacity.
5. Use stock and procurement pools once for the entire batch. Each of the 30 finished items and 20 materials has two bins. Safety stock is already stored per bin. Only confirmed and in-transit purchases, net of locked replenishment, count on arrival. Supplier offers are extra quantities. Apply the 2% yield loss once to the uncovered good units and round up to whole starts.
6. Plant dates run from 8 to 21 March inclusive, with transport departures through 24 March. A missing production date supplies no assumed capacity. Times are half-open. Machine rates are starts per hour. Book both setup and run time. Operation alternatives are mutually exclusive. All booked work and maintenance are fixed. See POL-PRD and POL-LOG for overtime, appointments and next-day pickup.
7. Compute new allocations, decisions, margins and alternative dates at runtime. They are intentionally absent from the inputs. The preloaded schedule and reservations belong only to confirmed orders. The tests check consistency and stress cases. They do not certify that every new order can be fulfilled.

## Useful test cases

| Case | What to check |
|---|---|
| CMD001 | Original email has no product code. H00100 resolves it to BOX001. “Before 15 March” makes 14 March the last delivery day. The 50,000 units fill 100 pallets. |
| CMD002 and CMD003 | Both request 14,000 BOX007 boxes. Contract P1 competes with account P3. They share 250 free boxes and 14,300 P07 sheets including firm receipts. The pair needs 28,317 starts after free stock and yield loss. |
| CMD004 and CMD005 | Early delivery in two cities draws on the same P03 material and cutting time. The Agadir order has a strict no-delay contract. |
| CMD006 | The buyer ceiling of MAD 7.92 is below even the standard sheet cost of MAD 11.50. |
| CMD007 | The 3,000 requested BOX005 units fit in the opening free stock of 22,000. Check the pallet count and receiving window before committing. |
| CMD008 | The buyer wants 38,000 heavy cartons on the first pickup day. There are only 250 unreserved BOX017 units above safety stock. |
| CMD015, CMD018, CMD021 | The design, freight basis and price ceiling respectively need clarification. |

## Verification

The import was tested on PostgreSQL 16.2. Each CSV value was compared with its typed database value. The optional pgvector schema was tested separately. Calendar continuity, routing, setup times, reservations, all 100 requests and all 116 passages were checked. See `00_checks/validation.json` for counts. Run `python 00_checks/verify_files.py` to verify the original files after extraction.

