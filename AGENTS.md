# Repository security and delivery

- The owner requires code changes to be pushed to GitHub after validation.
- Never commit or push passwords, API tokens, cookies, account sessions, private
  network/proxy configuration, populated environment files, databases, voice
  recordings, or migration/backup archives. Encryption does not make an archive
  suitable for Git. Public example configuration may contain placeholders only.
- Keep private migration bundles outside this checkout and outside every
  web-served storage directory. Never print their passwords or token contents.
- Before committing and pushing, run `python3 scripts/guard_private_commit.py`.
  Install the local hooks with `git config core.hooksPath .githooks`. Do not
  bypass a rejection; remove the private material and inspect the outgoing diff.
- A new machine must start in standby until the old production machine is
  stopped. Preserve submission receipts and do not replay copied upload queues.
