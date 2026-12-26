# Local keys and provider access

Start with the local explanation. It needs no account or key. The free build checks no license and includes all local features. A Pro link appears only when the administrator configures an HTTPS product origin in PRODUCT_URL. Hosted inference is unavailable.

## Optional OS storage

1. Install Python’s optional `keyring` package in the same environment as KBeacon, for example with `pipx inject roslens keyring` for a pipx installation. Linux requires an unlocked Secret Service session. macOS uses Keychain and Windows uses Credential Manager. Headless systems can use the provider environment variable instead.
2. Run `ROSLENS_KEYRING=1 roslens server` on loopback. Use the local dashboard directly, without a forwarding proxy. Open Settings and select the provider. Saving replaces the corresponding entry in the KBeacon service. Removal deletes that entry. The server provides no credential read API. Demo and remote modes disable writes.
3. Stop the setup server. Keep ROSLENS_KEYRING set for a reviewed provider session. The environment variables ANTHROPIC_API_KEY and OPENAI_API_KEY override the corresponding saved keys. Remove those variables separately if retiring a key. Never store them in a repository, provider config or shell command history.
4. Configure an approved model, prices, terminal review, session cap and daily limit before using a provider. Saving a key neither tests it nor permits spending. Confirm the endpoint and model before approving any request. All compatible endpoints share one key slot. Use separate environments for different destinations.

Local software running as your OS user can access your unlocked keyring. Use a trusted browser profile without untrusted extensions. Do not grant a browser password manager access to this field. If the native backend fails, no plaintext fallback is created. For a rejected key, check the selected provider and environment override, then rotate the key at its issuer. On a limit error, check the local session and daily meter. Local explanations remain available.

See the [experimental Chat Completions adapter](compatible.md) for local and remote destination controls.
