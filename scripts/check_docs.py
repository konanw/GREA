#!/usr/bin/env python3
"""Check local Markdown links/anchors in public source, excluding local caches."""
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from grea.features.system.check_skill import heading_ids, without_fences
from grea.contracts import catalog
from grea.features.catalog import core_owners
from check_skill_closure import check as check_skill_closure


def operation_table():
    CORE_MODULE = core_owners()
    rows = ["<!-- operations:start -->", "| CLI / MCP 操作 | 契约描述 |", "| --- | --- |"]
    rows += ["| `" + "grea " + CORE_MODULE[item["name"]] + " " + item["name"].replace("_", "-") + "` / `" + item["name"] + "` | " + item["description"].replace("|", "\\|") + " |" for item in catalog()]
    return "\n".join(rows + ["<!-- operations:end -->"])


def check(root):
    root=Path(root).resolve()
    errors=[];count=0;documents=0
    for directory, dirs, files in os.walk(root):
        dirs[:]=[d for d in dirs if not d.startswith('.') and d not in {'__pycache__','node_modules','Library','Temp','dist','Build','build'} and not (d=='outputs' and Path(directory)==root)]  # outputs/ is where the documented commands write; Git ignores it.
        for name in files:
            if not name.endswith('.md'):continue
            p=Path(directory)/name;documents+=1
            for raw in re.findall(r'\]\((<[^>]+>|[^\s)]+)\)',without_fences(p.read_text(encoding='utf-8'))):
                target=raw.strip('<>');url=urlsplit(target)
                if url.scheme or url.netloc:continue
                path=(p.parent/unquote(url.path)).resolve() if url.path else p.resolve();count+=1
                item={'file':str(p.relative_to(root)),'target':target}
                if root not in path.parents and path!=root:errors.append(dict(item,code='outside_source'))
                elif not path.exists():errors.append(dict(item,code='missing_target'))
                elif url.fragment and path.is_file() and path.suffix=='.md' and unquote(url.fragment) not in heading_ids(path.read_text(encoding='utf-8')):errors.append(dict(item,code='missing_anchor'))
    api = Path(root)/'docs/接口与证据说明.md'
    if api.exists() and operation_table() not in api.read_text(encoding='utf-8'):
        errors.append({'file':'docs/接口与证据说明.md','code':'operation_catalog_drift'})
    if (root/'plugin/skills/grea/SKILL.md').is_file():
        errors.extend(dict(item, check='skill_closure') for item in check_skill_closure(root/'plugin/skills')['errors'])
    skill_examples = 0
    if (root/'src/grea/compat/recover_cli.py').is_file() and (root/'plugin/skills').is_dir():
        from check_skill_commands import check as check_examples
        examples = check_examples(root/'plugin/skills')
        skill_examples = examples['examples']
        errors.extend(dict(item,check='skill_command_examples') for item in examples['errors'])
    return {'ok':not errors,'documents':documents,'skillCommandExamples':skill_examples,'localLinks':count,'errors':errors,'scope':'Local links/anchors only; external URLs not fetched.'}


if __name__=='__main__':
    if '--write-catalog' in sys.argv:
        api=ROOT/'docs/接口与证据说明.md'
        api.write_text(re.sub(r'<!-- operations:start -->.*?<!-- operations:end -->',lambda _:operation_table(),api.read_text(encoding='utf-8'),flags=re.S), encoding='utf-8', newline='\n')
    result=check(ROOT);print(json.dumps(result,ensure_ascii=False,indent=2));raise SystemExit(0 if result['ok'] else 1)
