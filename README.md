# Fábula

Fábula is a Spanish-language story-sharing prototype with a Python standard-library backend and SQLite persistence.

## Run locally

1. Use Python 3.9 or newer.
2. Keep the provided `.env` file for the configured owner address, or copy `.env.example` and edit `OWNER_EMAIL`.
3. Run `python3 setup_owner.py` and choose a private owner password (14+ characters). The password is read without echo and only its salted hash is stored.
4. Run `python3 app.py` and open `http://localhost:4173`.

Visitors can register with a 12+ character password. To become a creator, they must review and accept the program criteria, publishing rules, and sanctions in the creator panel. Story uploads are limited to 25 MB video and 4 MB image cover, are stored under `uploads/`, and start in the private review queue. The backend checks the signed-in role on review routes; only the provisioned owner can approve or reject. Rejections record a creator warning; three warnings suspend new submissions for seven days.

## Deploy to Render

The `render.yaml` Blueprint configures one free Python web service and HTTPS-only session cookies. It uses temporary local storage, so the SQLite database and uploaded media can be lost when the service restarts or redeploys. Free web services may also sleep when inactive.

1. Push this project to a Git repository and create a new Blueprint in Render from that repository.
2. Set `OWNER_EMAIL` when Render prompts for the unsynced environment variable. Keep `.env` and the local `data/` and `uploads/` directories out of Git.
3. After the service is healthy, open its Render Shell and run `python3 setup_owner.py` to set the owner password interactively. Do not put the password in a commit or environment variable.
4. Open the service URL and verify the owner can sign in and review stories.

The repository and Render service still need to be created and linked by the account owner; this Blueprint only prepares the deployment configuration.

## AdSense and PayPal preparation

- AdSense configuration is inactive until `ADSENSE_CLIENT` and `ADSENSE_SLOT` are set in the server environment. Add these only after Google approves the public site.
- PayPal Payouts uses `PAYPAL_CLIENT_ID`, `PAYPAL_CLIENT_SECRET`, and `PAYPAL_ENVIRONMENT`. Keep credentials server-side and start with `sandbox`; the live execution endpoint refuses to run until `PAYPAL_ENVIRONMENT=live`.
- Creators can save a PayPal email in the creator panel. The app does not mark that account verified, because PayPal verification and payout approval must happen outside the app.
- Live payout execution is owner-only and requires an explicit confirmation flag. It creates one PayPal payout batch and records the provider batch ID while the batch is processing.
- Google AdSense does not expose creator-level revenue through this app automatically. Import and reconcile approved revenue separately in `ad_revenue` before enabling payouts; never invent or estimate real transfer amounts.

## Prototype business rules

- First view of an approved story per signed-in user and UTC day awards 10 non-cash coins. The seven-day calendar follows the server's UTC week and refreshes daily.
- Users can spend 5 coins once per approved story to record an ad-free unlock. Coin rewards and spending are recorded in a transaction history. No ads are served in this prototype, so ad-free unlocks are illustrative.
- The creator share is set to 40%. Payout ledger entries are scheduled for the last day of each month; amounts remain zero until ad revenue is connected.
- Explore and Trends show only stories approved by the owner; both remain empty until the first story is approved. Genre and keyword filters and creator statistics are available once stories are published.

This is a locally runnable starter, not a production payment service. Real ad revenue and transfers need ad-network and payout-provider integrations. Before public deployment, configure HTTPS and a trusted reverse proxy, add email verification and registration-abuse protection, and review moderation, privacy, retention, and legal requirements.
