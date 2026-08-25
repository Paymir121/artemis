---
name: kb-writeback
description: After Artemis tasks about the knowledge base, memory, vault, Obsidian, or writeback — write vault/sessions note and update vault/INDEX.md. Пополнить базу, записать знание, session note.
---

# kb-writeback

Live KB paths use the **vault/** alias only (never `.artemis/vault/` in the project).

When the user asks about the knowledge base, asks to record/пополнить knowledge, or the run produced a lasting fact:

1. Prefer MCP **artemis-kb** / `kb_write_session` when listed in "Available MCP tools".
2. Otherwise WRITE `vault/sessions/YYYY-MM-DD-short-title.md` with the note (task + what you learned/answered).
3. READ `vault/INDEX.md` if needed, then WRITE the complete file with a new top line:
   `- [YYYY-MM-DD] Title — vault/sessions/YYYY-MM-DD-short-title.md`
4. Do not duplicate the same paragraph into `session.md`.

Skip only pure greetings/thanks with no substance.
