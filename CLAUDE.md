# Claude Code

All working rules live in `AGENTS.md`, shared with every other AI assistant. It is
imported here so Claude Code loads it automatically:

@AGENTS.md

Draft-season guidance is also packaged as a skill (`.claude/skills/draft-season/`), and
in-season guidance as `.claude/skills/weekly-lineups/`. Both point into `docs/`, so the
skills and the docs never disagree.
