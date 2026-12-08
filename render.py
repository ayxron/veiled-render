#!/usr/bin/env python3
"""render.py — GitHub Actions render-kit executor (Veiled Truths).

Runs ON the Actions runner (ubuntu-latest, 4 vCPU). Executes the steps in a
job folder's job.json and writes outputs to <jobdir>/out/.

It mirrors the local standard finisher (~/workspace/quiblo/tools/pipeline/
finish.py): same house mix (VO on top, bed/SFX sidechain-ducked), same
loudnorm target (-14 LUFS / TP -1.5 / LRA 11), same subtitle burn from a
pre-built .ass (house style is baked into the .ass by finish.py upstream —
this script never restyles subtitles).

Machine discipline (AGENTS.md), adapted to the runner:
  * threads = ALL runner cores (4 on ubuntu-latest) — the runner is ours
    alone for the job's duration, unlike the shared local VM's 1.5 CPU.
    Override with --threads (the local dry-run uses 2, per local rules).
  * draft stage: -preset veryfast, CRF 26. final stage: -preset medium,
    house CRF (17 finish / 16 normalize). Per-step "crf"/"preset" in
    job.json override the stage defaults.
  * filters are combined into ONE pass per step; pure concats of identical
    files use -c copy (no re-encode).
  * loudnorm runs exactly ONCE, in the finish step (never in mix_audio).

job.json format:
{
  "job": "name",
  "description": "free text",
  "steps": [
    {"type": "concat", "segments": ["seg1.mp4", ...],
     "normalize": {"width": 720, "height": 1280, "fps": 24},   // optional;
                     // omit -> try stream-copy concat of identical files
     "out": "picture.mp4"},

    {"type": "mix_audio", "voice": "vo.wav",
     "bed": "bed.wav",                       // optional; omit for VO-only
     "bed_volume": 0.9,                      // bed weight vs VO weight 1.0
     "duck": {"threshold": 0.02, "ratio": 8, "attack": 40, "release": 400},
     "out": "mix.wav"},

    {"type": "finish", "video": "picture.mp4", "audio": "mix.wav",
     "subtitles": "subs.ass",                // optional .ass, burned in
     "loudnorm": true,                       // default true (house values)
     "out": "final.mp4"},

    {"type": "webcopy", "input": "final.mp4", "crf": 30,
     "out": "final-web.mp4"}
  ]
}

Inputs resolve relative to the job folder first, then the out/ folder
(so later steps can consume earlier steps' outputs by name).
Exit code is non-zero on the first failed step; nothing is half-written
silently — ffmpeg stderr tails are printed.
"""
import argparse, json, os, subprocess, sys

HOUSE_LOUDNORM = "loudnorm=I=-14:TP=-1.5:LRA=11"
STAGE = {
    "draft": {"preset": "veryfast", "crf": 26},
    "final": {"preset": "medium", "crf": 17},
}
NORMALIZE_CRF = {"draft": 26, "final": 16}


def run(cmd):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stderr[-2000:], file=sys.stderr)
        sys.exit(f"STEP FAILED (exit {r.returncode}): {' '.join(str(c) for c in cmd)}")
    return r


def probe_dur(path):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", path])
    return float(r.stdout.strip())


class Job:
    def __init__(self, jobdir, stage, threads):
        self.jobdir = jobdir
        self.outdir = os.path.join(jobdir, "out")
        os.makedirs(self.outdir, exist_ok=True)
        self.stage = stage
        self.threads = str(threads)

    def resolve(self, name):
        for base in (self.jobdir, self.outdir):
            p = os.path.join(base, name)
            if os.path.exists(p):
                return p
        sys.exit(f"INPUT NOT FOUND: {name} (looked in job folder and out/)")

    def out(self, name):
        return os.path.join(self.outdir, name)

    def enc(self, step, normalize=False):
        preset = step.get("preset", STAGE[self.stage]["preset"])
        default_crf = (NORMALIZE_CRF[self.stage] if normalize
                       else STAGE[self.stage]["crf"])
        crf = step.get("crf", default_crf)
        return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf),
                "-threads", self.threads, "-pix_fmt", "yuv420p"]


def step_concat(job, s):
    segs = [job.resolve(n) for n in s["segments"]]
    out = job.out(s["out"])
    norm = s.get("normalize")
    lst = os.path.join(job.outdir, "_concat_list.txt")
    if not norm:
        # identical files -> pure stream copy, near-instant (AGENTS.md rule)
        with open(lst, "w") as f:
            for p in segs:
                f.write(f"file '{os.path.abspath(p)}'\n")
        run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0",
             "-i", lst, "-c", "copy", out])
        return
    w, h, fps = norm["width"], norm["height"], norm.get("fps", 24)
    parts = []
    for i, p in enumerate(segs):
        n = os.path.join(job.outdir, f"_norm_{i:03d}.mp4")
        vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase,"
              f"crop={w}:{h},fps={fps},format=yuv420p,setsar=1")
        run(["ffmpeg", "-v", "error", "-y", "-i", p, "-vf", vf,
             "-af", "aresample=48000",
             *job.enc(s, normalize=True), "-c:a", "aac", "-b:a", "192k", n])
        parts.append(n)
    with open(lst, "w") as f:
        for p in parts:
            f.write(f"file '{os.path.abspath(p)}'\n")
    run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0",
         "-i", lst, *job.enc(s, normalize=True),
         "-c:a", "aac", "-b:a", "192k", out])


def step_mix_audio(job, s):
    vo = job.resolve(s["voice"])
    out = job.out(s["out"])
    if not s.get("bed"):
        run(["ffmpeg", "-v", "error", "-y", "-i", vo,
             "-af", "aresample=48000", "-ac", "1", out])
        return
    bed = job.resolve(s["bed"])
    duck = s.get("duck", {})
    th = duck.get("threshold", 0.02)
    ratio = duck.get("ratio", 8)
    attack = duck.get("attack", 40)
    release = duck.get("release", 400)
    bw = s.get("bed_volume", 0.9)
    fc = (f"[1:a][0:a]sidechaincompress=threshold={th}:ratio={ratio}:"
          f"attack={attack}:release={release}[bed];"
          f"[0:a][bed]amix=inputs=2:duration=first:weights=1 {bw}[mix]")
    run(["ffmpeg", "-v", "error", "-y", "-i", vo, "-i", bed,
         "-filter_complex", fc, "-map", "[mix]", "-ar", "48000", "-ac", "1", out])


def loudnorm_filter(audio_path):
    """Two-pass loudnorm: measure the audio, then apply with measured
    values (linear). Single-pass loudnorm landed ~1.2 dB under target in
    the Mars dry-run (-15.2 vs -14); the measured pass fixes that."""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", audio_path, "-af",
         HOUSE_LOUDNORM + ":print_format=json", "-f", "null", "-"],
        capture_output=True, text=True)
    try:
        m = json.loads(r.stderr[r.stderr.index("{"):r.stderr.rindex("}") + 1])
        return (HOUSE_LOUDNORM +
                f":measured_I={m['input_i']}:measured_TP={m['input_tp']}"
                f":measured_LRA={m['input_lra']}"
                f":measured_thresh={m['input_thresh']}"
                f":offset={m['target_offset']}:linear=true")
    except Exception:
        print("loudnorm measure pass failed; falling back to single-pass")
        return HOUSE_LOUDNORM


def step_finish(job, s):
    video = job.resolve(s["video"])
    audio = job.resolve(s["audio"])
    out = job.out(s["out"])
    total = probe_dur(audio)  # the audio (VO clock) rules the length
    vf = []
    if s.get("subtitles"):
        ass = job.resolve(s["subtitles"]).replace("'", "'\\''")
        vf.append(f"ass='{ass}'")
    af = "aresample=48000"
    if s.get("loudnorm", True):
        af += "," + loudnorm_filter(audio)
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", video, "-i", audio]
    fc = []
    if vf:
        fc.append("[0:v]" + ",".join(vf) + "[v]")
        vmap = "[v]"
    else:
        vmap = "0:v"
    fc.append(f"[1:a]{af}[a]")
    cmd += ["-filter_complex", ";".join(fc), "-map", vmap, "-map", "[a]",
            *job.enc(s), "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", "-t", f"{total:.3f}", out]
    run(cmd)


def step_webcopy(job, s):
    src = job.resolve(s["input"])
    out = job.out(s["out"])
    run(["ffmpeg", "-v", "error", "-y", "-i", src,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", str(s.get("crf", 30)),
         "-threads", job.threads, "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "128k", out])


STEPS = {"concat": step_concat, "mix_audio": step_mix_audio,
         "finish": step_finish, "webcopy": step_webcopy}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("jobjson", help="path to the job folder's job.json")
    ap.add_argument("--stage", choices=["draft", "final"], default="final")
    ap.add_argument("--threads", type=int, default=os.cpu_count() or 4,
                    help="default: all cores (4 on the Actions runner; "
                         "pass 2 for local runs per AGENTS.md)")
    a = ap.parse_args()

    spec = json.load(open(a.jobjson))
    jobdir = os.path.dirname(os.path.abspath(a.jobjson))
    job = Job(jobdir, a.stage, a.threads)
    print(f"JOB {spec.get('job', '?')} | stage={a.stage} threads={a.threads} "
          f"| {spec.get('description', '')}")
    for i, s in enumerate(spec["steps"], 1):
        fn = STEPS.get(s["type"])
        if not fn:
            sys.exit(f"unknown step type: {s['type']}")
        print(f"--- step {i}/{len(spec['steps'])}: {s['type']} -> {s.get('out')}")
        fn(job, s)
    print("ALL STEPS DONE. Outputs:")
    for f in sorted(os.listdir(job.outdir)):
        if not f.startswith("_"):
            p = os.path.join(job.outdir, f)
            print(f"  {f}  ({os.path.getsize(p) / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
