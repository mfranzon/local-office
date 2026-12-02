# OCR benchmark: LightOnOCR-2 vs MiniCPM-OCR 1.0

Both models run exactly as Local Office ships them: the bundled llama-server (llama.cpp b11960, Metal), Q8_0 weights,
the catalog's prompt and flags, and the app's own OCR path (`ingest._ocr`, one whole page per request, longest side
1540 px). Measured on an Apple M5 with 24 GB on 2 December 2026.

## Pages

30 generated A4 pages, so the exact text is known and no private documents are needed:

- **5 kinds:** invoice with table borders, invoice without borders, quarterly financial table, dense letter (about
  4,000 characters), purchase-order form.
- **2 languages:** English and Italian (Italian number format, e.g. `1.475,25`).
- **3 qualities:** clean render; office scan (slight rotation, blur, noise, JPEG 40); phone photo (rotation up to
  2.5°, uneven light, lower resolution, more blur and noise, JPEG 30).

Fonts vary (Arial, Times New Roman, Georgia, Verdana, Courier New), as do IBANs, VAT numbers, dates, amounts, emails,
phone numbers and tracking codes. A fixed seed makes the pages identical on every run.

## Metrics

- **Character error rate:** edit distance between the page text and the model's output, after removing Markdown and
  HTML markup, divided by the page length.
- **Key values exact:** share of amounts, dates, IBANs, VAT numbers, codes, emails and phone numbers that appear in
  the output character for character. These are what search, answers and the wiki rely on.
- **Table rows with the right cells:** share of table rows that come back as a row (`a | b | c`) with exactly the
  right cells.
- **Seconds per page:** after one warm-up page that loads the model.
- **Memory:** the llama-server's footprint after the run. It varies by a few hundred MB between runs.

## Results

| | LightOnOCR 2 (1B) | MiniCPM-OCR 1.0 (1.3B) |
|---|---|---|
| Character error rate (lower is better) | 0.1% | 0.8% |
| Key values exact (amounts, dates, IBANs, codes) | 99.2% | 95.5% |
| Table rows with the right cells | 99.3% | 23.0% |
| Seconds per page | 11.8 | 7.3 |
| Memory (llama-server footprint) | 2.0 GB | 1.8 GB |

**By page quality** (character error rate · key values · seconds per page)

| | LightOnOCR 2 (1B) | MiniCPM-OCR 1.0 (1.3B) |
|---|---|---|
| clean | 0.0% · 100.0% · 11.7s | 0.5% · 98.5% · 7.2s |
| scan | 0.0% · 100.0% · 11.6s | 0.6% · 99.2% · 7.2s |
| photo | 0.2% · 97.7% · 12.2s | 1.2% · 89.0% · 7.6s |

**By page kind** (character error rate · key values · seconds per page)

| | LightOnOCR 2 (1B) | MiniCPM-OCR 1.0 (1.3B) |
|---|---|---|
| invoice_borders | 0.0% · 100.0% · 9.0s | 0.4% · 98.1% · 5.1s |
| invoice_borderless | 0.1% · 99.1% · 10.0s | 1.0% · 91.9% · 5.5s |
| table_report | 0.0% · 100.0% · 14.0s | 0.8% · 100.0% · 7.0s |
| letter_dense | 0.2% · 98.4% · 19.7s | 1.1% · 91.7% · 14.9s |
| form | 0.1% · 98.5% · 6.4s | 0.4% · 95.5% · 4.1s |

**By language** (character error rate · key values · seconds per page)

| | LightOnOCR 2 (1B) | MiniCPM-OCR 1.0 (1.3B) |
|---|---|---|
| en | 0.1% · 99.5% · 11.3s | 0.2% · 97.2% · 7.1s |
| it | 0.1% · 99.0% · 12.3s | 1.3% · 93.7% · 7.6s |

## Findings

- **LightOnOCR-2 stays the default.** It is nearly exact on every kind and quality, and keeps tables as tables.
- **MiniCPM-OCR is about 1.6× faster** (7.3 s vs 11.8 s per page) and reads clean pages and scans well: 99% of key
  values on scans. It is the fast option for large batches of good-quality scans.
- **Its weak spots:** phone photos (89% of key values) and long codes: the misses are mostly IBANs, emails and phone
  numbers. It writes tables as plain lines (23% of rows kept as rows), so table structure is lost even though the
  values usually are not.
- **The prompt matters.** MiniCPM-OCR is trained on regions cropped by a layout model (PP-DocLayoutV3, which needs
  PaddlePaddle), each with a short prompt. On whole pages:

  | Prompt | Character error rate | Key values | Table rows |
  |---|---|---|---|
  | `Convert this document page to markdown. Keep tables as markdown tables. Output only the markdown, without code fences.` | 8.6% | 91.7% | 91.4% |
  | `Text Recognition:` (the official region prompt) | 11.0% | 88.7% | 14.4% |
  | `Transcribe all the text on this page exactly as written, in reading order. Do not translate, summarize or reformat.` (shipped) | 0.8% | 95.5% | 23.0% |

  Asked for Markdown tables, it turned dense letters into invented tables, with dates such as `90/04/2026` that are
  not on the page, and skipped titles. With the official region prompt it returned only the first lines of bordered
  invoices. The plain transcription prompt never invented content, so it is the one shipped.

## Reproduce

```bash
cd backend
uv run python ../scripts/bench_ocr.py --out ../bench-ocr                       # both catalog OCR models
uv run python ../scripts/bench_ocr.py --only minicpm --prompt "Text Recognition:"  # another prompt
```

Both models must be downloaded first (Settings → Models). The output folder gets the page images, every model's text,
`results.json` and `results.md`.
