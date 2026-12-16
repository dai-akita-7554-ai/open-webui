# LAN Chat

- Use the latest `origin/lan-chat` as the stable base. Keep `main` for upstream Open WebUI synchronization.
- Develop on short-lived `feature/*` or `fix/*` branches. Commit related code and tests together.
- Verify both normal and encrypted accounts before promoting tested changes to `lan-chat`. Preserve historical messages, uploaded originals and existing vault ciphertext.
- Use annotated `lan-chat-vMAJOR.MINOR.PATCH` release tags. Record the deployed commit and check it against the served version.
- Keep machine-specific configuration, credentials, model weights, user data, backups and test artifacts outside this repository.
