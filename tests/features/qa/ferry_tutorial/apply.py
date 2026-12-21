#!/usr/bin/env python3
"""Make the changes of the tutorial (docs/教程) in a project of Firefly Ferry, so that a test can run what a reader types.

    uv run python tests/features/qa/ferry_tutorial/apply.py --project PROJECT [--until window|save|test]

The files beside this script are the ones the tutorial shows; tests/features/qa/test_ferry_tutorial.py compares them.
"""
import argparse
from pathlib import Path
import shutil

HERE = Path(__file__).resolve().parent
SCRIPTS = 'Assets/Game/Scripts/'
CHAPTERS = ('window', 'save', 'test')
# chapter: files to copy, then lines to add: (file, the line before, the new text).
FILES = {
    'window': {'JournalWindow.cs': SCRIPTS + 'Presentation/Windows/JournalWindow.cs', 'MakeJournal.cs': 'Assets/Game/Editor/MakeJournal.cs'},
    'save': {'JournalWindow.gift.cs': SCRIPTS + 'Presentation/Windows/JournalWindow.cs', 'GameSession.Journal.cs': SCRIPTS + 'Gameplay/GameSession.Journal.cs',
             'JournalTests.cs': 'Assets/Game/Tests/EditMode/JournalTests.cs'},
    'test': {'journal.json': 'Tools/QA/scenarios/journal.json', 'journal-restart.json': 'Tools/QA/scenarios/journal-restart.json', 'journal-suite.json': 'Tools/QA/journal-suite.json'},
}
LINES = {
    'window': [
        (SCRIPTS + 'Presentation/FerryWindow.cs', 'Conflict, Rank }', 'Conflict, Rank, Journal }'),
        (SCRIPTS + 'Presentation/FerryWindow.cs', 'WindowName.Shop, WindowName.Settings })', 'WindowName.Shop, WindowName.Settings, WindowName.Journal })'),
        (SCRIPTS + 'Presentation/Windows/HomeWindow.cs', 'codex, settings, idle, cloud;', 'codex, settings, idle, cloud, journal;'),
        (SCRIPTS + 'Presentation/Windows/HomeWindow.cs', 'Bind(cloud, () => App.Open(WindowName.Cloud));', 'Bind(cloud, () => App.Open(WindowName.Cloud)); Bind(journal, () => App.Open(WindowName.Journal));'),
        ('Assets/Game/Content/Labels/zh.json', '"home.sail": "出航",', '"home.sail": "出航",\n "journal.title": "航海日志",\n "journal.short": "日志",\n "journal.text": "出航 {0} 次\\n通过 {1} 关\\n拿到 {2} 颗星",\n "journal.take": "收下登船礼",'),
        ('Assets/Game/Content/Labels/en.json', '"home.sail": "Set sail",', '"home.sail": "Set sail",\n "journal.title": "Journal",\n "journal.short": "Journal",\n "journal.text": "Crossings: {0}\\nLevels won: {1}\\nStars: {2}",\n "journal.take": "Take the gift",'),
    ],
    'save': [
        (SCRIPTS + 'Domain/Player/PlayerState.cs', '// Products that are bought once.', '// Products that are bought once.\n        public bool welcomed;                               // The gift of the journal was taken.'),
    ],
    'test': [],
}


def apply(project, until='test'):
    project = Path(project)
    for chapter in CHAPTERS[:CHAPTERS.index(until) + 1]:
        for name, place in FILES[chapter].items():
            shutil.copyfile(HERE / name, project / place)
        for name, before, after in LINES[chapter]:
            path = project / name
            text = path.read_text(encoding='utf-8')
            if text.count(before) != 1:
                raise SystemExit(f'{name}: {before!r} is there {text.count(before)} times; the sample changed, so the tutorial must too')
            path.write_text(text.replace(before, after), encoding='utf-8', newline='\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project', required=True, type=Path)
    parser.add_argument('--until', choices=CHAPTERS, default=CHAPTERS[-1])
    args = parser.parse_args()
    apply(args.project, args.until)
