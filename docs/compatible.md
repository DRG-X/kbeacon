# Experimental Chat Completions adapter

The default Copilot uses local rules. This optional adapter lets the dashboard and live graph questions request tool selections from a model. It accepts one tool call at a time, validates selected finding and evidence references locally, and falls back to local explanations on errors. Bag questions, generation and repair flows do not use it. Compatibility with individual providers and the full evaluation suite remain unverified.

## Local configuration

For a trusted local server implementing Chat Completions, save a file such as `local.json` with your installed tool-capable model name. The port below is commonly used by Ollama. Check that your server runs locally without forwarding requests upstream before approving any data transfer.

```json
{
  "provider": "openai",
  "base_url": "http://127.0.0.1:11434/v1",
  "model": "replace-with-local-model",
  "input_usd_per_million": "0",
  "output_usd_per_million": "0",
  "daily_cap_microusd": 0
}
```

Run a server in an interactive terminal with a live source, or use your own recorded snapshot. The audit filename must be new.

```sh
roslens server --snapshot snapshot.json --provider-config local.json \
  --provider-cap-microusd 0 --provider-audit local-review.jsonl
```

Select a reviewed request in the dashboard. Inspect the destination printed at startup, then read each exact request body in the terminal. Decline if you do not intend to send it. The audit contains approved request bodies and usage. Keep it private. The adapter omits authorization on loopback and refuses redirects and proxy forwarding. Some local models cannot supply tool calls or usage counts. The deterministic fallback remains available.

## Remote service safeguards

The supported remote base URLs are `https://api.openai.com/v1` and `https://openrouter.ai/api/v1`. Before configuring either, obtain approval for the destination, data handling and spend. Use a destination-specific credential through [local keys](KEYS.md) or the `OPENAI_API_KEY` environment variable. Set `OPENAI_BASE_URL` to match the chosen remote URL. Its default is OpenAI. Never reuse a credential between services.

Enter the current positive input and output USD rates per million tokens for that model. Set session and daily caps in millionths of a US dollar. The ledger reserves each turn before review, releases declined turns and retains reservations for missing or malformed usage. Server-side fees or pricing changes may differ from these estimates. Set an independent hard cap with the provider before any paid request.

If access fails, check the destination, model permissions and active key. For a limit error, inspect the provider quota and the local daily and session meter. Leave spending at zero until authorized. The separate `hosted` provider choice is unavailable.
