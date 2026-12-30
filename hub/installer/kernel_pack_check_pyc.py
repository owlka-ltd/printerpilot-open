#!/usr/bin/env python3
"""Fail unless every .py under a tree has its compiled .pyc AND every .pyc is hash-based (unchecked).

Usage: kernel_pack_check_pyc.py <tree> <3.11>. Exit 1 and name the first few offenders.

Why the second condition: a timestamp .pyc is valid only while its source keeps the mtime it was compiled against, and the
tree is copied into an app, a disk image and a data folder on the way to a customer. Python itself writes timestamp .pyc files
for whatever it imports before `compileall` starts (the `encodings` modules), and `compileall` then leaves them alone unless
forced. Found: three such files were enough to make a freshly installed kernel "change" the first time it ran.
"""
import os
import sys

root, series = sys.argv[1], sys.argv[2]
tag = "cpython-" + series.replace(".", "")
missing, stale, total = [], [], 0
for dirpath, _dirs, files in os.walk(root):
    for f in files:
        full = os.path.join(dirpath, f)
        if f.endswith(".py"):
            total += 1
            pyc = os.path.join(dirpath, "__pycache__", f"{f[:-3]}.{tag}.pyc")
            if not os.path.isfile(pyc):
                missing.append(full)
        elif f.endswith(".pyc") and os.path.basename(dirpath) == "__pycache__":
            with open(full, "rb") as fh:
                head = fh.read(8)
            if len(head) < 8 or int.from_bytes(head[4:8], "little") != 0b01:      # 0b01 = hash-based, source never re-checked
                stale.append(full)
print(f"{total - len(missing)} of {total} modules have bytecode; {len(stale)} bytecode files are not hash-based")
for m in missing[:5]:
    print("  no bytecode:", m)
for m in stale[:5]:
    print("  not hash-based:", m)
sys.exit(1 if (missing or stale) else 0)
