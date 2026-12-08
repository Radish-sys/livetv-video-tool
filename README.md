# Live TV video tool

Turns your clips (mp4, webm, anything ffmpeg reads) into videos for
[Live TV](https://steamcommunity.com/sharedfiles/filedetails/?id=3852792654), the Project Zomboid
Build 42 mod that plays video on TVs in [Viewpoint](https://steamcommunity.com/sharedfiles/filedetails/?id=3809306528)'s view.

You put the videos in a small mod of your own, a *video pack*, so you can add videos without waiting
on Live TV updates. Each clip becomes a song that
[Live Radio Stations](https://steamcommunity.com/sharedfiles/filedetails/?id=3852682116) plays on a
TV station, and Live TV shows the picture in sync with it.

## Quickest: the download

From this repo's **Releases** (on the right of the repo page), download **`LiveTV-Video-Tool-vX.Y.zip`**,
unzip it anywhere, and double-click **`LiveTV Video Tool.exe`**. ffmpeg comes with it; no Python needed.
Windows may warn about an unknown app the first time: More info, Run anyway.

Then skip to [The easy way: the window](#the-easy-way-the-window).

## 1. Get Python and ffmpeg (once)

- **Python 3.8 or newer**: install it from [python.org](https://www.python.org/downloads/).
  In the installer, tick **Add python.exe to PATH**.
- **ffmpeg**: download a Windows build from [gyan.dev](https://www.gyan.dev/ffmpeg/builds/)
  (the "essentials" zip), unzip it, and note where `bin\ffmpeg.exe` is. (Or put `ffmpeg.exe` next to
  `make_video_pack.py`, or on your PATH, and skip `--ffmpeg` below.)

Then download this repo (Code, Download ZIP) and unzip it. You need `LiveTV Video Tool.pyw` and
`make_video_pack.py`, in the same folder.

## The easy way: the window

![The LiveTV Video Tool window](screenshot.png)

Double-click **`LiveTV Video Tool.exe`** (or **`LiveTV Video Tool.pyw`** with Python).

- **New pack...** makes a video pack mod for you (step 2 below, done), ready for the Workshop: it goes in
  `Zomboid\Workshop\<mod id>` with `workshop.txt` and a preview picture. The game loads it from there
  too, so you can test it first and then upload it from the game's Workshop menu without moving
  anything. Or **Browse...** to an existing pack's `42` folder.
- If ffmpeg isn't next to the tool (running the `.pyw` with Python), an **ffmpeg** box appears: point it
  at `ffmpeg.exe`.
- **Add clips...**, pick one, and press **Play**: the preview shows it exactly as it will look on the TV,
  with the shape and bar settings you choose. Drag the slider to look around.
- **Videos in this pack** lists what's already there, with length and size; **Delete** removes one.
- **Convert** turns all the listed clips into videos in the pack.

Then carry on at [4. Play them](#4-play-them). Steps 2 and 3 are the same thing done by hand.

## 2. Make your video pack mod (once)

In `C:\Users\YOU\Zomboid\mods`, make this:

```
MyLiveTVVideos\
  common\            (empty folder)
  42\
    mod.info
```

`mod.info` (a text file):

```
name=My Live TV Videos
id=MyLiveTVVideos
require=\LiveTV,\LiveRadioStations
versionMin=42.22
```

Pick your own name and id (letters and digits, no spaces in the id).

## 3. Convert your clips

Open Command Prompt and run (one line; change the paths to yours):

```
python "C:\tools\make_video_pack.py" "C:\clips\funny1.mp4" "C:\clips\funny2.mp4" --mod "C:\Users\YOU\Zomboid\mods\MyLiveTVVideos\42" --ffmpeg "C:\ffmpeg\bin\ffmpeg.exe"
```

Give it as many clips as you like. It prints one line per clip, then `registered N videos`.

Each clip becomes a song named `LiveTV` + its file name (letters and digits only), so `funny1.mp4` is
`LiveTVfunny1`. Rename your files first if you want nicer names. Converting a clip with the same name
again replaces it.

## 4. Play them

- Enable your pack in the mod list, with Live TV, Live Radio Stations, Viewpoint and ZombieBuddy, and
  start the game.
- The **Live TV** channel plays every installed video by itself.
- To put them on another TV station: right-click the world, **Radio Stations**, pick the station, tick
  the songs.
- On a server, the pack goes in the server's mod list like any mod: upload it to the Workshop first
  (below).

## 5. Upload your pack to the Workshop

A pack made with **New pack...** is already in your `Zomboid\Workshop` folder, ready to go.

**1.** On the game's main menu, click **Workshop**.

![Main menu](docs/upload-1-main-menu.png)

**2.** Click **Create and update items**.

![Workshop menu](docs/upload-2-workshop-menu.png)

**3.** Pick your pack's folder (here `brainrotpak`) and click **Next**.

![Choose the folder](docs/upload-3-choose-folder.png)

**4.** Check the title, description, tags and visibility, then **Next**. They come from your pack's
`workshop.txt`. It starts as **Unlisted** (only people with the link can find it); pick **Public** to
list it. The picture is the pack's `preview.png`: replace that file to use your own.

![Item details](docs/upload-4-item-details.png)

**5.** The first time, pick **This is a new workshop item**. To update it later, pick **existing item**
and enter its Workshop ID (the number at the end of its Workshop page's address).

![New or existing](docs/upload-5-new-or-existing.png)

**6.** Click **OK** to confirm, and wait for the upload to finish.

![Confirm](docs/upload-6-confirm-upload.png)

To add more videos later: add clips to the same pack in the tool, **Convert**, and upload it again as
an existing item.

On a server, add the pack's Workshop ID to `WorkshopItems=` and its mod id to `Mods=` in the server's
settings, next to Live TV's.

## Options

| Option | What it does |
|---|---|
| `--fit blur` | (default) A clip that isn't the TV's shape, like a tall phone video, is shown whole, with a blurred copy filling the sides. |
| `--fit fit` | Black bars instead. |
| `--fit fill` | Zoom to fill the screen and crop what sticks out. |
| `--fit stretch` | Squash it to the screen's shape. |
| `--bars keep` | Keep black bars baked into the video (by default they're cut off first). |
| `--seconds 60` | Only the first 60 seconds (handy for testing). |
| `--fps 12` | Smaller files, choppier picture (default 15). |
| `--quality 8` | Smaller files, blurrier picture (default 5; lower is better, 2 to 31). |
| `--width` / `--height` | Picture size (default 320x240). |

## Good to know

- About 10 MB per minute of video. No length limit.
- To remove a video, use **Delete** in the window. By hand: delete its folder in `42\media\livetv` and
  its `.ogg` in `42\media\sound\LiveTV`, then convert a clip into the pack again (that rewrites the
  pack's list of videos).
- If a TV shows the test card instead of your video, look in the game's `console.txt` for lines
  starting with `[Live TV] video`.

## What it writes

Into the pack's `42` folder:

| Path | What |
|---|---|
| `media/sound/LiveTV/<key>.ogg` | The sound. |
| `media/livetv/<key, lower case>/` | The picture: `info.txt`, then `seg0000.txt`, `seg0001.txt`... with one base64 JPEG frame per line. |
| `media/scripts/LiveTV_videos_<mod id>.txt` | A sound entry per video. |
| `media/lua/shared/LiveTV_Videos_<mod id>.lua` | Registers each video as a song, and tells Live TV which mod holds it. |

The format has to match the Live TV version players run; tool 0.15 matches Live TV 0.13.

## Making a release (for the repo owner)

`.github/workflows/build.yml` builds the exe on GitHub's Windows machines and zips it with ffmpeg and
ffmpeg's license. Push a version tag and the zip is attached to a new release:

```
git tag v0.15
git push origin v0.15
```
