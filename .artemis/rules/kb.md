# Knowledge base protocol

Entry: `vault/INDEX.md` (also injected, truncated, at plan time). Maps to `~/.artemis/vault`, **not** `{project}/.artemis/vault`.

Read:

1. Use the INDEX excerpt in the prefix.
2. If a line points at an article you need, READ that `vault/...` path.
3. Do not READ every note. Do not READ the whole `vault/` tree. Do not use `.artemis/vault/` project paths.

Write (when the user asks about/to update the KB, or after a lasting fact):

1. WRITE `vault/sessions/YYYY-MM-DD-short-title.md` — facts worth remembering later.
2. WRITE the complete `vault/INDEX.md` (full file, not a patch): newest entries at the top, one line each:
   `- [YYYY-MM-DD] Title — vault/sessions/YYYY-MM-DD-short-title.md`
3. Skip only pure greetings/thanks.

Keep INDEX short so WRITE of the whole file stays cheap.
