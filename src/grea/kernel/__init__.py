"""Domain-neutral foundations shared by every GREA layer.

Nothing here imports another ``grea`` package except ``grea.host``.  Helpers
that report failures take the caller's failure function, so recovery keeps
raising ``ParseError`` and development keeps raising ``DevelopmentError`` while the
implementation exists once.
"""
