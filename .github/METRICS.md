# Telemetry cards

The stats on the profile README are SVGs in `assets/metrics/`, drawn by
`.github/scripts/build_metrics.py` and refreshed daily by
`.github/workflows/metrics.yml`. They are generated here instead of by a
public widget service because those services can only see public repos, and
they go down.

## What they count

Every repository the account owns (minus the `exclude` list in
`.github/metrics.config.json`), private ones included:

- **commits**: the default branch, every author except automation bots
  (`exclude_authors`), so commits from linked alt accounts and coding agents
  count too
- **languages**: bytes of code per GitHub's language detection, minus
  `ignore_languages`
- **pull requests**: every PR not opened by a bot
- **rhythm**: commit hours in the configured `timezone`

## Turning on the daily refresh

The workflow needs a token that can read the private repos. Until one is set,
it skips the refresh and the cards keep the snapshot committed with them.

1. Create a **fine-grained personal access token** at
   GitHub → Settings → Developer settings → Fine-grained tokens.
   - Resource owner: your account
   - Repository access: **All repositories**
   - Permissions → Repository: **Contents: Read-only** and
     **Pull requests: Read-only** (Metadata: Read-only is added automatically)
   - Pick an expiry you're happy to renew; the workflow warns once it stops working.
2. In this repo: Settings → Secrets and variables → Actions →
   **New repository secret**, name it `METRICS_TOKEN`, and paste the token.
3. Actions → **refresh telemetry cards** → **Run workflow** to refresh now.

The token is read-only. Writing the refreshed cards back uses the workflow's
own `GITHUB_TOKEN`.

## Running it yourself

```bash
GH_TOKEN=<token> python3 .github/scripts/build_metrics.py
```

The script leaves the cards alone when none of the numbers changed, so the
workflow doesn't commit every day.
