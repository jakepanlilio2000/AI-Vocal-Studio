# AI-Vocal-Studio — `.agents/` Skills, Workflows, Session Backup & Project Scaffolding

Extract this archive directly into the root of your repository:
`C:\Users\Administrator\repos\jakepanlilio2000\AI-Vocal-Studio\`

Extracting at the repository root places every file into its target folder without overwriting your project's existing `README.md` or `.NET` source files:

```text
C:\Users\Administrator\repos\jakepanlilio2000\AI-Vocal-Studio\
├── AGENTS.md                                          <-- Root agent rules (Windows + macOS C++20)
├── README_SETUP.md                                    <-- This setup guide (safe to remove after setup)
├── gitignore_additions.txt                            <-- Append these lines to .gitignore
├── .evidence\
│   └── .gitkeep
├── docs\
│   ├── ANTIGRAVITY_PROGRESS.md                        <-- Phase & audit gate status ledger
│   └── ANTIGRAVITY_DECISIONS.md                       <-- Architectural Decision Records (ADRs)
├── models\
│   └── manifest.v1.json                               <-- Sealed model manifest schema (populated in Phase 2/5)
└── .agents\
    ├── README.md                                      <-- Overview of .agents/ structure
    ├── prompts\                                       <-- Place the 16 phase/audit .md files from ZIP #1 here
    ├── skills\
    │   ├── ponytail-token-discipline\SKILL.md
    │   ├── cpp20-crossplatform-pal\SKILL.md
    │   ├── auto-model-downloader\SKILL.md
    │   ├── dsp-audio-invariants\SKILL.md
    │   ├── worker-ndjson-and-libass\SKILL.md
    │   ├── sqlite-trust-and-youtube-pkce\SKILL.md
    │   └── single-step-audit-and-checkpoint\SKILL.md
    ├── workflows\
    │   ├── run-phase.md
    │   ├── run-audit-gate.md
    │   └── resume-from-checkpoint.md
    └── session-backup\
        ├── checkpoint_latest.md
        └── checkpoint_state.json
```

## Quick Start
1. Extract this ZIP into `C:\Users\Administrator\repos\jakepanlilio2000\AI-Vocal-Studio\`.
2. Copy the 16 phase/audit prompt files (`00_MASTER_ORCHESTRATOR_PROMPT.md` .. `15_PHASE_9_CROSSPLATFORM_PACKAGING_AND_RELEASE.md`) into `.agents\prompts\`.
3. Append `gitignore_additions.txt` to your `.gitignore` and remove `gitignore_additions.txt`.
4. Launch `ponytail` in the repo root and execute `.agents\prompts\00_MASTER_ORCHESTRATOR_PROMPT.md`.
