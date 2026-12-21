# Export a recording incident report to PDF

PDF export requires Linux, a sandbox-capable system Chromium, and util-linux `unshare` with access to user, network and PID namespaces. Use `--output` to name a new file.

```sh
lens bag report recording.mcap --format pdf --output incident.pdf
```

The exporter prints the same self-contained report used by the HTML format. A fresh Chromium profile runs with its browser sandbox enabled. The renderer checks that its network namespace contains only the loopback interface and receives the generated HTML over private pipes. Its process namespace is torn down at exit. The renderer accepts up to 16 MiB of HTML, allows 30 seconds for printing and writes up to 32 MiB of PDF. It publishes the completed file without replacing any existing destination.

HTML and Markdown continue to write to standard output, including on systems where isolated Chromium is unavailable.

The Linux integration test runs the CLI on a generated recording, extracts the resulting PDF text with Poppler and checks the findings, topics and version stamps. The local verification used Chromium 156.0.8078.79, util-linux 2.41.5 and Poppler 25.03.0. [Chromium printing operation](https://chromedevtools.github.io/devtools-protocol/tot/Page/#method-printToPDF) · [Stream readers](https://chromedevtools.github.io/devtools-protocol/tot/IO/#method-read)

```sh
uv run --locked pytest -q packages/lens-cli/tests/test_report_pdf.py
```

In the dashboard, choose **PDF** under **Report format** and select **Export offline PDF**. The local server uses the same isolated renderer and handles one PDF render at a time. The dashboard test verified HTML, Markdown and a real PDF download with no external requests.

```sh
npm run build --prefix packages/web
ROSLENS_REPORT_PDF=1 ROSLENS_CHROMIUM=/usr/bin/chromium \
  npm run test:browser --prefix packages/web -- dashboard.spec.mjs
```
