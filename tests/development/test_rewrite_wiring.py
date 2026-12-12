"""The exported component wiring splits into one file per feature folder without changing what is registered."""
import re
import tempfile
import unittest
from pathlib import Path

from grea.development.rewrite import wiring

GLUE = '''using System;
using Components = Grea.Presentation.Components;

namespace Grea
{
    public static class NativeFieldOwners
    {
        static bool prepared;

        internal static void Prepare()
        {
            if (prepared) return;
            prepared = true;
            Components.SourceServices.Current = null;
            NativeMethodForwards.Shop_buy = (self, args) => (object)Components.Shop.buy(self);
            NativeMethodForwards.Bag_open = (self, args) => { Components.Bag.open(self); return null; };
            NativeMethodForwards.Ledger_add = (self, args) => (object)Components.Ledger.add(self);
        }

        internal static void Install(Profile host)
        {
            Prepare();
            Class<Components.Shop>(host, "aaaaaaaaaaaaaaaaaaaaaaa", "Shop", k =>
            {
                Value<Components.Shop>(k, "price", c => c.price, (c, v) => c.price = v);
            });
            Components.Unknown.Bind(
                value => value);
            Class<Components.Bag>(host, "bbbbbbbbbbbbbbbbbbbbbbb", "Bag", k =>
            {
                Flag<Components.Bag>(k, "open", c => c.open, (c, v) => c.open = v);
            });
            MethodValue("aaaaaaaaaaaaaaaaaaaaaaa", "buy", 0, (self, args) => NativeMethodForwards.Shop_buy(self, args));
            Dispatched("bbbbbbbbbbbbbbbbbbbbbbb", "open");
            OwnConstructor(host, "aaaaaaaaaaaaaaaaaaaaaaa", c => ((Components.Shop)c).__construct());
        }
    }
}
'''


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


class WiringSplitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        scripts = self.root / 'Assets/Game/Scripts'
        write(self.root / wiring.GLUE, GLUE)
        write(scripts / 'Presentation/ShopFront/Shop.cs', 'class Shop {}')
        write(scripts / 'Presentation/Inventory/Bag.cs', 'class Bag {}')
        write(scripts / 'Gameplay/Accounts/AccountsFlow.cs', 'class AccountsFlow {}')
        write(scripts / 'Presentation/Components/Records/Ledger.cs',
              'using Grea.Gameplay.Accounts; class Ledger { void A() { Grea.Gameplay.Accounts.AccountsFlow.Run(); } }')

    def tearDown(self):
        self.tmp.cleanup()

    def test_statements_move_to_their_folders_and_order_is_kept(self):
        result = wiring.split(self.root)
        self.assertEqual(result['folders'], 3)
        shop = (self.root / wiring.wiring_path('ShopFront')).read_text()
        self.assertIn('static void Prepare_ShopFront()', shop)
        self.assertIn('Class<Components.Shop>', shop.split('InstallClasses_ShopFront')[1].split('InstallMembers_ShopFront')[0])
        self.assertIn('OwnConstructor(host, "aaaaaaaaaaaaaaaaaaaaaaa"', shop.split('InstallMembers_ShopFront')[1])
        # A record entry's wiring follows the feature folder it forwards to.
        self.assertIn('Components.Ledger.add', (self.root / wiring.wiring_path('Accounts')).read_text())
        self.assertTrue((self.root / (wiring.wiring_path('Accounts') + '.meta')).is_file())
        main = (self.root / wiring.GLUE).read_text()
        self.assertIn('public static partial class NativeFieldOwners', main)
        self.assertNotIn('Class<Components.', main)
        self.assertIn('Components.SourceServices.Current = null;', main)
        install = main.split('internal static void Install(Profile host)')[1]
        order = [m for m in re.findall(r'(Prepare\(\);|InstallClasses_\w+|Components\.Unknown\.Bind|InstallMembers_\w+)', install)]
        # Every folder's classes register before any member; the unowned statement stays between them.
        self.assertEqual(order[0], 'Prepare();')
        self.assertTrue(all(o.startswith('InstallClasses') for o in order[1:4]), order)
        self.assertEqual(order[4], 'Components.Unknown.Bind')
        self.assertTrue(all(o.startswith('InstallMembers') for o in order[5:]), order)

    def test_split_refuses_to_run_twice(self):
        wiring.split(self.root)
        with self.assertRaises(Exception):
            wiring.split(self.root)


if __name__ == '__main__':
    unittest.main()
