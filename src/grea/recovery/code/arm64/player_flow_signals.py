"""Results of instruction handlers besides None (the instruction was handled; go on after it)."""


OP_UNHANDLED = type('OpUnhandled', (), {'__repr__': lambda self: 'OP_UNHANDLED'})()  # no branch applied
OP_CONTINUE = type('OpContinue', (), {'__repr__': lambda self: 'OP_CONTINUE'})()  # go to the next loop step


class Return:
    """The handler returned from the method: `value` is what the method returns."""
    __slots__ = ('value',)

    def __init__(self, value):
        self.value = value
