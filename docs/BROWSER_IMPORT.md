# Browser PDF batch import

The main collection path can use an agent operating the user's already logged-in
default browser. A dedicated extension and native host are optional, separate
paths; this command does not install or register them. It never reads browser
profiles, cookies or downloads folders and never fetches publisher URLs.

## Explicit local handoff

1. Agree on search platform, query, maximum papers and download folder. Obtain
   permission for actual downloads. Authentication remains in the browser.
2. Observe each selected paper and completed download. Use only the exact file
   observed for that paper. Copy it to the approved task folder if the browser
   saved elsewhere; preserve the original. Do not guess by newest filename.
3. Prepare one manifest with stable public bibliographic URLs (no proxy/session
   URLs), observed metadata, observation timestamps, exact relative PDF paths,
   SHA256 and byte sizes. Unknown DOI, publication date or version stays null.
4. Validate and stage to an authorized local app instance. Open the topic's
   Papers page, expand **브라우저에서 받은 논문 반입**, compare metadata and PDF,
   and confirm the selected normal items once. Ambiguous or mismatched items
   stay on hold. No file chooser or metadata re-entry is needed for each PDF.
5. Follow **이 PDF로 본문 검토 준비**. The exact saved attachment is selected in
   **본문 구간 검토 준비 → PDF 전체 텍스트 추출·범위 확인**. Extraction requires a
   separate click. Prepare the desired range; approve model/provider scope and
   cost separately. Import and extraction do not authorize model calls.
6. Select the preserved review receipt for report input, freeze it and continue
   the existing Journal review/adoption/export workflow. A synthetic receipt
   verifies wiring only and is not evidence of actual model review quality.

## Manifest and command

Run from the repository using its locked environment with the `fulltext` extra.
The server needs the same optional parser dependency. Existing authorized
installations may be reused; this command does not install dependencies.

```json
{
  "schema_version": "BROWSER_IMPORT_MANIFEST_V1",
  "topic_id": "the-existing-topic-id",
  "request": {
    "request_id": "unique-task-batch",
    "items": [{
      "item_id": "paper-one",
      "title": "Observed paper title",
      "authors": ["Observed author"],
      "source_url": "https://publisher.example/article/123",
      "provider": "publisher",
      "native_id": "123",
      "doi": null,
      "version": null,
      "published": null,
      "observed_at": "2026-12-03T12:00:00+09:00",
      "sha256": "REPLACE_WITH_64_LOWERCASE_HEX_DIGITS",
      "bytes": 12345,
      "association_issue": "none_observed"
    }]
  },
  "files": [{"item_id": "paper-one", "path": "selected-paper.pdf"}]
}
```

```powershell
python tools/import_browser_papers.py validate --manifest batch.json --root D:\ApprovedTask\downloads
python tools/import_browser_papers.py stage --manifest batch.json --root D:\ApprovedTask\downloads --base-url http://127.0.0.1:8000
python tools/import_browser_papers.py status --manifest batch.json --base-url http://127.0.0.1:8000 --batch-id bi_RETURNED_DIGEST
```

`validate` checks the explicit byte mapping locally; the server's stage verifies
the real PDF parser result. The schema permits at most ten items. Files outside
the approved root, symlinks/reparse points, hardlinks, partial downloads, changed
bytes, HTML, corrupt and encrypted PDFs are rejected. There is no OCR here.

The CLI is for a local `AUTH_MODE=disabled` instance at an explicit
`http://127.0.0.1:port`; proxies and redirects are disabled. It does not bypass
OIDC or accept secrets on the command line. The API retains product-user and
current topic-update authority checks, creator isolation and same-origin rules.

Status uses the manifest and batch ID without reopening downloaded PDFs. On a
lost response, read status first. HTTP calls have no automatic retries. Exit 1
means rejected command/transport; stage exit 2 means at least one item failed.
Repair the reported cause before explicitly restaging that immutable batch.
Changed metadata requires a new request ID. Stage alone creates no Paper Bank
occurrence; confirmation is explicit. Automation may use `confirm` only after
the same identity review, with `--preview-digest`, repeated `--item-id`, and
`--confirm-selected-papers`. It does not authorize AI execution or adoption.

## Preservation and limitations

The batch records `browser_ui_observation`, not extension download ownership.
Parser validity is not independent bibliographic identity verification: the
operator/user must compare the selected title, authors and edition with the PDF.
Set `association_issue` to `mismatch` or `ambiguous` when that cannot be resolved.

Identical submissions recover the same IDs. Already saved items are not saved
again. Cross-batch reuse requires matching topic, actor, work, version, bytes and
metadata. Unknown bibliographic versions remain null in provenance; the internal
file observation coordinate prevents DOI-only merging of different bytes.

Confirmation uses a preview digest and preserves per-item outcomes. The existing
run/catalog, attachment and index stores are not one transaction: a failed item
can have a partial catalog occurrence. It remains failed in the batch until an
explicit reconciliation completes; it is never reported as reviewed. Stable
identities recover an attachment already written before an index failure.

GET/list/preview do not initialize or rewrite existing data. Batch files are
under the configured disposable/local data root beside runs; no user DB migration
is introduced. Keep private manifests, PDFs, extracted text, model receipts and
institutional access evidence outside public source distributions. Access through
an institution is not proof of open-access or redistribution permission.
