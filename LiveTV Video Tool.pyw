#!/usr/bin/env python3
"""
Live TV video tool - the window. Double-click this file (it needs Python with Tk, which the
python.org installer includes, and ffmpeg). It does what make_video_pack.py does, with a preview:

  * pick your video pack mod (or make a new one)
  * add clips, choose how each fits the TV, and watch it play as it will on the screen
  * see the videos already in the pack, and delete ones you don't want
  * convert

make_video_pack.py has to be in the same folder (icon.png too, for the window's icon). Built into an
exe (see .github/workflows/build.yml) it needs nothing else but ffmpeg.
"""
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

# where the tool's own files are: next to this script, or inside the exe when it's built into one
FROZEN = getattr(sys, "frozen", False)
HERE = os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__))
RESOURCES = getattr(sys, "_MEIPASS", HERE)
sys.path.insert(0, HERE)
import make_video_pack as mvp  # noqa: E402

TOOL_VERSION = "0.15"
FPS = 15
W, H = 320, 240
ZOOM = 2
CHUNK = 8.0  # seconds the preview plays before checking the bars again
FIT_NAMES = {
    "blur": "Blurred sides (whole clip)",
    "fit": "Black bars (whole clip)",
    "fill": "Fill the screen (crop)",
    "stretch": "Stretch",
}
NAME_FITS = {v: k for k, v in FIT_NAMES.items()}


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" if unit == "B" else "%.1f %s") % (n, unit)
        n /= 1024.0


def clock(seconds):
    seconds = int(seconds or 0)
    return "%d:%02d" % (seconds // 60, seconds % 60)


def default_mods_folder():
    p = os.path.join(os.path.expanduser("~"), "Zomboid", "mods")
    return p if os.path.isdir(p) else os.path.expanduser("~")


def default_workshop_folder():
    """Zomboid\\Workshop: the game loads mods from there too, and uploads from there."""
    p = os.path.join(os.path.expanduser("~"), "Zomboid", "Workshop")
    return p if os.path.isdir(p) else default_mods_folder()


LIVE_TV_WORKSHOP = "3852792654"
LRS_WORKSHOP = "3852682116"


def workshop_txt(title):
    lines = [
        "version=1",
        "title=" + title,
        "description=Videos for [url=https://steamcommunity.com/sharedfiles/filedetails/?id=%s]Live TV[/url]. "
        "They play on the Live TV channel by themselves." % LIVE_TV_WORKSHOP,
        "description=",
        "description=[h2]Requirements[/h2]",
        "description=[list]",
        "description=[*][url=https://steamcommunity.com/sharedfiles/filedetails/?id=%s]Live TV[/url]" % LIVE_TV_WORKSHOP,
        "description=[*][url=https://steamcommunity.com/sharedfiles/filedetails/?id=%s]Live Radio Stations[/url]" % LRS_WORKSHOP,
        "description=[/list]",
        "description=",
        "description=Made with the LiveTV Video Tool.",
        "tags=Build 42;Multiplayer;Misc",
        "visibility=unlisted",
    ]
    return "\n".join(lines) + "\n"


class Clip:
    def __init__(self, path, duration):
        self.path = path
        self.duration = duration or 0
        self.fit = "blur"
        self.cut_bars = True
        self.seconds = ""  # only the first N seconds ("" = all)

    @property
    def key(self):
        return mvp.key_for(self.path)


class Preview:
    """
    Plays a clip the way it will look on the TV: ffmpeg renders 320x240 frames with the same
    crop and fit the conversion uses and pipes them here as PPM images, a few seconds at a
    time (the bars are found again for each stretch, as the conversion does per clip).
    """

    def __init__(self, app):
        self.app = app
        self.frames = queue.Queue(maxsize=FPS * 2)
        self.proc = None
        self.thread = None
        self.generation = 0
        self.playing = False
        self.position = 0.0

    def stop(self):
        self.generation += 1
        self.playing = False
        p = self.proc
        self.proc = None
        if p:
            try:
                p.kill()
            except OSError:
                pass
        while not self.frames.empty():
            try:
                self.frames.get_nowait()
            except queue.Empty:
                break

    def start(self, clip, at, ffmpeg, play=True):
        self.stop()
        self.position = at
        self.playing = play
        gen = self.generation
        self.thread = threading.Thread(target=self._run, args=(clip, at, ffmpeg, play, gen), daemon=True)
        self.thread.start()

    def _run(self, clip, at, ffmpeg, play, gen):
        limit = float(clip.seconds) if clip.seconds else None
        end = min(clip.duration or 1e9, limit or 1e9)
        t = at
        while gen == self.generation and t < end:
            box = mvp.detect_box(ffmpeg, clip.path, t) if clip.cut_bars else None
            if gen != self.generation:
                return
            crop = "crop=%d:%d:%d:%d," % box if box else ""
            length = min(CHUNK, end - t) if play else 0.01
            vf = "fps=%d,%s%s" % (FPS, crop, mvp.FIT_FILTERS[clip.fit].format(w=W, h=H))
            cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", "%.3f" % t, "-i", clip.path,
                   "-t", "%.3f" % max(length, 0.01), "-vf", vf, "-f", "image2pipe", "-vcodec", "ppm", "-"]
            if not play:
                cmd[cmd.index("-t"):cmd.index("-t") + 2] = ["-frames:v", "1"]
            try:
                self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **mvp.NO_WINDOW)
            except OSError as e:
                self.app.say("preview: " + str(e))
                return
            out = self.proc.stdout
            n = 0
            while gen == self.generation:
                frame = read_ppm(out)
                if frame is None:
                    break
                n += 1
                while gen == self.generation:
                    try:
                        self.frames.put((gen, t + n / FPS, frame), timeout=0.2)
                        break
                    except queue.Full:
                        continue
            if not play:
                return
            t += length


def read_ppm(stream):
    """One binary PPM (P6) image from a stream, as bytes, or None at the end."""
    def token():
        word = b""
        while True:
            c = stream.read(1)
            if not c:
                return None
            if c == b"#":
                while c not in (b"\n", b""):
                    c = stream.read(1)
                continue
            if c.isspace():
                if word:
                    return word
                continue
            word += c

    magic = token()
    if magic != b"P6":
        return None
    w, h, maxv = token(), token(), token()
    if None in (w, h, maxv):
        return None
    w, h = int(w), int(h)
    pixels = stream.read(w * h * 3)
    if len(pixels) < w * h * 3:
        return None
    return b"P6 %d %d %s\n" % (w, h, maxv) + pixels


class App:
    def __init__(self, root):
        self.root = root
        root.title("Live TV video tool " + TOOL_VERSION)
        root.minsize(1060, 700)
        self.clips = []
        self.mod = tk.StringVar()
        self.ffmpeg = tk.StringVar(value=self.find_ffmpeg())
        self.status = tk.StringVar(value="Pick your video pack's 42 folder, or make a new pack.")
        self.preview = Preview(self)
        self.log_queue = queue.Queue()
        self.busy = False
        self.image = None
        self.seeking = False
        self.moving_scrub = False
        self.build()
        self.root.after(30, self.tick)

    # ------------------------------------------------------------------ layout
    def build(self):
        pad = {"padx": 6, "pady": 4}
        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)
        ttk.Label(top, text="Video pack (its 42 folder):").grid(row=0, column=0, sticky="w")
        ttk.Entry(top, textvariable=self.mod).grid(row=0, column=1, sticky="we", padx=4)
        ttk.Button(top, text="Browse...", command=self.pick_mod).grid(row=0, column=2)
        ttk.Button(top, text="New pack...", command=self.new_pack).grid(row=0, column=3, padx=4)
        # ffmpeg comes with the tool; the row only shows when it can't be found
        self.ffmpeg_row = [
            ttk.Label(top, text="ffmpeg:"),
            ttk.Entry(top, textvariable=self.ffmpeg),
            ttk.Button(top, text="Browse...", command=self.pick_ffmpeg),
            ttk.Label(top, text="ffmpeg.exe wasn't found next to the tool: point to it here.", foreground="#a33"),
        ]
        self.ffmpeg_row[0].grid(row=1, column=0, sticky="w")
        self.ffmpeg_row[1].grid(row=1, column=1, sticky="we", padx=4)
        self.ffmpeg_row[2].grid(row=1, column=2)
        self.ffmpeg_row[3].grid(row=2, column=1, sticky="w", padx=4)
        if self.ffmpeg.get():
            for w in self.ffmpeg_row:
                w.grid_remove()
        top.columnconfigure(1, weight=1)
        self.mod.trace_add("write", lambda *a: self.refresh_pack())

        body = ttk.Frame(self.root)
        body.pack(fill="both", expand=True, **pad)

        # left: clips to add (and their settings), and the videos already in the pack
        column = ttk.Frame(body)
        column.pack(side="left", fill="both", expand=True)
        left = ttk.LabelFrame(column, text="Clips to add")
        left.pack(fill="both", expand=True)
        self.clip_list = tk.Listbox(left, height=6, exportselection=False)
        self.clip_list.pack(fill="both", expand=True, padx=4, pady=4)
        self.clip_list.bind("<<ListboxSelect>>", lambda e: self.select_clip())
        row = ttk.Frame(left)
        row.pack(fill="x", padx=4)
        ttk.Button(row, text="Add clips...", command=self.add_clips).pack(side="left")
        ttk.Button(row, text="Remove", command=self.remove_clip).pack(side="left", padx=4)

        opts = ttk.Frame(left)
        opts.pack(fill="x", padx=4, pady=6)
        ttk.Label(opts, text="Shape:").grid(row=0, column=0, sticky="w")
        self.fit = tk.StringVar(value=FIT_NAMES["blur"])
        fit_box = ttk.Combobox(opts, textvariable=self.fit, values=list(FIT_NAMES.values()), state="readonly", width=28)
        fit_box.grid(row=0, column=1, sticky="w", padx=4)
        fit_box.bind("<<ComboboxSelected>>", lambda e: self.settings_changed())
        self.cut_bars = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="Cut off black bars baked into the video", variable=self.cut_bars,
                        command=self.settings_changed).grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Label(opts, text="Only the first (seconds):").grid(row=2, column=0, sticky="w")
        self.seconds = tk.StringVar()
        sec = ttk.Entry(opts, textvariable=self.seconds, width=8)
        sec.grid(row=2, column=1, sticky="w", padx=4)
        sec.bind("<FocusOut>", lambda e: self.settings_changed())
        sec.bind("<Return>", lambda e: self.settings_changed())
        ttk.Button(opts, text="Use these settings for all clips", command=self.settings_to_all).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))

        # middle: the preview
        mid = ttk.LabelFrame(body, text="Preview (as it will look on the TV)")
        mid.pack(side="left", fill="y", padx=(6, 0))
        self.screen = tk.Canvas(mid, width=W * ZOOM, height=H * ZOOM, bg="black", highlightthickness=0)
        self.screen.pack(padx=8, pady=8)
        self.screen.create_text(W * ZOOM // 2, H * ZOOM // 2, text="Add a clip and pick it to preview it",
                                fill="#888", tags="hint")
        controls = ttk.Frame(mid)
        controls.pack(fill="x", padx=8)
        self.play_button = ttk.Button(controls, text="Play", width=8, command=self.toggle_play)
        self.play_button.pack(side="left")
        self.time_label = ttk.Label(controls, text="0:00 / 0:00", width=12)
        self.time_label.pack(side="right")
        self.scrub = ttk.Scale(mid, from_=0, to=1, orient="horizontal", command=self.scrubbing)
        self.scrub.pack(fill="x", padx=8, pady=(4, 8))
        self.scrub.bind("<ButtonRelease-1>", lambda e: self.seek())

        right = ttk.LabelFrame(column, text="Videos in this pack")
        right.pack(fill="both", expand=True, pady=(6, 0))
        self.pack_list = ttk.Treeview(right, columns=("len", "size"), show="tree headings", height=5)
        self.pack_list.heading("#0", text="Song")
        self.pack_list.heading("len", text="Length")
        self.pack_list.heading("size", text="Size")
        self.pack_list.column("#0", width=240)
        self.pack_list.column("len", width=60, anchor="e")
        self.pack_list.column("size", width=70, anchor="e")
        self.pack_list.pack(fill="both", expand=True, padx=4, pady=4)
        row = ttk.Frame(right)
        row.pack(fill="x", padx=4)
        ttk.Button(row, text="Delete", command=self.delete_video).pack(side="left")
        ttk.Button(row, text="Refresh", command=self.refresh_pack).pack(side="left", padx=4)
        self.pack_total = ttk.Label(right, text="")
        self.pack_total.pack(anchor="w", padx=4, pady=(0, 4))

        bottom = ttk.Frame(self.root)
        bottom.pack(fill="both", **pad)
        self.convert_button = ttk.Button(bottom, text="Convert", command=self.convert)
        self.convert_button.pack(side="left")
        self.progress = ttk.Progressbar(bottom, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True, padx=6)
        ttk.Label(self.root, textvariable=self.status).pack(fill="x", padx=8)
        self.log = tk.Text(self.root, height=7, state="disabled", wrap="word")
        self.log.pack(fill="both", padx=6, pady=(0, 6))

    # ------------------------------------------------------------------ helpers
    def find_ffmpeg(self):
        for name in ("ffmpeg.exe", "ffmpeg"):
            p = os.path.join(HERE, name)
            if os.path.exists(p):
                return p
        return shutil.which("ffmpeg") or ""

    def need_ffmpeg(self):
        f = self.ffmpeg.get().strip()
        if f and (os.path.exists(f) or shutil.which(f)):
            return f
        for w in self.ffmpeg_row:
            w.grid()
        messagebox.showerror("ffmpeg", "ffmpeg.exe wasn't found. Point the ffmpeg box at it (Browse...).")
        return None

    def say(self, text):
        self.log_queue.put(text)

    def current(self):
        sel = self.clip_list.curselection()
        return self.clips[sel[0]] if sel else None

    # ------------------------------------------------------------------ pack
    def pick_mod(self):
        d = filedialog.askdirectory(title="The 42 folder of your video pack mod", initialdir=default_mods_folder())
        if d:
            if os.path.isdir(os.path.join(d, "42")) and not os.path.exists(os.path.join(d, "mod.info")):
                d = os.path.join(d, "42")
            self.mod.set(os.path.normpath(d))

    def new_pack(self):
        win = tk.Toplevel(self.root)
        win.title("New video pack")
        win.transient(self.root)
        name = tk.StringVar(value="My Live TV Videos")
        mid = tk.StringVar(value="MyLiveTVVideos")
        where = tk.StringVar(value=default_workshop_folder())
        for r, (label, var) in enumerate((("Name", name), ("Mod id (letters and digits)", mid), ("In folder", where))):
            ttk.Label(win, text=label + ":").grid(row=r, column=0, sticky="w", padx=6, pady=4)
            ttk.Entry(win, textvariable=var, width=46).grid(row=r, column=1, padx=6, pady=4)
        ttk.Button(win, text="...", width=3,
                   command=lambda: where.set(filedialog.askdirectory(initialdir=where.get()) or where.get())).grid(
            row=2, column=2, padx=4)

        def make():
            i = re.sub(r"[^A-Za-z0-9_]", "", mid.get())
            if not i:
                messagebox.showerror("New video pack", "The mod id needs letters or digits.", parent=win)
                return
            title = name.get().strip() or i
            item = os.path.join(where.get(), i)  # the Workshop item: what you upload
            root = os.path.join(item, "Contents", "mods", i)
            v42 = os.path.join(root, "42")
            if os.path.exists(item):
                messagebox.showerror("New video pack", item + " already exists.", parent=win)
                return
            os.makedirs(os.path.join(root, "common"), exist_ok=True)
            os.makedirs(v42, exist_ok=True)
            with open(os.path.join(v42, "mod.info"), "w", newline="\n") as fh:
                fh.write("name=%s\nid=%s\nrequire=\\LiveTV,\\LiveRadioStations\nversionMin=42.22\n"
                         "poster=poster.png\ndescription=Videos for Live TV.\n" % (title, i))
            with open(os.path.join(item, "workshop.txt"), "w", newline="\n", encoding="utf-8") as fh:
                fh.write(workshop_txt(title))
            icon = os.path.join(RESOURCES, "icon.png")
            if os.path.exists(icon):
                shutil.copyfile(icon, os.path.join(item, "preview.png"))
                shutil.copyfile(icon, os.path.join(v42, "poster.png"))
            self.mod.set(os.path.normpath(v42))
            self.say("made " + item + " (test it in game, then upload it from the game's Workshop menu)")
            win.destroy()

        ttk.Button(win, text="Make it", command=make).grid(row=3, column=1, sticky="e", padx=6, pady=8)

    def refresh_pack(self):
        self.pack_list.delete(*self.pack_list.get_children())
        mod = self.mod.get().strip()
        videos = os.path.join(mod, "media", "livetv")
        total = 0
        count = 0
        if os.path.isdir(videos):
            for d in sorted(os.listdir(videos)):
                folder = os.path.join(videos, d)
                info = {}
                p = os.path.join(folder, "info.txt")
                if not os.path.exists(p):
                    continue
                for line in open(p, encoding="utf-8", errors="replace"):
                    if "=" in line:
                        k, v = line.split("=", 1)
                        info[k.strip()] = v.strip()
                size = sum(os.path.getsize(os.path.join(folder, f)) for f in os.listdir(folder))
                key = info.get("key", d)
                ogg = os.path.join(mod, "media", "sound", "LiveTV", key + ".ogg")
                if os.path.exists(ogg):
                    size += os.path.getsize(ogg)
                try:
                    length = int(info.get("frames", 0)) / float(info.get("fps", FPS))
                except ValueError:
                    length = 0
                self.pack_list.insert("", "end", iid=d, text=key, values=(clock(length), human_size(size)))
                total += size
                count += 1
        self.pack_total.config(text=("%d video%s, %s" % (count, "" if count == 1 else "s", human_size(total)))
                               if count else "")
        if mod and not os.path.exists(os.path.join(mod, "mod.info")):
            self.status.set("No mod.info in that folder: pick the pack's 42 folder (the one with mod.info in it).")
        elif mod:
            self.status.set("Pack: " + mod)

    def delete_video(self):
        sel = self.pack_list.selection()
        if not sel:
            return
        mod = self.mod.get().strip()
        names = [self.pack_list.item(i, "text") for i in sel]
        if not messagebox.askyesno("Delete", "Delete %s from the pack?" % ", ".join(names)):
            return
        for i in sel:
            key = self.pack_list.item(i, "text")
            shutil.rmtree(os.path.join(mod, "media", "livetv", i), ignore_errors=True)
            ogg = os.path.join(mod, "media", "sound", "LiveTV", key + ".ogg")
            if os.path.exists(ogg):
                os.remove(ogg)
            self.say("deleted " + key)
        self.register(mod)
        self.refresh_pack()

    def register(self, mod):
        """Rewrite the pack's sound script and video list (what Live TV and the stations read)."""
        import contextlib
        import io
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                mvp.write_registrations(mod)
        except SystemExit as e:
            self.say(str(e))
        for line in buf.getvalue().splitlines():
            self.say(line)

    # ------------------------------------------------------------------ clips
    def pick_ffmpeg(self):
        f = filedialog.askopenfilename(title="ffmpeg.exe",
                                       filetypes=[("ffmpeg", "ffmpeg.exe ffmpeg"), ("All files", "*")])
        if f:
            self.ffmpeg.set(os.path.normpath(f))

    def add_clips(self):
        ffmpeg = self.need_ffmpeg()
        if not ffmpeg:
            return
        files = filedialog.askopenfilenames(title="Clips to add", filetypes=[
            ("Videos", "*.mp4 *.webm *.mkv *.mov *.avi *.m4v *.gif"), ("All files", "*")])
        for f in files:
            dur, w, h = mvp.probe(ffmpeg, f)
            if not dur:
                self.say("not a video ffmpeg can read: " + f)
                continue
            c = Clip(f, dur)
            if any(x.key == c.key for x in self.clips):
                self.say("already in the list (same song name %s): %s" % (c.key, f))
                continue
            self.clips.append(c)
            self.clip_list.insert("end", "%s   %s   (%dx%d)" % (os.path.basename(f), clock(dur), w or 0, h or 0))
        if files and not self.clip_list.curselection() and self.clips:
            self.clip_list.selection_set(0)
            self.select_clip()

    def remove_clip(self):
        sel = self.clip_list.curselection()
        if sel:
            self.preview.stop()
            del self.clips[sel[0]]
            self.clip_list.delete(sel[0])
            self.play_button.config(text="Play")

    def select_clip(self):
        c = self.current()
        if not c:
            return
        self.fit.set(FIT_NAMES[c.fit])
        self.cut_bars.set(c.cut_bars)
        self.seconds.set(c.seconds)
        self.scrub.config(to=max(c.duration, 0.1))
        self.scrub.set(0)
        self.show_still(0)

    def read_settings(self, c):
        c.fit = NAME_FITS.get(self.fit.get(), "blur")
        c.cut_bars = bool(self.cut_bars.get())
        s = self.seconds.get().strip()
        try:
            c.seconds = ("%g" % float(s)) if s and float(s) > 0 else ""
        except ValueError:
            c.seconds = ""
        self.seconds.set(c.seconds)

    def settings_changed(self):
        c = self.current()
        if c:
            self.read_settings(c)
            at = float(self.scrub.get())
            if self.preview.playing:
                self.preview.start(c, at, self.ffmpeg.get(), play=True)
            else:
                self.show_still(at)

    def settings_to_all(self):
        c = self.current()
        if not c:
            return
        self.read_settings(c)
        for other in self.clips:
            other.fit, other.cut_bars, other.seconds = c.fit, c.cut_bars, c.seconds
        self.say("settings copied to all %d clips" % len(self.clips))

    # ------------------------------------------------------------------ preview
    def show_still(self, at):
        c = self.current()
        ffmpeg = self.ffmpeg.get().strip()
        if c and ffmpeg:
            self.play_button.config(text="Play")
            self.preview.start(c, at, ffmpeg, play=False)

    def toggle_play(self):
        c = self.current()
        if not c or not self.need_ffmpeg():
            return
        if self.preview.playing:
            self.preview.stop()
            self.play_button.config(text="Play")
        else:
            at = float(self.scrub.get())
            if at >= c.duration - 0.2:
                at = 0
            self.preview.start(c, at, self.ffmpeg.get(), play=True)
            self.play_button.config(text="Pause")

    def scrubbing(self, value):
        if self.moving_scrub:
            return  # our own update while playing, not the user dragging
        c = self.current()
        if c:
            self.time_label.config(text="%s / %s" % (clock(float(value)), clock(c.duration)))
        self.seeking = True

    def seek(self):
        self.seeking = False
        c = self.current()
        if not c:
            return
        at = float(self.scrub.get())
        if self.preview.playing:
            self.preview.start(c, at, self.ffmpeg.get(), play=True)
        else:
            self.show_still(at)

    def tick(self):
        # preview frames, paced at the video's frame rate
        try:
            gen, t, frame = self.preview.frames.get_nowait()
            if gen == self.preview.generation:
                img = tk.PhotoImage(data=frame, format="ppm").zoom(ZOOM, ZOOM)
                self.screen.delete("all")
                self.screen.create_image(0, 0, image=img, anchor="nw")
                self.image = img
                c = self.current()
                if c and not self.seeking and self.preview.playing:
                    self.moving_scrub = True
                    self.scrub.set(t)
                    self.moving_scrub = False
                    self.time_label.config(text="%s / %s" % (clock(t), clock(c.duration)))
        except queue.Empty:
            if self.preview.playing and self.preview.thread and not self.preview.thread.is_alive():
                self.preview.playing = False
                self.play_button.config(text="Play")
        # log lines from the converter
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            if isinstance(line, tuple):
                self.handle_event(line)
                continue
            self.log.config(state="normal")
            self.log.insert("end", line + "\n")
            self.log.see("end")
            self.log.config(state="disabled")
        self.root.after(int(1000 / FPS), self.tick)

    # ------------------------------------------------------------------ convert
    def convert(self):
        if self.busy:
            return
        mod = self.mod.get().strip()
        if not mod or not os.path.exists(os.path.join(mod, "mod.info")):
            messagebox.showerror("Convert", "Pick your video pack's 42 folder (with mod.info in it) first.")
            return
        ffmpeg = self.need_ffmpeg()
        if not ffmpeg:
            return
        c = self.current()
        if c:
            self.read_settings(c)
        if not self.clips:
            messagebox.showinfo("Convert", "Add some clips first.")
            return
        existing = {self.pack_list.item(i, "text") for i in self.pack_list.get_children()}
        again = [x.key for x in self.clips if x.key in existing]
        if again and not messagebox.askyesno("Convert", "These are in the pack already and will be replaced:\n"
                                             + "\n".join(again) + "\n\nGo ahead?"):
            return
        self.preview.stop()
        self.play_button.config(text="Play")
        self.busy = True
        self.convert_button.config(state="disabled")
        self.progress.config(maximum=len(self.clips), value=0)
        jobs = [(x.path, x.fit, x.cut_bars, x.seconds) for x in self.clips]
        threading.Thread(target=self.convert_all, args=(jobs, mod, ffmpeg), daemon=True).start()

    def convert_all(self, jobs, mod, ffmpeg):
        import contextlib
        import io
        done = 0
        for path, fit, cut_bars, seconds in jobs:
            self.say("converting " + os.path.basename(path) + " ...")
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    mvp.pack(path, mod, ffmpeg, FPS, W, H, 5, float(seconds) if seconds else None, fit,
                             "auto" if cut_bars else "keep")
                done += 1
            except SystemExit as e:
                self.say("failed: " + str(e)[-600:])
            except Exception as e:  # keep going with the other clips
                self.say("failed: %s" % e)
            for line in buf.getvalue().splitlines():
                self.say(line)
            self.log_queue.put(("progress", done))
        self.register(mod)
        self.log_queue.put(("finished", done, len(jobs)))

    def handle_event(self, ev):
        if ev[0] == "progress":
            self.progress.config(value=self.progress["value"] + 1)
        elif ev[0] == "finished":
            self.busy = False
            self.convert_button.config(state="normal")
            self.refresh_pack()
            self.status.set("Converted %d of %d clips. Start the game to watch them on the Live TV channel."
                            % (ev[1], ev[2]))
            if ev[1] == ev[2]:
                self.clips.clear()
                self.clip_list.delete(0, "end")
                self.screen.delete("all")


def main():
    root = tk.Tk()
    try:
        icon = tk.PhotoImage(file=os.path.join(RESOURCES, "icon.png"))
        root.iconphoto(True, icon)
        root._icon = icon
    except tk.TclError:
        pass  # no icon.png next to it: the default icon
    try:
        ttk.Style().theme_use("vista" if os.name == "nt" else "clam")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
