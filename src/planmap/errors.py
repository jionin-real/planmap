class PlanmapError(Exception):
    """A user-facing error: the message is shown as is, without a traceback."""


class ParseError(PlanmapError):
    """A file in .planmap/ cannot be read without risking data loss."""
