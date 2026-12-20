# SEO Assist repository guidelines

The public name is **SEO Assist** and the product domain is `seo-assist.pro`. The current build is for local use only. Do not relax access restrictions or enable paid integrations by default.

## Language requirements

- Write all Git commit subjects and bodies in English only.
- Write `README.md` and all other repository documentation in English only.

## Commit only the finished work

- Keep interim plans, source and experimental prompts, drafts, notes, session logs, subagent output, temporary scripts, exports, and verification screenshots outside the repository or in the ignored `.agent-work/` and `artifacts/` directories. Do not commit agent tool state (`.pi/`, `.claude/`, `.codex/`, or other working directories).
- Do not force-add files from these directories (`git add -f`). Before committing, check `git status --short` and `git diff --cached --name-only`. `.gitignore` does not remove already tracked files from the index.
- This rule does not apply to finished code, tests and fixtures, the README, `AGENTS.md`, maintained documentation under `docs/`, or prompts used by the application. Do not hide them with broad ignore patterns.
- Keep local development secrets only in `.env`. Use variable names and safe defaults in `.env.example`. Do not copy keys, full URLs containing keys, or private data into Git, logs, or work artifacts.
