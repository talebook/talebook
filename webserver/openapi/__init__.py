"""Contracts for the HTTP operations mounted below /api/."""

from . import admin, audio, books, core, plugins, reading, sources


CONTRACTS = {
    **admin.OPERATIONS,
    **audio.OPERATIONS,
    **books.OPERATIONS,
    **core.OPERATIONS,
    **plugins.OPERATIONS,
    **reading.OPERATIONS,
    **sources.OPERATIONS,
}
