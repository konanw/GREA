import unittest

from grea.recovery.fairygui.geometry import followers, rates, rect

PARENT = [[0, 200, 0, 1], [0, 100, 0, 1]]


def one(kinds, position=(20, 10), size=(40, 20), target=-1, **more):
    return dict(position=position, size=size, relations=[dict(target=target, kinds=[dict(kind=kind, **({"percent": True} if percent else {})) for kind, percent in kinds])], **more)


def edge_rates(spec, axis=0, others=()):
    found, uneven = rates((200, 100), [spec, *others])
    return tuple(found[0][axis][2:]), uneven


class RelationTests(unittest.TestCase):
    def test_parent_relations_become_edge_rates(self):
        cases = {("left-left",): (0, 0), ("center-center",): (.5, .5), ("right-right",): (1, 1), ("width",): (0, 1), ("left-center",): (.5, .5), ("left-right",): (1, 1),
                 ("rightext-right",): (0, 1), ("leftext-right",): (1, 0), ("width", "center-center"): (0, 1), ("size",): (0, 1), ("width", "right-right"): (0, 1)}
        for kinds, expected in cases.items():
            with self.subTest(kinds):
                self.assertEqual(edge_rates(one([(kind, False) for kind in kinds])), (expected, []))

    def test_percent_relations_keep_the_proportion(self):
        self.assertEqual(edge_rates(one([("left-left", True)]))[0], (.1, .1))
        self.assertEqual(edge_rates(one([("center-center", True)]))[0], (.2, .2))
        self.assertEqual(edge_rates(one([("leftext-left", True), ("rightext-right", True)]))[0], (.1, .3))
        # A width in percent keeps the difference in proportion too: 40 - 200 grows with the parent.
        self.assertEqual(edge_rates(one([("width", True)]))[0], (0, .2))

    def test_vertical_relations(self):
        self.assertEqual(edge_rates(one([("bottom-bottom", False)]), 1), ((1, 1), []))
        self.assertEqual(edge_rates(one([("height", False), ("middle-middle", False)]), 1), ((0, 1), []))

    def test_pivot_as_anchor(self):
        self.assertEqual(edge_rates(one([("width", False)], pivot=(.5, .5), anchor=True))[0], (0, 1))
        self.assertEqual(edge_rates(one([("center-center", False)], pivot=(.5, .5), anchor=True))[0], (.5, .5))

    def test_siblings_pass_the_change_on(self):
        stretched = dict(position=(0, 0), size=(100, 20), relations=[dict(target=-1, kinds=[dict(kind="width")])])
        self.assertEqual(edge_rates(one([("left-right", False)], target=1), others=[stretched])[0], (1, 1))
        self.assertEqual(edge_rates(one([("center-center", False)], target=1), others=[stretched])[0], (.5, .5))
        self.assertEqual(edge_rates(one([("width", False)], target=1), others=[stretched])[0], (0, 1))
        moving = dict(position=(0, 0), size=(100, 20), relations=[dict(target=-1, kinds=[dict(kind="right-right")])])
        self.assertEqual(edge_rates(one([("rightext-left", False)], target=1), others=[moving])[0], (0, 1))

    def test_relations_in_a_circle_end(self):
        first = one([("left-left", False)], target=1)
        second = dict(position=(0, 0), size=(10, 10), relations=[dict(target=0, kinds=[dict(kind="left-left")]), dict(target=-1, kinds=[dict(kind="right-right")])])
        found, _ = rates((200, 100), [first, second])
        self.assertEqual(found[0][0][2:], [1, 1])

    def test_limits_are_reported_as_uneven(self):
        self.assertEqual(edge_rates(one([("width", False)], limits=dict(minWidth=0, maxWidth=60, minHeight=0, maxHeight=0)))[1], [0])

    def test_groups_carry_their_members(self):
        group = dict(position=(0, 0), size=(60, 60), relations=[dict(target=-1, kinds=[dict(kind="right-right")])], members=(0,))
        self.assertEqual(edge_rates(dict(position=(10, 10), size=(5, 5)), others=[group])[0], (1, 1))

    def test_growth_of_a_text_reaches_siblings_and_the_component(self):
        text = dict(position=(0, 0), size=(50, 20))
        icon = one([("left-right", False)], target=0)
        self.assertEqual(followers((200, 100), [text, icon], [dict(target=0, kinds=[dict(kind="width")])], 0, 0), {-1: (0, 1), 1: (1, 1)})


class AnchorTests(unittest.TestCase):
    def test_fixed_and_stretched_edges(self):
        value, exact = rect([[20, 60, 0, 0], [10, 30, 0, 0]], PARENT, (0, 0))
        self.assertEqual(value, dict(anchorMin=[0, 1], anchorMax=[0, 1], pivot=[0, 1], position=[20, -10], size=[40, 20]))
        value, exact = rect([[20, 180, 0, 1], [70, 90, 1, 1]], PARENT, (.5, .5))
        self.assertEqual(value, dict(anchorMin=[0, 0], anchorMax=[1, 0], pivot=[.5, .5], position=[0, 20], size=[-40, 20]))
        self.assertTrue(exact)

    def test_inside_a_container_that_moves(self):
        holder = [[100, 200, 1, 1], [0, 100, 0, 1]]
        value, exact = rect([[110, 120, 1, 1], [0, 10, 0, 0]], holder, (0, 0))
        self.assertEqual((value["anchorMin"][0], value["position"][0], exact), (0, 10, True))
        self.assertFalse(rect([[110, 120, 0, 0], [0, 10, 0, 0]], holder, (0, 0))[1])


if __name__ == "__main__":
    unittest.main()
