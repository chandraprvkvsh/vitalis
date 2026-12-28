"""Internet search for Vitalis, behind an adapter (H4).

The built-in `native` backend uses an explicitly configured local SearxNG service.
Everything here codes against our own `Researcher` Protocol. The optional `verified-search` package is imported
lazily inside `adapter.VerifiedSearchResearcher`; this package imports, and its tests pass, without it.
"""
