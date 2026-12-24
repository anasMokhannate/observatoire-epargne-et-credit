"""Pure parsers (no database, no Spark), one per source layout."""


class LayoutError(ValueError):
    """The file does not have the expected layout. It is quarantined, never guessed."""
