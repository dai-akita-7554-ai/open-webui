# LAN Chat

- Use the latest `origin/lan-chat` as the stable base. Keep `main` for upstream Open WebUI synchronization.
- Develop on short-lived `feature/*` or `fix/*` branches. Commit related code and tests together.
- Verify both normal and encrypted accounts before promoting tested changes to `lan-chat`. Preserve historical messages, uploaded originals and existing vault ciphertext.
- Use annotated `lan-chat-vMAJOR.MINOR.PATCH` release tags. Record the deployed commit and check it against the served version.
- Keep machine-specific configuration, credentials, model weights, user data, backups and test artifacts outside this repository.

## LAN Chat feature changes

- For each user-visible change, check the normal and encrypted screens and actual permissions. Update the Japanese guide in `backend/open_webui/utils/guide_manual.py` and relevant docs with the feature. If help is unaffected, explain why in the change notes.
- In `backend/tests/fixtures/guide_cases.json`, include at least two natural requests for the feature and two similar ordinary questions or work requests that must bypass help. Check answer content for permissions, data retention and irreversible actions. Every article needs a direct case.
- Run `bash scripts/test-lan-chat.sh` locally. Fix failures before promotion. Use `bash scripts/release-lan-chat.sh --check` to verify a clean candidate and the two browser flows. Only `bash scripts/release-lan-chat.sh --deploy` on an annotated, tested `lan-chat` release may initiate a production switch. It retests the exact snapshot. Preserve the previous release for rollback.
