# Model-Tiering & Delegation Rules

Match subagent model capability to task effort and risk so fast models handle mechanical work and frontier models stay focused on architecture, subtle bugs, and high-stakes review.

## Capability Tiers

Map each tier to whatever models are available in your host tool (Claude Code, Antigravity, Kiro, etc.):

| Tier | Typical examples | Best for |
| :--- | :--- | :--- |
| **Fast** | Haiku, Flash, host fast subagent | Read-only codebase recon, log/status checks, simple mechanical edits |
| **Standard** | Sonnet, host standard coding model | Feature implementation, bugfixes, tests, refactors, routine PR review |
| **Frontier** | Opus, host top reasoning model | Architecture, security/concurrency review, ambiguous root-cause debugging |

## Dispatch Matrix

| Task type | Default tier | Guidelines |
| :--- | :--- | :--- |
| **Recon** (search, trace, summarize) | **Fast** | Read-only; return file paths, symbols, and concise findings |
| **Tiny inline edit (`<= 15` lines)** | Current session | Do directly without spawning a subagent |
| **Small bounded edit (`16–120` lines)** | **Standard** | Clear spec + targeted test verification |
| **Medium / Large feature** | **Standard** (parallel) | Split into file-disjoint subagents; verify with tests after integration |
| **Routine review / lint / tests** | **Standard** | Check correctness, edge cases, and test coverage |
| **Deep review / Architecture / Security** | **Frontier** | Design tradeoffs, concurrency/auth/data-loss risks, hard bugs |

## Guardrails

1. **Frontier designs & reviews; Standard implements:** Avoid spending top-tier reasoning quota on routine multi-file implementation when a Standard coding subagent can execute a clear spec.
2. **2× failure escalation:** If a Fast or Standard subagent fails the same task twice (or hits an ambiguous architectural blocker), escalate one tier rather than retrying blindly.
3. **File-disjoint parallelism:** Only fan out parallel write subagents when their target files do not overlap; otherwise run sequentially or in isolated worktrees.
