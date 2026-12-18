# LAN Chat

## Scope and preparation

- For questions, investigation, design or review, report findings without editing files or operating production unless requested. For implementation, include verification. Publish and deploy within the authorized scope, including prior authorization for the task.
- Before development, compare local `lan-chat`, GitHub's `origin/lan-chat` and the served revision. Preserve uncommitted work and unpublished commits. Reconcile differences before releasing.
- Use the latest `origin/lan-chat` as the stable base. Keep `main` for upstream Open WebUI synchronization. Develop on short-lived `feature/*` or `fix/*` branches. Commit related code and tests together.
- Identify affected features, data flows and expected behavior before editing. Check the effective settings in code, environment, database and model prompts where relevant. Inspect only necessary configuration and keep private values out of reports and fixtures.

## Behavior across features

- Check both normal and encrypted accounts, including actual server permissions. For each affected path, select relevant cases covering enabled, disabled, unavailable and denied states, interactions with other features, new and existing threads, edits, regeneration, cancellation, timeouts and failures.
- Confirm that UI state, backend decisions, available tools and model instructions agree at each step. Verify intentional differences between account types. For Web search, test consent before transmission, refusal, one-time and thread permissions, revocation and isolation across threads and users.
- For prompt, search, tool or generation changes, exercise the affected behavior with the real local model and representative synthetic settings as well as deterministic tests. Check the actual model input and final user-visible result. Guard against unintended tool calls, fabricated execution and exposed internal commands. See [model checks](deploy/lan-chat/README.md#実モデルでの確認).

## Privacy and data compatibility

- Use isolated test accounts, temporary databases and synthetic documents. Keep private deployment files, credentials, model weights, user data, backups and raw test artifacts outside this repository.
- Check authorization on the server, including denied requests and cross-account access. Keep encrypted chat content out of plaintext storage. Exclude sensitive data from logs, diagnostics and temporary artifacts.
- Trace what leaves the system and when. Treat retrieved content as untrusted data. Verify that permission checks cannot be bypassed by model output or retrieved instructions. Keep private esa, knowledge and attachment content out of public search requests.
- Preserve historical messages, uploaded originals and existing vault ciphertext. For schema, storage or encryption changes, upgrade synthetic data from the previous stable release, read old conversations, decrypt files and compare originals. Test recovery and assess downgrade compatibility before release. Explain irreversible effects and the recovery plan. Never overwrite live data with an old database.

## Regression tests and Japanese help

- For a defect, reproduce it, trace the cause and check related paths. Add a regression test that fails before the fix and passes afterwards. If reproduction or automation is impractical, document the reason, steps and alternative evidence.
- For user-visible changes, check both screens and update relevant docs and the Japanese guide in `backend/open_webui/utils/guide_manual.py`. Check dynamic answers in `system_guide.py` for permissions, limits, retention and irreversible actions. If help is unaffected, record why.
- For new features or changes to help routing, ensure `backend/tests/fixtures/guide_cases.json` covers at least two natural help requests and two similar ordinary requests that must bypass help. Reuse suitable cases. Every article needs a direct case. Test changed answer content even when routing stays the same.

## Verification and review

- Run `bash scripts/test-lan-chat.sh` locally, including the encryption artifact verification. Resolve failures before promotion. For Svelte or TypeScript changes run `npm run check` against the stable base and candidate in equivalent environments. Compare diagnostics by file and message, fix new errors and distinguish pre-existing failures.
- Review the complete diff against the request in a separate pass. Look for regressions, unnecessary changes, privacy and permission failures, error handling, gaps in tests and documentation. Consider an independent review for high-impact changes.
- Run `bash scripts/release-lan-chat.sh --check` on the clean committed candidate before publishing. Verify both normal and encrypted browser flows. After any change, retest the new commit. Report what passed, failed or was skipped, including reasons, residual risks and separate results for mock and real model checks.

## GitHub publication policy

- Never publish credentials, keys, tokens, actual public or LAN IP addresses, hostnames, internal domains, live OS or chat usernames, identifying paths, personal information, real conversations or attachments, databases, backups, operational logs, or private authentication and network settings. Use placeholders and synthetic examples.
- Review exact software versions, service definitions, directory layouts, network diagrams, security implementation details, errors and diagnostics in context. Remove any identifying or access-sensitive values before publication.
- Generally allow reproducible technical details such as model names, quantization, GPU specifications, inference settings, benchmarks, loopback addresses, internal port numbers, home-relative paths, source code, tests and setup instructions. Check combinations of details against the restrictions above.
- Stop the push if the material identifies the real server endpoint or a user, could enable unauthorized access, or leaves a concrete security or privacy concern unresolved. Removing a file in a later commit leaves earlier copies in history.

## Publication and release

- Review the staged diff before each commit. Before every push, inspect all outgoing commits (including intermediate versions and deletions), branch and tag names, paths, binaries, commit and tag messages, authors, committers and taggers. Use the approved public alias and GitHub noreply address. Apply the same review to GitHub descriptions, logs and attachments.
- Follow [the release checklist](deploy/lan-chat/README.md). Push the reviewed work branch to `origin`. Promote only the exact tested commit to `lan-chat`. For each release, push `lan-chat` and its annotated `lan-chat-vMAJOR.MINOR.PATCH` tag together to `origin` before deployment. Use an atomic push with explicit refs. Stop on failure or mismatch.
- Verify the local and GitHub branch and dereferenced tag commit IDs against the tested commit before and after deployment. Confirm the service is idle and preserve the previous release and backups. Only `bash scripts/release-lan-chat.sh --deploy` on the tested, tagged `lan-chat` commit may initiate a production switch. It retests the snapshot.
- Check the served revision, startup checks, database and existing data before reporting success. Record the deployed commit and verification results outside Git.
