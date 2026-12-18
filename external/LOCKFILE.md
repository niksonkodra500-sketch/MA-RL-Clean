# External agent codebase lockfile (verified checkout snapshot)

These public repositories are checked out as shallow source references at the exact
commits below. Each pinned revision has a root MIT `LICENSE`; the listed Python-file
counts match the current checkout. The authorization gate requires the recorded
upstream URL and commit to match the registry and each checkout's Git `HEAD`, and
requires a root license file. The external programs have not been installed or run;
registry access remains `install` or `study`, and `agent_codebase.py run` does not
execute external entries. Separate assets and dependencies may have their own terms.

| id | upstream | pinned commit | root license | Python files | access |
|----|----------|---------------|--------------|--------------|--------|
| mpe2 | https://github.com/Farama-Foundation/MPE2 | `1484f09e7d1516aa5a7fef926137c6dbfb80c953` | LICENSE (MIT) | 42 | install |
| viper | https://github.com/marmotlab/ViPER | `907d04101b7241385e8ea08f39f41479d5d1eea6` | LICENSE (MIT) | 15 | study |
| hide-and-seek-env | https://github.com/openai/multi-agent-emergence-environments | `bafaf1e11e6398624116761f91ae7c93b136f395` | LICENSE (MIT) | 55 | study |

Not cloned: thu-uav/Multi-UAV-pursuit-evasion (~75 MB repo + Isaac Sim 2022.2
runtime unavailable in this environment) — see alpha_stealth_access.md U4/ref.
