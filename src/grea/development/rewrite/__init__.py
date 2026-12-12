"""Full-rewrite scheduling: plan items from an exported Unity project, run rewrite agents on isolated code
copies, verify and rework them, merge accepted items into one integration copy and apply it to the project.

Agents are external command-line programs (Codex CLI by default); GREA does not bundle them. Compilation is a
static gate; behavior is verified afterwards with Unity probes outside this module.
"""

ASSETS = 'plugin/skills/grea-develop/assets/full-rewrite'
SPEC = 'plugin/skills/grea-develop/references/遗留层功能的按需改写.md'
