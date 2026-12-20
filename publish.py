#!/usr/bin/env python3
"""Add a finished job to data/index.json (the website reads this file)."""
import json, os, sys, time
from pathlib import Path

repo, tag = os.environ["GITHUB_REPOSITORY"], sys.argv[1]
meta = json.loads(Path("output/clips.json").read_text())
base = f"https://github.com/{repo}/releases/download/{tag}/"
for c in meta["clips"]:
    c["url"] = base + c["file"]
entry = {"id": tag, "created": int(time.time()), "title": meta["title"],
         "source": meta["url"], "clips": meta["clips"]}

p = Path("data/index.json")
idx = json.loads(p.read_text()) if p.exists() else {"videos": []}
idx["videos"] = [entry] + [v for v in idx["videos"] if v["id"] != tag]
p.write_text(json.dumps(idx, indent=1))
