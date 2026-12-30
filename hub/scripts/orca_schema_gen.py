#!/usr/bin/env python3
"""Prototype: derive an Orca settings SCHEMA from upstream PrintConfig.cpp.

Read-only text derivation from upstream source at a given tag. No fork, no patch.
Proves (or disproves) that a complete settings tree can be generated per release.
"""
import re, sys, json, collections

src = open(sys.argv[1], encoding="utf-8", errors="replace").read()

# Each setting is a block starting `def = this->add("key", coType);` and running
# until the next such line.
starts = [(m.start(), m.group(1), m.group(2))
          for m in re.finditer(r'def\s*=\s*this->add\(\s*"([^"]+)"\s*,\s*(co\w+)\s*\)', src)]

def grab(block, pat, cast=None):
    m = re.search(pat, block, re.S)
    if not m:
        return None
    v = m.group(1)
    if cast:
        try:
            return cast(v)
        except Exception:
            return None
    return v

def strlit(block, field):
    # def->label = L("Wall loops");  /  def->label = "foo";
    m = re.search(r'def->%s\s*=\s*(?:L|_L|_u8L)?\(?\s*"((?:[^"\\]|\\.)*)"' % field, block)
    return m.group(1).replace('\\n', ' ').replace('\\"', '"') if m else None

out = {}
for i, (pos, key, ctype) in enumerate(starts):
    end = starts[i + 1][0] if i + 1 < len(starts) else len(src)
    b = src[pos:end]
    d = {"key": key, "type": ctype}
    for f in ("label", "tooltip", "category", "sidetext", "full_label"):
        v = strlit(b, f)
        if v:
            d[f] = v
    mode = grab(b, r'def->mode\s*=\s*(com\w+)')
    if mode:
        d["level"] = {"comSimple": "simple", "comAdvanced": "advanced",
                      "comDevelop": "develop", "comExpert": "expert"}.get(mode, mode)
    for f in ("min", "max", "max_literal"):
        v = grab(b, r'def->%s\s*=\s*(-?[\d.]+)' % f, float)
        if v is not None:
            d[f] = v
    if re.search(r'def->readonly\s*=\s*true', b):
        d["readonly"] = True
    if re.search(r'def->multiline\s*=\s*true', b):
        d["multiline"] = True
    if re.search(r'def->nullable\s*=\s*true', b):
        d["nullable"] = True
    # enums: set_enum<Type>({ {"val", "Label"}, ... })  OR  enum_values.push_back("v")
    ev = re.findall(r'enum_values\.(?:push_back|emplace_back)\(\s*"([^"]*)"', b)
    el = re.findall(r'enum_labels\.(?:push_back|emplace_back)\(\s*(?:L|_L|_u8L)?\(?\s*"((?:[^"\\]|\\.)*)"', b)
    se = re.search(r'set_enum<[^>]*>\s*\(\s*\{(.*?)\}\s*\)\s*;', b, re.S)
    if se:
        pairs = re.findall(r'\{\s*"([^"]*)"\s*,\s*(?:L|_L|_u8L)?\(?\s*"((?:[^"\\]|\\.)*)"', se.group(1))
        if pairs:
            ev = [p[0] for p in pairs] or ev
            el = [p[1] for p in pairs] or el
        else:
            vals = re.findall(r'"([^"]*)"', se.group(1))
            ev = ev or vals
    if ev:
        d["enum_values"] = ev
        if el and len(el) == len(ev):
            d["enum_labels"] = el
    out[key] = d

# handle_legacy(): upstream's own key RENAME map -> our migration table, free.
legacy = {}
hl = re.search(r'PrintConfigDef::handle_legacy\s*\([^)]*\)\s*\{(.*?)\n\}', src, re.S)
if hl:
    body = hl.group(1)
    for m in re.finditer(r'\{\s*"([^"]+)"\s*,\s*"([^"]+)"\s*\}', body):
        legacy[m.group(1)] = m.group(2)
    for m in re.finditer(r'opt_key\s*==\s*"([^"]+)"\s*\)\s*\{?\s*opt_key\s*=\s*"([^"]+)"', body):
        legacy[m.group(1)] = m.group(2)

have = lambda f: sum(1 for d in out.values() if f in d)
print(f"keys                : {len(out)}")
print(f"  with label        : {have('label')}")
print(f"  with tooltip      : {have('tooltip')}")
print(f"  with category     : {have('category')}")
print(f"  with UI level     : {have('level')}")
print(f"  with min          : {have('min')}")
print(f"  with max          : {have('max')}")
print(f"  with enum values  : {have('enum_values')}")
print(f"  with enum labels  : {have('enum_labels')}")
print(f"types               : {dict(collections.Counter(d['type'] for d in out.values()).most_common(8))}")
print(f"levels              : {dict(collections.Counter(d.get('level','-') for d in out.values()))}")
print(f"categories          : {len(set(d.get('category') for d in out.values() if d.get('category')))}")
print(f"legacy renames found: {len(legacy)}")
json.dump({"keys": out, "legacy_renames": legacy}, open("/tmp/pp3/orca-schema.json", "w"), indent=1)
print("wrote /tmp/pp3/orca-schema.json")
