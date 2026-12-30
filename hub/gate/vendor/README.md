# The approval judge

These 18 crates are Owlka's approval judge, copied from Owlka's desktop app at revision
`fa1044bbcd39a22863c5202c67910d1f26131913`. `printerpilot-gate` builds from them; nothing is fetched from a private
repository. Licence: AGPL-3.0-only, Copyright (c) 2026 Owlka Ltd (see `LICENSE`).

What was changed: private names, paths and addresses were replaced; the crates' own test modules, examples and dev-dependencies
were left out because they replay real commands from the development machine; unused test-only helpers went with them.
`contracts/` holds the two JSON files the code compiles in. The trusted download sources, which were fixed in the code, are now the
settings `PRINTERPILOT_TRUSTED_GITHUB_OWNERS` and `PRINTERPILOT_TRUSTED_DOWNLOAD_HOSTS`. Both are empty unless you set them.

The judge guards against accidents, not attackers: a well-meaning agent's mistake, never a deliberately deceptive one.
