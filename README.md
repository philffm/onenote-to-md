# onenote-to-md

**[Website](https://philffm.github.io/onenote-to-md/)**

Turns OneNote sections downloaded from OneDrive into Markdown with images. Runs offline, and the input is never changed.

```sh
uv run onenote2md.py ~/Downloads/OneDrive_download.zip -o ~/Documents/"OneNote Export"
```

Input: the `.zip` from OneDrive, a folder, or single `.one` files. Options: `--quality` (WebP, default 80),
`--max-size` (longest image side in pixels, default 2200), `--workers`.

## What you get

One folder per section:

- `README.md`: list of pages in notebook order
- `001 Page title.md`: text, headings, lists, tables, links, videos, images and attachments
- `assets/`: images as WebP, original attachments, and `text-in-images.md` (OneNote's own text recognition)
- `migration-report.json`: counts in the source against counts exported, and anything missing

Handwriting on a slide becomes `img-001-annotated.webp`; the clean slide is next to it. Other handwriting becomes
`ink-001.webp`. OneNote's handwriting recognition is added as text below, so it can be searched. It is often wrong.

## Keep using your notebooks

```sh
python3 viewer/serve.py ~/Documents/"OneNote Export"
```

Opens the export at http://localhost:4180 as a notebook app: notebooks and pages on the left, search across notes,
handwriting and text inside pictures (Cmd/Ctrl+K), an ink on/off button on annotated slides, and editing (Cmd/Ctrl+E)
with autosave. You can add and rename pages, and paste or drop pictures into a page.

- It needs only Python. The frontend is Preact without a build step; its libraries are in `viewer/static/vendor/`.
- Edits go straight into the Markdown files, so other editors work alongside it. If a file was changed elsewhere,
  the app refuses to overwrite it.
- It listens on this computer only, and rejects requests from other websites.
- There is no drawing with a pen, no deleting or reordering of pages, no version history and no sync. Keep a backup.

## Guarantees

- The same input, options and Pillow version give byte-identical output (Pillow is pinned in the script).
- An existing section folder is never overwritten: it is skipped, and the exit code is 1.
- Exit code 0 only if everything in the file was exported and every link and image checks out.

## Limits

- Only the OneDrive download format. Files from OneNote desktop or its backups are refused with a message.
- Incomplete downloads are refused. A page whose content is missing from the download is named in the report.
- Page layout is flattened from top to bottom; text colours, fonts and highlighting of typed text are dropped.
- Handwriting drawn over typed text becomes a separate picture.
- Text deleted in OneNote but still in the file is left out and counted in the report.

## License

[MIT](LICENSE). The viewer bundles Preact (MIT), htm (Apache 2.0) and marked (MIT); their licences are in
`viewer/static/vendor/`. Not affiliated with Microsoft. OneNote and OneDrive are trademarks of Microsoft.
