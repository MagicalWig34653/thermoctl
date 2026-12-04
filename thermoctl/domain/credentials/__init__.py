"""Credential mechanics: password hashes, secrets, login sessions and API tokens.

Part of the domain so that user administration, kiosk and OAuth use them without reaching
into `thermoctl.auth`, which holds only the FastAPI-bound part (dependencies, CSRF, kiosk
cookie) and builds on this package (Entflechten L3, B9).
"""
