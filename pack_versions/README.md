# pack_versions

Installed copies of an agent pack, one folder per version: `pack_versions/<agent>/<MAJOR.MINOR.PATCH>/`.
Each holds the pack files (rules, tuning, sim_rules, skills and their scripts, cards, templates), its `manifest.json`
(a SHA-256 for every file) and `stage.json` (who installed it, from where, why). A version is read-only once installed:
promote refuses one whose files changed since.

Brand data never lives here. It stays in `clients/<brand>/`. A brand runs the version named by `pack_version` in its
`workspace.yaml` (no pin = the working copy in `agents/<agent>/`), so moving a brand from 1.0.0 to 1.0.1, replaying its
last tasks on the new version, or rolling back only rewrites that pointer: the warehouse, memory, ledger, keys and
outputs are never touched.

    python -m core.pack upgrade <agent> --stage --version 1.0.1 [--from DIR]   install
    python -m core.pack stage <brand> 1.0.1                                     stage for one brand
    python -m core.pack replay-eval <brand> --last-n 10                         shadow-replay staged vs active, scorecard
    python -m core.pack promote <brand> 1.0.1 --why "..."                       needs a replay that does not say hold
    python -m core.pack rollback <brand> --why "..."                            back to the version before

Git ignores everything here but this README.
