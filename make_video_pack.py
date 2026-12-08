#!/usr/bin/env python3
"""
Live TV video packer: turns video files into something Live TV + Live Radio Stations can play.

For each video it writes, into a mod folder (the "42" folder of the mod: Live TV itself, or
a video pack mod of your own that has Live TV and Live Radio Stations as requirements):
  media/sound/LiveTV/<key>.ogg                         the sound
  media/livetv/<key, lower case>/                      the picture: info.txt + seg0000.txt...
                                                       (one base64 JPEG frame per line)
  media/scripts/LiveTV_videos_<mod id>.txt             a sound entry per video
  media/lua/shared/LiveTV_Videos_<mod id>.lua          registers each video as a song, and
                                                       tells Live TV which mod holds it
Live TV's Lua reads the frames with the game's own mod file reader, a few lines at a time,
so a video can be as long as you like.

The song key is "LiveTV" + the file name with only letters and digits. Live Radio Stations
lists it like any music pack song; put it on a TV station and Live TV shows the picture.

A video that isn't the screen's shape (a tall phone reel, a widescreen clip) is shown whole,
with a blurred copy of it filling the sides; --fit fit|fill|stretch for black bars, cropping
or stretching instead.

Needs ffmpeg (on PATH, next to this script, or --ffmpeg). Example (Windows):
  python make_video_pack.py "C:\\clips\\brainrot1.mp4" --mod "C:\\Users\\you\\Zomboid\\mods\\LiveTV\\42"
"""
import argparse
import base64
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile



def find_ffmpeg(given):
    if given:
        return given
    here = os.path.dirname(os.path.abspath(__file__))
    for name in ("ffmpeg.exe", "ffmpeg"):
        p = os.path.join(here, name)
        if os.path.exists(p):
            return p
    p = shutil.which("ffmpeg")
    if p:
        return p
    sys.exit("ffmpeg not found: put ffmpeg(.exe) next to this script, on PATH, or pass --ffmpeg")


def key_for(path):
    name = os.path.splitext(os.path.basename(path))[0]
    return "LiveTV" + re.sub(r"[^A-Za-z0-9]", "", name)


# no console window flashing up for each ffmpeg run when started from the GUI on Windows
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}


def run(cmd):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **NO_WINDOW)
    if r.returncode != 0:
        sys.exit("ffmpeg failed:\n" + r.stderr.decode("utf-8", "replace")[-2000:])


def write_segments(frames, out_dir, per_segment):
    """frames: list of JPEG bytes. Writes seg0000.txt..., one base64 frame per line."""
    for s in range(0, len(frames), per_segment):
        with open(os.path.join(out_dir, "seg%04d.txt" % (s // per_segment)), "w", newline="\n") as fh:
            for f in frames[s:s + per_segment]:
                fh.write(base64.b64encode(f).decode("ascii"))
                fh.write("\n")
    return per_segment


# How a video whose shape differs from the screen's is made to fit it
FIT_FILTERS = {
    # zoom until the screen is full, cutting off what sticks out (top and bottom of a tall reel)
    "fill": "scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
    # the whole video, black bars where it doesn't reach
    "fit": "scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black",
    # the whole video, with a blurred, darker copy of it filling the bars
    "blur": ("split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
             "boxblur=12:2,eq=brightness=-0.12[bg];[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];"
             "[bg][fg]overlay=(W-w)/2:(H-h)/2"),
    # squash or stretch it to the screen's shape
    "stretch": "scale={w}:{h}",
}


def bar_runs(ffmpeg, video, fps, seconds):
    """
    Black bars baked into the video (a phone reel inside a widescreen frame, often a
    different width for every clip of a compilation), found frame by frame with ffmpeg's
    cropdetect. Returns runs of frames with steady bars: (first frame, frame count, crop box).
    """
    limit = ["-t", str(seconds)] if seconds else []
    p = subprocess.run([ffmpeg, "-hide_banner", "-i", video] + limit +
                       ["-vf", "fps=%g,cropdetect=limit=24:round=2:reset=1:skip=0" % fps, "-an", "-f", "null", "-"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace", **NO_WINDOW)
    size = re.search(r"Video: .*?(\d{2,5})x(\d{2,5})", p.stderr)
    if not size:
        return [(0, None, None)]
    sw, sh = int(size.group(1)), int(size.group(2))
    boxes = []
    for m in re.finditer(r"crop=(\d+):(\d+):(\d+):(\d+)", p.stderr):
        w, h, x, y = map(int, m.groups())
        # a nearly black frame (a fade, a cut) says nothing about the bars
        boxes.append((x, y, x + w, y + h) if w * h >= sw * sh * 0.05 else None)
    if not boxes:
        return [(0, None, None)]
    # fill the gaps from the nearest frame that has bars
    last = next((b for b in boxes if b), (0, 0, sw, sh))
    for i, b in enumerate(boxes):
        if b:
            last = b
        else:
            boxes[i] = last

    def typical(bs):
        """Each edge's median: a few odd frames (dark edges, a cut) don't move it."""
        return tuple(sorted(b[k] for b in bs)[len(bs) // 2] for k in range(4))

    half = max(1, int(fps))
    smooth = [typical(boxes[max(0, i - half):i + half + 1]) for i in range(len(boxes))]
    runs = []  # [first, count]
    for i, b in enumerate(smooth):
        if runs and max(abs(b[k] - smooth[runs[-1][0]][k]) for k in range(4)) <= 8:
            runs[-1][1] += 1
        else:
            runs.append([i, 1])
    merged = []
    for r in runs:  # runs under half a second join the one before
        if merged and r[1] < fps / 2:
            merged[-1][1] += r[1]
        else:
            merged.append(r)
    merged = [(first, count, typical(boxes[first:first + count])) for first, count in merged]
    out = []
    for first, count, (x1, y1, x2, y2) in merged:
        w, h = (x2 - x1) // 2 * 2, (y2 - y1) // 2 * 2
        box = None if (w >= sw - 4 and h >= sh - 4) else (w, h, x1, y1)
        out.append((first, count, box))
    return out


def probe(ffmpeg, video):
    """(duration in seconds, width, height) of a video, from ffmpeg's own report; None where unknown."""
    p = subprocess.run([ffmpeg, "-hide_banner", "-i", video], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                       text=True, errors="replace", **NO_WINDOW)
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", p.stderr)
    size = re.search(r"Video: .*?(\d{2,5})x(\d{2,5})", p.stderr)
    dur = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)) if d else None
    return dur, int(size.group(1)) if size else None, int(size.group(2)) if size else None


def detect_box(ffmpeg, video, start, seconds=3.0, fps=15):
    """
    The black bars baked in around [start, start + seconds]: a crop box (w, h, x, y), or None
    for no bars. The same detection the conversion uses, for one stretch (the GUI's preview).
    """
    p = subprocess.run([ffmpeg, "-hide_banner", "-ss", "%.3f" % max(0, start), "-i", video, "-t", "%.3f" % seconds,
                        "-vf", "fps=%g,cropdetect=limit=24:round=2:reset=1:skip=0" % fps, "-an", "-f", "null", "-"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace", **NO_WINDOW)
    size = re.search(r"Video: .*?(\d{2,5})x(\d{2,5})", p.stderr)
    if not size:
        return None
    sw, sh = int(size.group(1)), int(size.group(2))
    boxes = []
    for m in re.finditer(r"crop=(\d+):(\d+):(\d+):(\d+)", p.stderr):
        w, h, x, y = map(int, m.groups())
        if w * h >= sw * sh * 0.05:
            boxes.append((x, y, x + w, y + h))
    if not boxes:
        return None
    x1, y1, x2, y2 = (sorted(b[k] for b in boxes)[len(boxes) // 2] for k in range(4))
    w, h = (x2 - x1) // 2 * 2, (y2 - y1) // 2 * 2
    if w >= sw - 4 and h >= sh - 4:
        return None
    return (w, h, x1, y1)


def pack(video, mod, ffmpeg, fps, width, height, quality, seconds, fit="blur", bars="auto"):
    key = key_for(video)
    data_dir = os.path.join(mod, "media", "livetv", folder_for(key))
    sound_dir = os.path.join(mod, "media", "sound", "LiveTV")
    os.makedirs(sound_dir, exist_ok=True)
    if os.path.isdir(data_dir):
        shutil.rmtree(data_dir)
    os.makedirs(data_dir)
    limit = ["-t", str(seconds)] if seconds else []

    with tempfile.TemporaryDirectory() as tmp:
        fit_vf = FIT_FILTERS[fit].format(w=width, h=height)
        if bars == "auto":
            runs = bar_runs(ffmpeg, video, fps, seconds)
        else:
            runs = [(0, None, None)]
        frames = []
        for n, (first, count, box) in enumerate(runs):
            out = os.path.join(tmp, "run%04d" % n)
            os.makedirs(out)
            crop = "crop=%d:%d:%d:%d," % box if box else ""
            seek = ["-ss", "%.6f" % (first / fps)] if first else []
            if count is not None and n < len(runs) - 1:  # the last run goes to the end
                take = ["-frames:v", str(count)]
            else:
                take = ["-t", "%.6f" % (seconds - first / fps)] if seconds else []
            run([ffmpeg, "-y", "-loglevel", "error"] + seek + ["-i", video] + take +
                ["-vf", "fps=%g,%s%s" % (fps, crop, fit_vf), "-pix_fmt", "yuvj420p", "-q:v", str(quality),
                 os.path.join(out, "%06d.jpg")])
            names = sorted(x for x in os.listdir(out) if x.endswith(".jpg"))
            frames += [open(os.path.join(out, x), "rb").read() for x in names]
        if not frames:
            sys.exit(video + ": no frames came out")
    per = write_segments(frames, data_dir, int(fps * 10))
    with open(os.path.join(data_dir, "info.txt"), "w", newline="\n") as fh:
        fh.write("key=%s\nfps=%g\nwidth=%d\nheight=%d\nframes=%d\nsegment=%d\n" % (key, fps, width, height, len(frames), per))

    # sound (the length Live Radio Stations schedules by)
    run([ffmpeg, "-y", "-loglevel", "error", "-i", video] + limit +
        ["-vn", "-ac", "2", "-ar", "44100", "-c:a", "libvorbis", "-q:a", "4",
         os.path.join(sound_dir, key + ".ogg")])
    size = sum(os.path.getsize(os.path.join(data_dir, n)) for n in os.listdir(data_dir))
    print("%s -> %s: %d frames, %.1f MB of pictures" % (os.path.basename(video), key, len(frames), size / 1e6))
    return key


def folder_for(key):
    """A plain lower-case folder name: letters, digits, '-' and '_'."""
    f = re.sub(r"[^a-z0-9_-]", "", key.lower()).lstrip("-_")[:64]
    return f or "video"


def key_in(folder):
    """The song key a video folder belongs to (from its info.txt), or None."""
    info = os.path.join(folder, "info.txt")
    if not os.path.exists(info):
        return None
    for line in open(info, encoding="utf-8"):
        if line.startswith("key="):
            return line[4:].strip()
    return None


def mod_id(mod):
    """The id in the mod's mod.info (in the 42 folder, or the folder above)."""
    for info in (os.path.join(mod, "mod.info"), os.path.join(os.path.dirname(os.path.abspath(mod)), "mod.info")):
        if os.path.exists(info):
            for line in open(info, encoding="utf-8", errors="replace"):
                if line.strip().lower().startswith("id="):
                    return line.split("=", 1)[1].strip()
    sys.exit("no mod.info with an id= line in " + mod + " (point --mod at the mod's 42 folder)")


def write_registrations(mod):
    """Sound script + registration for every video in the mod."""
    mid = mod_id(mod)
    safe = re.sub(r"[^A-Za-z0-9_]", "_", mid)
    videos = os.path.join(mod, "media", "livetv")
    sounds = os.path.join(mod, "media", "sound", "LiveTV")
    found = []
    for d in sorted(os.listdir(videos)) if os.path.isdir(videos) else []:
        k = key_in(os.path.join(videos, d))
        if k and os.path.exists(os.path.join(sounds, k + ".ogg")):
            found.append((k, d))
    os.makedirs(os.path.join(mod, "media", "scripts"), exist_ok=True)
    with open(os.path.join(mod, "media", "scripts", "LiveTV_videos_%s.txt" % safe), "w", newline="\n") as fh:
        fh.write("module LiveTV\n{\n")
        for k, _ in found:
            fh.write("\tsound %s\n\t{\n\t\tcategory = True Music,\n\t\tmaster = Ambient,\n\t\tclip\n\t\t{\n"
                     "\t\t\tfile = media/sound/LiveTV/%s.ogg,\n\t\t\tdistanceMax = 85,\n\t\t}\n\t}\n" % (k, k))
        fh.write("}\n")
    os.makedirs(os.path.join(mod, "media", "lua", "shared"), exist_ok=True)
    with open(os.path.join(mod, "media", "lua", "shared", "LiveTV_Videos_%s.lua" % safe), "w", newline="\n") as fh:
        fh.write("-- Made by make_video_pack.py: each Live TV video is a song stations can play,\n")
        fh.write("-- and Live TV reads its pictures from this mod's media/livetv folder.\n")
        fh.write("if not GlobalMusic then\n\tGlobalMusic = {}\nend\n")
        fh.write("LiveTVVideos = LiveTVVideos or {}\n")
        for k, d in found:
            fh.write('GlobalMusic["%s"] = "tsarcraft_music_01_62"\n' % k)
            fh.write('LiveTVVideos["%s"] = { mod = "%s", folder = "%s" }\n' % (k, mid, d))
    print("registered %d videos in mod %s: %s" % (len(found), mid, ", ".join(k for k, _ in found)))


def main():
    ap = argparse.ArgumentParser(description="Pack videos for Live TV.")
    ap.add_argument("videos", nargs="+", help="video files (mp4, webm, ...)")
    ap.add_argument("--mod", required=True,
                    help="the 42 folder of the mod the videos go in (Live TV, or your own video pack), "
                         "e.g. ...\\Zomboid\\mods\\LiveTV\\42")
    ap.add_argument("--ffmpeg", help="path to ffmpeg")
    ap.add_argument("--fps", type=float, default=15)
    ap.add_argument("--width", type=int, default=320)
    ap.add_argument("--height", type=int, default=240)
    ap.add_argument("--quality", type=int, default=5, help="JPEG quality, 2 (best) to 31 (smallest)")
    ap.add_argument("--seconds", type=float, help="only the first N seconds")
    ap.add_argument("--bars", choices=["auto", "keep"], default="auto",
                    help="black bars baked into the video: auto (cut them off first, default) or keep")
    ap.add_argument("--fit", choices=sorted(FIT_FILTERS), default="blur",
                    help="when the video's shape isn't the screen's: blur (blurred bars, default), fit (black bars), "
                         "fill (crop) or stretch")
    a = ap.parse_args()
    ffmpeg = find_ffmpeg(a.ffmpeg)
    for v in a.videos:
        pack(v, a.mod, ffmpeg, a.fps, a.width, a.height, a.quality, a.seconds, a.fit, a.bars)
    write_registrations(a.mod)


if __name__ == "__main__":
    main()
