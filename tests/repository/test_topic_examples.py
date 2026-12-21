"""The examples in the topic about code recovery are what GREA really produces.

The functions were written for that topic and compiled with `clang -arch arm64 -Os -fno-unroll-loops -fno-vectorize`:

    int Damage(int attack, int defense) { int d = attack - defense; if (d < 1) d = 1; return d; }
    int Pay(int coins, int price, int count) { int cost = price * count; if (coins < cost) return coins; return coins - cost; }
    int Sum(int n) { int s = 0; for (int i = 1; i <= n; i++) { if (i % 3 == 0) s += i; else s -= 1; } return s; }
"""
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
import pytest

from grea.recovery.code.arm64.lowering import Lowerer
from tests.recovery.code.arm64.test_methods import Layout, definition

ROOT = Path(__file__).resolve().parents[2]
TOPICS = ('docs/专题/恢复CSharp代码.md', 'docs/en/topics/code-recovery.md')
EXAMPLES = {
    'Damage': (2, '4b010008 7100051f 1a9fc500 d65f03c0',
               'return (int)((((@p0 - @p1) > 1) ? (uint)((@p0 - @p1)) : (0u + 1u)));'),
    'Pay': (3, '1b017c48 6b08001f 1a88b3e8 4b080000 d65f03c0',
            'return (int)((uint)((uint)(@p0) - ((@p0 < (@p2 * @p1)) ? 0u : (uint)((@p2 * @p1)))));'),
    'Sum': (1, '7100041f 5400022b 52800008 52800029 1280000a 5295556b 72b5554b 9bab7d2c d361fd8c 0b0c058c 2b0c015f 5a9f012c 0b080188 '
               '11000529 5100054a 51000400 35fffee0 14000002 52800008 aa0803e0 d65f03c0',
            '(uint)((ulong)((ulong)((ulong)(v4) * (ulong)(2863311531u)) >> (int)(33UL)))'),
}


@pytest.mark.parametrize('name', EXAMPLES)
def test_recovered_code_in_the_topic_is_the_real_output(name):
    parameters, words, shown = EXAMPLES[name]
    code = b''.join(int(word, 16).to_bytes(4, 'little') for word in words.split())
    instructions = [(address, op, rest) for address, _, op, rest in Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(code, 0x1000)]
    body = '\n'.join(Lowerer(Layout(), 0, definition(name=name, inputs=('int',) * parameters), instructions, {}, ()).lower())
    assert shown in body
    for topic in TOPICS:
        assert shown in (ROOT / topic).read_text(encoding='utf-8')
