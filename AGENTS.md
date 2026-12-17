# LAN Chat

- Use the latest `origin/lan-chat` as the stable base. Keep `main` for upstream Open WebUI synchronization.
- Develop on short-lived `feature/*` or `fix/*` branches. Commit related code and tests together.
- Verify both normal and encrypted accounts before promoting tested changes to `lan-chat`. Preserve historical messages, uploaded originals and existing vault ciphertext.
- Use annotated `lan-chat-vMAJOR.MINOR.PATCH` release tags. Record the deployed commit and check it against the served version.
- Keep machine-specific configuration, credentials, model weights, user data, backups and test artifacts outside this repository.

## GitHub publication and release synchronization

- Before starting, compare local `lan-chat`, `origin/lan-chat` and the deployed revision. Preserve unpublished commits and reconcile differences before releasing.
- Review the staged diff before each commit. Before every push, inspect all outgoing commits (including intermediate versions and deletions), paths, binaries, commit and tag messages, authors, committers and taggers. Use the approved public alias and GitHub noreply address. Apply the same review to GitHub descriptions, logs and attachments.
- Keep local environment details and personal information out of GitHub, including hostnames, internal addresses, ports, installation paths, deployed model and hardware settings, measurements, real user examples and identifiers. Use generic placeholders and synthetic data in code, tests and documentation. Keep actual values in private files outside Git. If any outgoing history contains such information or the review is inconclusive, stop publication and resolve it first. A later deletion does not remove earlier copies.
- Commit each coherent change with its tests and push the reviewed work branch to `origin`. Promote only the exact tested commit to `lan-chat`. For each release, push `lan-chat` and its annotated release tag together to `origin` before deployment. Use an atomic push with explicit refs. Stop on failure or mismatch.
- Verify the local and GitHub branch and dereferenced tag commit IDs against the tested commit before deployment. After deployment also verify the served revision and record the result outside Git. Follow [the release checklist](deploy/lan-chat/README.md).

## LAN Chat feature changes

- For each user-visible change, check the normal and encrypted screens and actual permissions. Update the Japanese guide in `backend/open_webui/utils/guide_manual.py` and relevant docs with the feature. If help is unaffected, explain why in the change notes.
- In `backend/tests/fixtures/guide_cases.json`, include at least two natural requests for the feature and two similar ordinary questions or work requests that must bypass help. Check answer content for permissions, data retention and irreversible actions. Every article needs a direct case.
- Run `bash scripts/test-lan-chat.sh` locally. Fix failures before promotion. Use `bash scripts/release-lan-chat.sh --check` to verify a clean candidate and the two browser flows. Only `bash scripts/release-lan-chat.sh --deploy` on an annotated, tested `lan-chat` release may initiate a production switch. It retests the exact snapshot. Preserve the previous release for rollback.
