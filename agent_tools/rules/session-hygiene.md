# Session Hygiene & Fresh-Chat Handoff

Long-running agent sessions degrade in accuracy and burn context window tokens after compaction or topic drift. Rotate to a fresh chat at clean boundaries with a compact handoff.

## When to Suggest a Fresh Chat

Proactively recommend starting a new session when any of these occur:

1. **Post-compaction:** Context was compacted/summarized and new implementation work is starting.
2. **Phase or topic pivot (`>= 8–12` turns):** Moving from research/planning to a separate feature, PR, or unrelated bugfix.
3. **Turn ceiling (`~25` turns):** Even on the same topic, long histories accumulate stale diffs and tool output.

## Handoff Format

When recommending a rotation, provide a short copy-paste block for the next session and state what to do with the old chat:

```markdown
🔄 **Start Fresh Chat**

**Goal:** <1–2 sentence objective>
**State:** Branch `<branch>` (commit `<sha>`), PR/Issue `#<num>` if applicable.
**Done:** <bulleted summary of completed changes & verified tests>
**Next:** <exact next step to execute>
**Key files:** `<path1>`, `<path2>`

**Old chat:** Safe to archive/close (or: keep open until `<background task>` finishes).
```

## Background-Task Check

Before telling the user an old chat is safe to close, check whether any background builds, test runs, servers, or subagents are still active in that session.
