# project-journal

A local, append-only project work-log organized as an OKR tree:
**Project → Objective(O) → KR → Todo → append-only progress updates.**

The point is continuity and reflection: every progress note is *appended* to an
immutable log, so months later you can replay "what did I actually do on this?"
and get the full story back — in order, with dates.

## Layout
- `SKILL.md` — full usage guide (commands, natural-language mapping, import format)
- `scripts/journal.py` — the single CLI tool; data lives under `~/files/project-journal/`
- `data/` — an example project (identifiers desensitized)

## Quick start
```bash
export SKILL_DIR=/path/to/this/repo
python3 "$SKILL_DIR/scripts/journal.py" new-project "My Project"
python3 "$SKILL_DIR/scripts/journal.py" show "My Project"
```

> Note: the `data/` folder is a desensitized sample for reference only.
