# divine (CLI)

Command-line interface for [Divine](https://divine.dev), built on `kline-divine-sdk`.

```bash
pip install kline-divine-cli
export DIVINE_API_URL=https://divine.example
export DIVINE_TOKEN=...           # bearer token
export DIVINE_WORKSPACE_ID=ws_1

divine cases list
divine mcp ls
divine run --project prj_1 --case case_1 --branch main --wait
```

Exit code is non-zero on API error (and on a failed run with `--wait`), so it
composes in CI. Licensed Apache-2.0.
