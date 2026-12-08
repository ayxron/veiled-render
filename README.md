# GitHub Actions Render Kit — Veiled Truths

A free render farm for our ffmpeg finishing work, built on GitHub
Actions. Prepared 2026-12-08 on Wingko's direction. **Status: kit ready,
waiting for the GitHub account** (Wingko is creating one, as he did for
Kaggle). Nothing here needs the account until the "Setup" section below.

## What this gives us

- **A 4-vCPU Linux runner per job** (`ubuntu-latest`), versus this VM's
  guaranteed 1.5 CPU + 6 GB RAM shared with noisy neighbours. ffmpeg
  gets `-threads 4` there instead of `-threads 2` here.
- **Parallelism that pays** (AGENTS.md rule): while the runner renders,
  the local machine is free for VO synthesis, transcription, research —
  the two queues stop colliding on local RAM.
- **Free for public repositories**: standard GitHub-hosted runners cost
  nothing on public repos. CPU only — there is no GPU there either; the
  win is cores and isolation, not acceleration.

The kit mirrors the local standard finisher
(`~/workspace/quiblo/tools/pipeline/finish.py`): same mix recipe, same
loudnorm (−14 LUFS), same house subtitles. The local pipeline stays the
default until the comparison test at the bottom of this file proves
Actions faster **end-to-end** (upload + queue + render + download),
not just faster at encoding.

## ⚠️ The public-repo rule — read before committing anything

A public repo means **every file in it is visible to the whole
internet**, forever (even after deletion, assume it was copied).
Therefore:

- ONLY non-sensitive production assets may be committed: finished
  segment clips, VO `.wav`s, subtitle files, job recipes. These are
  parts of videos we publish publicly anyway.
- NEVER commit: credentials or tokens of any kind, account details,
  unreleased strategy/research notes, personal files, anything from
  `~/memory`, `~/workspace/user`, or the Secure Vault. If in doubt,
  leave it out and ask.
- GitHub cannot store a file over **100 MB** in a normal push. Keep
  per-file assets under that (our Shorts segments/VOs are far below
  it). Large masters stay in the workspace, always.

## How a render works

```
jobs/<job-name>/
  job.json      <- the recipe (steps below)
  seg*.mp4      <- assets the recipe names
  vo.wav, bed.wav, subs.ass ...
        |
        v   Actions -> Run workflow -> job name + stage
  render.py executes the steps on the runner
        |
        v
  Artifact "<job>-<stage>" : final.mp4, web copy, render.log
```

`job.json` steps (executed in order; outputs land in `out/`):

| Step | What it does |
|---|---|
| `concat` | Join segment files. Without `normalize`: stream-copy (`-c copy`, near-instant). With `normalize {width,height,fps}`: scale/crop/fps each segment to one size, then join (same as finish.py). |
| `mix_audio` | VO + optional bed. Bed is sidechain-ducked under the VO (house defaults: threshold 0.02, ratio 8, attack 40, release 400; `bed_volume` 0.9). VO-only if `bed` is omitted. No loudnorm here. |
| `finish` | Burn an optional `.ass` subtitle file, trim picture to the audio clock, loudnorm to −14 LUFS / TP −1.5 / LRA 11, encode. Loudnorm is applied once but measured in two passes (analysis + linear application) — a deliberate upgrade over finish.py's single pass, which landed ≈1.2 dB under target in testing; the kit's Mars dry-run output measured −14.6 LUFS / TP −1.1. |
| `webcopy` | Small preview encode (default CRF 30, veryfast) — the copy Wingko reviews. |

Stage decides the encode effort everywhere: **draft** = preset
veryfast, CRF 26 · **final** = preset medium, house CRF (17 finish /
16 normalize). Any step may override `crf`/`preset` in its own JSON.

A worked example with the real Mars narrated recipe is in
[`examples/mars-narrated-v3/`](examples/mars-narrated-v3/ASSEMBLE.md).

## Limits (per GitHub's documentation)

- Job runtime: up to **6 hours** on GitHub-hosted runners; this
  workflow caps itself at 120 minutes so failures surface early.
- Artifacts: kept at most **90 days**; download what you keep. Artifact
  storage on free plans is finite — clear old artifacts from the repo's
  Actions tab when they pile up.
- Per-file git limit: **100 MB** (see the public-repo rule above).
- Minutes: unlimited for standard runners on **public** repos at the
  time of writing; private repos get a small free monthly allowance —
  one more reason this kit assumes a public repo.
- Runner spec can change; the workflow prints `nproc` and the ffmpeg
  version into every run log so drift is visible.

## Setup — the moment the account exists

1. On github.com (signed in as the new account): **New repository** →
   name it e.g. `veiled-truths-renders` → **Public** → create.
   Do NOT add a README/gitignore from the web UI (this kit brings its
   own files).
2. Locally, turn this kit folder into the repo and push:
   ```bash
   cd ~/workspace/quiblo/tools/gh-actions-render
   git init -b main
   git add -A && git commit -m "Render kit: Actions ffmpeg farm"
   git remote add origin https://github.com/<username>/veiled-truths-renders.git
   git push -u origin main
   ```
   (Pushing from this VM needs the account's credentials — a personal
   access token or the browser flow; Wingko provides it the way he did
   for Kaggle. Never store a token inside the repo.)
3. Assemble the example job (commands in
   `examples/mars-narrated-v3/ASSEMBLE.md`), commit and push it:
   ```bash
   git add jobs/mars-narrated-v3 && git commit -m "Example job: Mars narrated v3" && git push
   ```
4. In the repo on github.com: **Actions** tab → workflow **render** →
   **Run workflow** → job `mars-narrated-v3`, stage `draft` → Run.
5. When it finishes: open the run → **Artifacts** → download
   `mars-narrated-v3-draft` → compare against the local v3 (see below).
6. Repeat with stage `final`. From then on: one folder per production
   under `jobs/`, same flow.

## First-run comparison test (decides whether Actions becomes default)

Time BOTH routes end-to-end on the Mars example, same inputs:

| | Local (finish.py route) | Actions route |
|---|---|---|
| Wall clock, inputs ready → final.mp4 in hand | measure | measure (incl. git push, queue wait, artifact download) |
| Encode-only time | from local log | from `render.log` |
| Output check | ffprobe + loudness + ASR §10 | identical checks on the downloaded artifact |

Adopt Actions as the default finisher only if the end-to-end time wins
**and** the downloaded output passes the same corrector gate (loudness,
subtitle spot-check, final-file ASR speech-presence). Until then, local
remains default and Actions is the overflow lane for long renders.

## Files

| File | Role |
|---|---|
| `.github/workflows/render.yml` | workflow_dispatch: job + stage → render → artifact |
| `render.py` | runner-side executor for job.json |
| `examples/mars-narrated-v3/` | worked example (recipe + assembly instructions, no media) |
| `jobs/` | one folder per production job (assets + job.json) |
