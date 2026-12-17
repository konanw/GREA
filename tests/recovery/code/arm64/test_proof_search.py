"""The order of retries, independently of any instruction pattern."""

from grea.recovery.code.arm64.corpus import JOIN_MODES, lower_method

FLAGS = [name for names in JOIN_MODES for name in names]


def search(outcome, *, loops=True, exits=False):
    walks = []

    class Walk:
        def __init__(self):
            self.loop_slot_types, self.loop_slot_candidates, self.loop_spill_candidates = {}, {}, {}
            self.loop_register_facts, self.loop_register_candidates = frozenset(), set()
            self.blockers, self.loops, self.exit_candidates = [], {1: None} if loops else {}, exits
            vars(self).update(dict.fromkeys(FLAGS, False))

        def lower(self):
            mode = sum(all(getattr(self, name) for name in names) for names in JOIN_MODES) - 1
            walks.append((mode, len(self.loop_register_facts), self.exit_inputs))
            reason, proposal = outcome(mode, self.loop_register_facts, self.exit_inputs)
            if reason:
                self.blockers.append(dict(reason=reason))
            if proposal:
                self.loop_register_candidates.add(proposal)
            return [] if reason else ["return;"]

    lower, statements = lower_method(Walk)
    return walks, lower, statements


def test_loop_proposals_reach_every_join_mode():
    def outcome(mode, facts, exits):
        if not facts:
            return "unstable loop-carried register width", (4, "g2", "forget")
        return (None if mode == 2 else "control-flow expansion limit"), None

    walks, _, statements = search(outcome)
    assert walks == [(0, 0, False), (0, 1, False), (1, 1, False), (2, 1, False)] and statements


def test_sequential_loops_grow_one_proposal_per_walk():
    def outcome(mode, facts, exits):
        return ("unstable", (len(facts), "g0", "forget")) if len(facts) < 8 else (None, None)

    walks, lower, _ = search(outcome)
    assert len(walks) == 9 and not lower.blockers


def test_side_exit_values_are_assumed_only_after_the_ordinary_proof():
    walks, lower, _ = search(lambda mode, facts, exits: (None if exits else "unbound register", None), exits=True)
    assert walks == [(0, 0, False), (0, 0, True)] and not lower.blockers
    walks, lower, _ = search(lambda mode, facts, exits: ("second" if exits else "first", None), exits=True)
    assert lower.blockers == [dict(reason="first")]
    walks, _, _ = search(lambda mode, facts, exits: ("unbound register", None))
    assert walks == [(0, 0, False)]


def test_loop_joins_follow_a_failed_convergence():
    def outcome(mode, facts, exits):
        return (None if mode == 5 else "unproven" if mode == 4 else "branch depth"), None

    walks, _, _ = search(outcome)
    assert [mode for mode, *_ in walks] == [0, 1, 2, 3, 4, 5]
    walks, lower, _ = search(outcome, loops=False)
    assert walks[-1][0] == 4 and lower.blockers


def test_an_intermediate_mode_may_fail_in_its_own_way():
    reasons = {0: "branch depth", 1: "branch depth", 2: "incompatible guarded loop stack states", 3: "other"}
    walks, lower, _ = search(lambda mode, facts, exits: (reasons.get(mode), None))
    assert [mode for mode, *_ in walks] == [0, 1, 2, 3, 4] and not lower.blockers
    walks, lower, _ = search(lambda mode, facts, exits: ("other", None))
    assert len(walks) == 1 and lower.blockers
