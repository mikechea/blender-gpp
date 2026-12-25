# blender-gpp

Prompt-to-3D-asset agents built on a headless Blender MCP server. See `docs/plan.md` for the architecture, decisions, and roadmap, and `docs/design/` for design docs with trade-offs.

## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues for mikechea/blender-gpp (private), managed with the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: needs-triage, needs-info, ready-for-agent, ready-for-human, wontfix. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

### AFK implement

When a GitHub issue is labeled `ready-for-agent`, a webhook automation starts a cloud agent for that issue. Implement it with `/implement`, open a pull request, keep CI green, and merge after review. Treat the issue's acceptance criteria as the pre-agreed TDD seams. See `.cursor/skills/implement/SKILL.md`.
