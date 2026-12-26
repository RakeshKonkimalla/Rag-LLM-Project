# PDF.js vendor files

- Package: `pdfjs-dist` (official PDF.js npm distribution, Mozilla)
- Pinned version: **4.10.38**
- License: Apache-2.0 (copy in `LICENSE`, taken from the package)
- Tarball integrity (from the npm registry metadata, verified after download):
  - sha1 `3ee698003790dc266cc8b55c0e662ccb9ae18f53`
  - sha512 `/Y3fcFrXEAsMjJXeL9J8+ZG9U01LbuWaYypvDW2ycW1jL269L3js3DVBjDJ0Up9Np1uqDXsDrRihHANhZOlwdQ==`

Files copied unmodified from `package/build/`:

| File | Purpose |
| --- | --- |
| `pdf.min.mjs` | Library, loaded by `local-library.js` with dynamic `import()` |
| `pdf.worker.min.mjs` | Web worker that parses PDFs |

Nothing is fetched at runtime from a CDN. Not vendored: `cmaps/` and `standard_fonts/`
(text extraction from typical text PDFs does not need them; some CJK PDFs that rely on
predefined CMaps may extract poorly until `cmaps/` is added and `cMapUrl` is set).

## Reproduce

```sh
mkdir -p /tmp/pdfjs-fetch && cd /tmp/pdfjs-fetch
npm pack pdfjs-dist@4.10.38          # or download the tarball from your npm mirror
shasum pdfjs-dist-4.10.38.tgz        # must print the sha1 above
mkdir x && tar -xzf pdfjs-dist-4.10.38.tgz -C x
cp x/package/build/pdf.min.mjs x/package/build/pdf.worker.min.mjs x/package/LICENSE \
   <repo>/web/static/vendor/pdfjs/
```

To upgrade, repeat with the new version, update this file, and re-run
`pytest tests/test_local_library_browser.py`.
