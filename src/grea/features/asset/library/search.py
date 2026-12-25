"""Find assets in an index by words and by what is known about them."""
from grea.features.asset.library.config import UNSORTED, folded

MOST = 200
_RANGES = dict(min_triangles="triangles>=?", max_triangles="triangles<=?", min_seconds="seconds>=?", max_seconds="seconds<=?", min_bones="bones>=?", min_size="max(width,height)>=?",
               max_size="max(width,height)<=?")
_SHOWN = ("id", "path", "kind", "category", "name", "package", "original", "width", "height", "vertices", "triangles", "bones", "textures", "clips", "seconds", "bytes", "problem")


def spellings(config, word):
    """What is looked for when somebody asks for ``word``: itself, and the words the configuration gives for it or for a part of it."""
    word = folded(word)
    parts = [word] if word in config.synonyms else sorted((known for known in config.synonyms if known in word), key=len, reverse=True)[:3]
    return list(dict.fromkeys([word, *(part for part in parts), *(other for part in parts for other in config.synonyms[part])]))[:40]


def _contains(word):
    # The index knows every three letters in a row; shorter words are looked for in the text itself.
    if len(word) >= 3:
        return "id IN (SELECT rowid FROM words WHERE words MATCH ?)", '"' + word.replace('"', '""') + '"'
    return "id IN (SELECT asset FROM texts WHERE instr(text,?)>0)", word


def shown(row):
    return {key: row[key] for key in _SHOWN if row[key] not in (None, "") and not (key in ("clips", "bones") and not row[key])}


def search(index, words="", kinds=(), categories=(), package=None, textured=None, animated=None, limit=20, offset=0, **ranges):
    where, values, looked = [], [], {}
    for word in words.split()[:8]:
        looked[word] = spellings(index.config, word)
        parts = [_contains(spelling) for spelling in looked[word]]
        where.append("(" + " OR ".join(sql for sql, _ in parts) + ")")
        values += [value for _, value in parts]
    for column, wanted in (("kind", kinds), ("category", categories)):
        if wanted:
            where.append(f"{column} IN ({','.join('?' * len(wanted))})")
            values += wanted
    if package:
        where.append("instr(package,?)>0")
        values.append(package)
    if textured is not None:
        where.append("textures>0" if textured else "coalesce(textures,0)=0")
    if animated is not None:
        where.append("clips>0" if animated else "clips=0")
    for name, value in ranges.items():
        if value is not None:
            where.append(_RANGES[name])
            values.append(value)
    condition = " WHERE " + " AND ".join(where) if where else ""
    # A word in the name counts more than one in the path of the package.
    near = [spelling for spellings_ in looked.values() for spelling in spellings_]
    order = "(" + "+".join(["instr(lower(name),?)>0"] * len(near)) + ") DESC, " if near else ""
    found = "assets"
    if where:  # what is found is worked out once, for the number, the page and the groups
        index.database.execute("DROP TABLE IF EXISTS temp.found")
        index.database.execute("CREATE TEMP TABLE found AS SELECT id, kind, category, name, textures FROM assets" + condition, values)
        found = "temp.found"
    total = index.rows(f"SELECT count(*) FROM {found}")[0][0]
    page = [row[0] for row in index.rows(f"SELECT id FROM {found} ORDER BY {order}coalesce(textures,1)>0 DESC, id LIMIT ? OFFSET ?", [*near, max(1, min(limit, MOST)), max(0, offset)])]
    rows = [index.rows("SELECT * FROM assets WHERE id=?", (number,))[0] for number in page]
    groups = index.rows(f"SELECT kind, category, count(*) AS assets FROM {found} GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20")
    return dict(total=total, results=[shown(row) for row in rows], groups=[dict(group) for group in groups], searchedFor={word: found for word, found in looked.items() if len(found) > 1},
                index=index.freshness(rows))


def details(index, name, limit=100):
    """Everything the index knows about one asset, with what it uses and what uses it."""
    row = index.asset(name)
    uses = index.rows("SELECT links.target AS path, assets.id AS id, assets.kind AS kind FROM links LEFT JOIN assets ON assets.path=links.target WHERE links.asset=? LIMIT ?",
                      (row["id"], limit))
    users = index.rows("SELECT assets.id AS id, assets.path AS path, assets.kind AS kind FROM links JOIN assets ON assets.id=links.asset WHERE links.target=? LIMIT ?", (row["path"], limit))
    clips = index.rows("SELECT name, seconds FROM clips WHERE asset=? LIMIT ?", (row["id"], limit))
    return dict(shown(row), file=str(index.root / row["path"]), uses=[dict(path=use["path"], **(dict(id=use["id"], kind=use["kind"]) if use["id"] else dict(missing=True))) for use in uses],
                usedBy=[dict(user) for user in users], animations=[dict(clip) for clip in clips], provenance=index.config.provenance(row["text"]), index=index.freshness([row]))


def overview(index):
    kinds, categories = ({row[0]: row[1] for row in index.rows(f"SELECT {column}, count(*) FROM assets GROUP BY 1 ORDER BY 2 DESC")} for column in ("kind", "category"))
    return dict(root=str(index.root), counts=index.meta["counts"], kinds=kinds, categories=categories, unsorted=categories.get(UNSORTED, 0), index=index.freshness())
