# Evals

These check whether a change of model, prompt or provider makes scans better or worse. Each run calls the configured model and costs money. Before spending anything, the CLI prints an estimate and asks you to confirm.

```bash
npm run eval -- check                 # validate the cases and show the estimate; spends nothing
npm run eval -- run                   # every suite
npm run eval -- run identify --limit 5
npm run eval -- run --compare evals/results/<earlier>.json
npm run eval -- compare <before>.json <after>.json
```

The CLI reads the same `BHAU_LLM_*` settings the API uses. To try another model, set `BHAU_VISION_MODEL` and `BHAU_TEXT_MODEL` for that run.

## The suites

| Suite | Input | Passes when |
|---|---|---|
| `identify` | a photo or quotation | brand and model match the label. A case marked `unsure` passes only if the model hedged (confidence below 0.6, or nothing named). |
| `extract` | the same inputs, after OCR and fusion | every labelled field of the search query matches. An `unsure` case must also make the scan ask before searching. |
| `verdict` | a saved price table | it cites only listings in the table, every price it states is in the table, and it shows no field names or listing ids. |

`identify` and `extract` use the same model call. Running both costs no more than running either.

## Adding photos and quotations

1. Put the file in `identify/files/`. JPEG, PNG, HEIC and PDF all work.
2. Add a case to `identify/cases.json`:

```json
{
  "id": "dell-vostro-quote",
  "file": "files/dell-vostro-quote.pdf",
  "expect": {
    "brand": "Dell",
    "model": "Vostro 15 3520",
    "category": "laptop",
    "storage": "512GB",
    "ram": "16GB",
    "cpu": "i5"
  },
  "notes": "Kathmandu shop quotation, text-layer PDF"
}
```

Only the fields you write are scored. Write `null` when the answer should be empty, for example `"model": null` for a phone photographed from the back with no model number visible. Matching ignores case, spaces and punctuation.

For a photo that doesn't show enough to identify the product (blurred, cropped, a plain box), add `"unsure": true` and leave `expect` empty. The right answer there is for the model to say it isn't sure.

A good set mixes clear product photos, labels and boxes, text-layer and scanned quotations, and a few deliberately unclear photos.

Before committing a quotation, cover phone, PAN and invoice numbers. The files are committed so that runs can be compared over time.

Scans keep their original uploads, so real ones can be turned into cases:

```bash
npm run eval -- export-inputs --limit 30
```

This copies each kept original into `identify/files/` and drafts its labels from what the scan concluded. The drafts are the scan's own answers, so correct each one, mark unclear photos `"unsure": true`, and delete the note once checked.

## Adding price tables

Verdict cases come from completed scans in your local database:

```bash
npm run infra:up
npm run eval -- export-verdicts --limit 15
```

Each case is the scan's saved query and listings. The eval rebuilds the table with today's matching and statistics code. Scans already exported are skipped.

## Results

Each run writes `results/<provider>-<model>-<time>.json`. The file holds the score per suite and per check, what each case got and why it failed, the token count, the real cost, and p50/p95 latency. Commit the results you want to compare against later.

Eval calls are traced and logged like any other model call. They are not added to the Usage page, because they belong to no user.

## In CI

The **Evals** workflow runs only when started by hand from the Actions tab. It needs the `BHAU_LLM_API_KEY` repository secret, plus `BHAU_LLM_BASE_URL` for a gateway. It skips OCR and uploads the result file as an artifact.
