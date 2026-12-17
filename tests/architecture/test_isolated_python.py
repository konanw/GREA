"""`python -I` drops PYTHONUTF8, so each isolated launch must ask for UTF-8 itself.

Without it a worker on Windows reads its UTF-8 job file in the system code page and fails for every path outside it."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def isolated_launches(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.List):
            words = [item.value if isinstance(item, ast.Constant) else None for item in node.elts]
            if '-I' in words and words[words.index('-I') + 1] in ('-B', '-X'):
                yield node.lineno, words


def test_isolated_python_processes_use_utf8():
    found = [(path.relative_to(ROOT).as_posix(), line, words) for path in sorted((ROOT / 'src').rglob('*.py'))
             for line, words in isolated_launches(ast.parse(path.read_text(encoding='utf-8')))]
    assert len(found) >= 15
    assert not [(path, line) for path, line, words in found if 'utf8' not in words]
