# Samsung source lookup

The `Find Samsung source links` workflow resolves source archives for an exact watch model and full firmware build. It reads small model/update ZIP files and their kernel READMEs to establish package dependencies. It does not download the full base source tree or execute archive contents.

## Inputs

- `model`: full device model, such as `SM-L315F`.
- `firmware`: exact firmware build, such as `L315FXXS3BZF4`. The lookup does not substitute a newer build.
- `archive_item`: optional Archive.org item ID or details URL to narrow the target archive. Dependencies may still be resolved from other archive items.

## Results

The Actions Summary lists packages in dependency order, with archive links, filenames, sizes, available checksums, and README evidence. Use `source_urls` only when the Summary reports complete dependency resolution. The value is semicolon-separated and ordered as full base source, matching model overlay when required, and firmware updates. A successful lookup also uploads `source-urls.txt`.

The resolver follows README base-version dependencies across Archive.org items, including model overlays stored in a different archive. It checks downloaded overlay sizes and any Archive.org SHA-256, SHA-1, and MD5 values. Identical mirrors can be deduplicated by content identity; conflicting candidates remain ambiguous and are not merged.

Discovery prefers the repository index in `data/archive-source-index.json`, then Samsung's live source table. If Samsung is unavailable, it checks known hints in `data/archive-source-hints.json` and falls back to the Archive.org Samsung source collection. Live metadata is preferred; indexed metadata is retained as a fallback with a warning when online metadata cannot be read.

The workflow does not emit build-ready URLs when a dependency is missing, ambiguous, unreadable, or unsupported. It also does not prove the full kernel source contents, package compatibility, successful compilation, driver ABI compatibility, or real-device boot. Archive.org is a third-party mirror; its checksums are not Samsung signature verification.

## Local use

The lookup can also be run with Python's standard library:

```bash
python3 scripts/find_source_links.py \
  --model SM-L315F \
  --firmware L315FXXS3BZF4 \
  --output dist/source-links
```

Add `--archive-item samsung-opensource-14120` to specify a target item. Reports are written to `summary.md` and `source-links.json`; `source-urls.txt` is written only after complete resolution.
