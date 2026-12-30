"""Server pieces every product shares that are not the chat (that is ``claude_tab``).

  apns.py   the APNs provider token, host choice, alert payload, Apple's reason and what it means for a token

Standard library only at import, so another app's nightly job (Homebrew python3, no aiohttp) can use it. Imports
nothing from any product.
"""

# Goes up by one whenever a name a product may use is added; never removed while a product uses it.
API_VERSION = 1
