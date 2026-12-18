"""Matrix public board. No chat, vault, account or document records belong here."""


class DraftError(ValueError):
    """A recoverable formatting error. Discard the entire draft before trying again."""
