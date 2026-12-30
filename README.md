# Fábula

Fábula is a Spanish-language story-sharing prototype with a Python standard-library backend and SQLite persistence.

## Run locally

1. Use Python 3.9 or newer.
2. Keep the provided `.env` file for the configured owner address, or copy `.env.example` and edit `OWNER_EMAIL`.
3. Run `python3 setup_owner.py` and choose a private owner password (14+ characters). The password is read without echo and only its salted hash is stored.
4. Run `python3 app.py` and open `http://localhost:4173`.

Visitors can register with a 12+ character password. To become a creator, they must review and accept the program criteria, publishing rules, and sanctions in the creator panel. Story uploads are limited to 25 MB video and 4 MB image cover, are stored under `uploads/`, and start in the private review queue. The backend checks the signed-in role on review routes; only the provisioned owner can approve or reject. Rejections record a creator warning; three warnings suspend new submissions for seven days.

## Deploy to Render

The `render.yaml` Blueprint configures one Python web service, HTTPS-only session cookies, trusted proxy headers, and a persistent disk for the SQLite database and uploaded media. A persistent disk requires a paid Render web-service plan; do not switch this service to an ephemeral/free filesystem because user data and uploads would be lost on restart.

1. Push this project to a Git repository and create a new Blueprint in Render from that repository.
2. Set `OWNER_EMAIL` when Render prompts for the unsynced environment variable. Keep `.env` and the local `data/` and `uploads/` directories out of Git.
3. After the service is healthy, open its Render Shell and run `python3 setup_owner.py` to set the owner password interactively. Do not put the password in a commit or environment variable.
4. Open the service URL and verify the owner can sign in and review stories.

The repository and Render service still need to be created and linked by the account owner; this Blueprint only prepares the deployment configuration.

## Prototype business rules

- First view of an approved story per signed-in user and UTC day awards 10 non-cash coins. The seven-day calendar follows the server's UTC week and refreshes daily.
- Users can spend 5 coins once per approved story to record an ad-free unlock. Coin rewards and spending are recorded in a transaction history. No ads are served in this prototype, so ad-free unlocks are illustrative.
- The creator share is set to 40%. Payout ledger entries are scheduled for the last day of each month; amounts remain zero until ad revenue is connected.
- Explore and Trends show only stories approved by the owner; both remain empty until the first story is approved. Genre and keyword filters and creator statistics are available once stories are published.

This is a locally runnable starter, not a production payment service. Real ad revenue and transfers need ad-network and payout-provider integrations. Before public deployment, configure HTTPS and a trusted reverse proxy, add email verification and registration-abuse protection, and review moderation, privacy, retention, and legal requirements.
