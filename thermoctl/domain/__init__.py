"""Domain logic: device-independent rules, used equally by all adapters.

This package must not import anything from ``thermoctl.web``, ``thermoctl.api``,
``thermoctl.auth`` or ``fastapi`` (Principle 6: domain logic does not belong in adapters);
``tests/test_domain_layering.py`` holds the full list.
"""
