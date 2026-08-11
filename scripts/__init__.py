"""Pipeline modules for review-comment autofix.

Importable both as a package (``from scripts.gates import ...``, used by the
tests) and as scripts run directly from this directory, which is why the sibling
modules use ``try: from .x import`` with a flat fallback.
"""
