---
name: kb-index
description: Read Artemis Obsidian knowledge base INDEX and articles on demand. Vault, база знаний, индекс, notes, past decisions, Obsidian.
---

# kb-index

The plan prefix already contains a truncated live INDEX (`vault/` → `~/.artemis/vault`). Treat that as enough unless the user asks about past decisions or the excerpt is clearly missing the topic.

Then:

1. Prefer MCP server **artemis-kb** when it appears in "Available MCP tools": `kb_index` for INDEX, `kb_read` for one article, `kb_write_session` to record a session note.
2. Otherwise READ `vault/INDEX.md` if you need the rest of the index — never `.artemis/vault/INDEX.md` in the project tree (install stub).
3. READ only the article paths listed there that match the task.
4. Never inject or concatenate the whole vault.
