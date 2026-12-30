"""MakerWorld and Printables browsed natively in the apps; the hub fetches, caches and is polite.

See `service.py` for how each site is reached and the threat model, and docs/HUB-API-CONTRACT.md, "Model sites,
native", for the contract.
"""
from .service import FetchViaClient, SiteRefused, SitesService

__all__ = ["FetchViaClient", "SiteRefused", "SitesService"]
