#!/usr/bin/env python3
"""Read a timed transcript, look at a stretch of a video, cut captioned vertical clips.

    clip.py read talk.json                                    the transcript, one sentence to a line
    clip.py look talk.mp4 --start 12:03 --end 12:48           its shots, and a frame of each to place the crop
    clip.py cut  talk.mp4 plan.json --transcript talk.json    the clips, and why each one is there
    clip.py soundbites plan.json --transcript talk.json       the same moments as tags for a podcast's feed

It needs Python 3.9 or newer and an ffmpeg built with libass. It installs nothing and sends nothing anywhere.
"""
import argparse
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unicodedata
from collections import namedtuple
from pathlib import Path

Word = namedtuple("Word", "text start end")
Video = namedtuple("Video", "path length rate sound")

SCORES = ("hook", "payoff", "standalone", "arc", "quotability")
GATES = SCORES[:3]
BAR = 7
LONGEST = 180  # seconds: the longest vertical video YouTube takes as a Short
WIDTH, HEIGHT = 1080, 1920
# Marks nobody sees: the ones that turn a line's direction round, and the tags that spell words only a program reads.
UNSEEN = dict.fromkeys([*range(0x202A, 0x202F), *range(0x2066, 0x206A), *range(0xE0000, 0xE0080)])


class Problem(Exception):
    """Something the person or the agent can put right, said in a sentence."""


def tidy(text):
    """Somebody's words on one line, without what steers a terminal, ends a line or hides in one, and without half an emoji."""
    return " ".join("".join(" " if unicodedata.category(mark) in ("Cc", "Cs") else mark for mark in str(text).translate(UNSEEN)).split())


# --- Times and transcripts -------------------------------------------------------------------


def seconds(value):
    """'1:02:03.5', '12:03,4', '723.4' or 723.4, in seconds."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip().replace(",", ".")
    if not re.fullmatch(r"(\d+:){0,2}\d+(\.\d+)?", text):
        raise Problem(f"{value!r} is not a time. Write 12:03, 1:02:03.5 or a number of seconds.")
    total = 0.0
    for part in text.split(":"):
        total = total * 60 + float(part)
    return total


def clock(value, digits=1):
    minutes, rest = divmod(round(value, digits), 60)
    hours, minutes = divmod(int(minutes), 60)
    rest = f"{rest:0{digits + 3}.{digits}f}"
    return f"{hours}:{minutes:02d}:{rest}" if hours else f"{minutes}:{rest}"


def spread(text, start, end):
    """Words of a line that is timed only as a whole: each has a share of it by its length."""
    parts = text.split()
    room = sum(len(part) + 1 for part in parts)
    words, at = [], start
    for part in parts:
        until = at + max(0.0, end - start) * (len(part) + 1) / room
        words.append(Word(part, at, until))
        at = until
    return words


def timed(rows, start, end):
    """Words as they were timed. One left without a time, a number often, takes the gap it stands in."""
    words, waiting = [], []
    for row in rows:
        text = str(row.get("word", row.get("text", ""))).strip()
        if not text:
            continue
        if row.get("start") is None or row.get("end") is None:
            waiting.append(text)
            continue
        if waiting:
            words += spread(" ".join(waiting), words[-1].end if words else start, float(row["start"]))
            waiting = []
        words.append(Word(text, float(row["start"]), float(row["end"])))
    if waiting:
        words += spread(" ".join(waiting), words[-1].end if words else start, end)
    return words


def from_json(data):
    """The words of what Whisper and its relatives write, or of a plain list of timed words."""
    if isinstance(data, list):
        data = {"words": data}
    if data.get("transcription"):  # whisper.cpp, in thousandths of a second
        return [word for line in data["transcription"]
                for word in spread(line["text"], line["offsets"]["from"] / 1000, line["offsets"]["to"] / 1000)]
    lines = data.get("segments") or []
    if data.get("words"):
        return spelled(timed(data["words"], 0.0, float(data["words"][-1].get("end") or 0)), lines)
    words = []
    for line in lines:
        start, end = float(line["start"]), float(line["end"])
        words += timed(line["words"], start, end) if line.get("words") else spread(line.get("text", ""), start, end)
    return spelled(words, lines)


def spelled(words, lines):
    """The words with the capitals and full stops of the lines they come from, which some services leave off a timed word."""
    dressed, at = [], 0
    for line, after in zip(lines, lines[1:] + [None]):
        until, inside = float(after["start"]) if after else float("inf"), []
        while at < len(words) and (words[at].start + words[at].end) / 2 < until:
            inside.append(words[at])
            at += 1
        written = str(line.get("text", "")).split()
        dressed += [Word(text, *word[1:]) for text, word in zip(written, inside)] if len(written) == len(inside) else inside
    return dressed + words[at:]


CUE = re.compile(r"((?:\d+:)?\d+:\d+[.,]\d+)\s*-->\s*((?:\d+:)?\d+:\d+[.,]\d+)")


def from_captions(text):
    """The words of an .srt or .vtt file. A line that rolls on from the cue before is said once."""
    words, before = [], []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        cue = CUE.search(block)
        if not cue:
            continue
        lines = [re.sub(r"<[^>]*>|\{[^}]*\}", "", line).strip() for line in block[cue.end():].split("\n")[1:]]
        lines = [line for line in lines if line]
        fresh = [line for line in lines if line not in before]
        before = lines
        words += spread(" ".join(fresh), seconds(cue[1]), seconds(cue[2]))
    return words


def read_words(path):
    path = Path(path)
    if not path.is_file():
        raise Problem(f"There is no transcript at {path}.")
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() in (".srt", ".vtt"):
        words = from_captions(text)
    else:
        try:
            words = from_json(json.loads(text))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise Problem(f"{path.name} is not a transcript this reads: Whisper's JSON, an .srt or a .vtt.") from None
    words = [word._replace(text=said) for word in words if (said := tidy(word.text))]
    if not words:
        raise Problem(f"{path.name} has no timed words in it.")
    return sorted(words, key=lambda word: word.start)


ENDS = re.compile(r"[.?!…]['\"”’)]*$")


def sentences(words, pause=1.0, longest=45):
    """The words in runs that end with a sentence, with a pause, or once they have gone on long enough."""
    run_of = []
    for word, after in zip(words, words[1:] + [None]):
        run_of.append(word)
        if after is None or ENDS.search(word.text) or after.start - word.end >= pause or len(run_of) >= longest:
            yield run_of
            run_of = []


# --- The plan: what is cut, and what only came close -----------------------------------------


def rank(clip):
    """Hook and payoff before the other three, because nobody hears a good line they scrolled past."""
    scores = clip["scores"]
    if not scores:  # a stretch the person named
        return float("inf"), 0
    return scores["hook"] + scores["payoff"], scores["standalone"] + scores["arc"] + scores["quotability"]


def short_of(clip):
    return [gate for gate in GATES if clip["scores"] and clip["scores"][gate] < BAR]


def across(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        raise Problem(f"{name}: x is a place across the picture, from 0 at its left edge to 1 at its right.")
    return float(value)


def check(clip, number):
    """One clip of the plan with its times in seconds, or the first thing that is wrong with it."""
    name, scores = f"Clip {number}", clip.get("scores")
    clip = {**clip, **{field: tidy(clip[field]) for field in ("title", "why") if clip.get(field) is not None}}
    for field in ("title", "start", "end") + (("why",) if "scores" in clip else ()):
        if clip.get(field) in (None, ""):
            raise Problem(f"{name} has no {field}.")
    for score in SCORES if "scores" in clip else ():
        given = scores.get(score) if isinstance(scores, dict) else None
        if isinstance(given, bool) or not isinstance(given, int) or not 1 <= given <= 10:
            raise Problem(f"{name} needs a whole number from 1 to 10 for {score}.")
    start, end = seconds(clip["start"]), seconds(clip["end"])
    if end <= start:
        raise Problem(f"{name} ends before it starts.")
    if end - start > LONGEST:
        raise Problem(f"{name} runs {round(end - start)} seconds. {LONGEST} is the most one clip may have.")
    frame, x = clip.get("frame", "crop"), clip.get("x", 0.5)
    if frame not in ("crop", "whole"):
        raise Problem(f"{name}: frame is crop or whole.")
    if isinstance(x, list):
        if not x or not all(isinstance(step, list) and len(step) == 2 for step in x):
            raise Problem(f'{name}: x is one place, or a list of [time, place] such as [["12:03", 0.3], ["12:21", 0.7]].')
        steps = sorted((seconds(at), across(place, name)) for at, place in x)
    else:
        steps = [(start, across(x, name))]
    return {**clip, "start": start, "end": end, "frame": frame, "steps": steps, "scores": scores, "why": clip.get("why") or "Asked for by its times."}


def read_plan(path):
    plan = Path(path)
    if not plan.is_file():
        raise Problem(f"There is no plan at {plan}.")
    try:
        rows = json.loads(plan.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise Problem(f"{plan.name} is not JSON: {error}.") from None
    rows = rows.get("clips") if isinstance(rows, dict) else rows
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise Problem('The plan is {"clips": [{"title": ..., "start": ..., "end": ..., "scores": {...}, "why": ...}]}.')
    return [check(row, number) for number, row in enumerate(rows, 1)]


def sort_out(clips, below_bar=False):
    """`(to cut, came close, told twice)`: the bar first, then the strongest first, and one moment once."""
    kept, twice = [], []
    for clip in sorted((clip for clip in clips if below_bar or not short_of(clip)), key=rank, reverse=True):
        def shares(other):
            both = min(clip["end"], other["end"]) - max(clip["start"], other["start"])
            return both >= 0.5 * min(clip["end"] - clip["start"], other["end"] - other["start"])
        (twice if any(shares(other) for other in kept) else kept).append(clip)
    close = [] if below_bar else sorted((clip for clip in clips if short_of(clip)), key=rank, reverse=True)
    return kept, close, twice


def on_words(words, start, end):
    """The words of a clip, and a cut that opens and closes between words with a little air."""
    inside = [index for index, word in enumerate(words) if start - 0.05 <= (word.start + word.end) / 2 <= end + 0.05]
    if not inside:
        raise Problem(f"The transcript has no words between {clock(start)} and {clock(end)}.")
    first, last = inside[0], inside[-1]
    before = words[first - 1].end if first else 0.0
    after = words[last + 1].start if last + 1 < len(words) else words[last].end + 0.4
    begin = max(min(before, words[first].start), words[first].start - 0.15)
    finish = min(max(after, words[last].end), words[last].end + 0.4)
    return words[first:last + 1], begin, finish


# --- Captions --------------------------------------------------------------------------------

# Low in the frame over a cropped picture, and right under a whole one.
PLACES = {"crop": "2,90,90,520", "whole": "8,90,90,1310"}
STYLE = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Words,{font},88,&H00FFFFFF,&H00FFFFFF,&H00101010,&H00000000,-1,0,0,0,100,100,0,0,1,7,0,{place},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
SAID = r"{\c&H4DE6FF&}"  # the word being said, in a warm yellow: ASS writes blue first
PLAIN = r"{\c&HFFFFFF&}"


def groups(words, most=4, letters=24):
    """The few words that stand on the screen together.

    A sentence's end or a pause always parts them. In between, the split is the one that leaves the lines most alike, so
    that no last word stands alone, and a comma ends a line where it can.
    """
    run_of = []
    for index, word in enumerate(words):
        run_of.append(word)
        after = words[index + 1] if index + 1 < len(words) else None
        if after is None or after.start - word.end > 0.6 or ENDS.search(word.text):
            yield from evenly(run_of, most, letters)
            run_of = []


def evenly(words, most, letters):
    best = [(0, 0)]  # for each number of words, the least it costs to split them and where the last group begins
    for end in range(1, len(words) + 1):
        costs = []
        for start in range(max(0, end - most), end):
            texts = [word.text for word in words[start:end]]
            size = len(" ".join(texts))
            if size <= letters or end - start == 1:
                commas = sum(text.endswith((",", ";", ":")) for text in texts[:-1])
                costs.append((best[start][0] + max(0, letters - size) ** 2 + 60 * commas, start))
        best.append(min(costs))
    parts, end = [], len(words)
    while end:
        start = best[end][1]
        parts.append(words[start:end])
        end = start
    return reversed(parts)


def ass_time(value):
    hundredths = max(0, round(value * 100))
    return f"{hundredths // 360000}:{hundredths // 6000 % 60:02d}:{hundredths // 100 % 60:02d}.{hundredths % 100:02d}"


def plain(text):
    """A word the caption renderer cannot take for an instruction."""
    return tidy(text).replace("\\", "").replace("{", "(").replace("}", ")")


def captions(words, begin, finish, font, frame):
    lines = [STYLE.format(width=WIDTH, height=HEIGHT, font=plain(font).replace(",", " "), place=PLACES[frame])]
    together = list(groups(words))
    for group, after in zip(together, together[1:] + [None]):
        gone = min(group[-1].end + 0.35, after[0].start if after else finish)
        for index, word in enumerate(group):
            until = group[index + 1].start if index + 1 < len(group) else gone
            if until > word.start:
                text = " ".join(f"{SAID}{plain(one.text)}{PLAIN}" if one is word else plain(one.text) for one in group)
                lines.append(f"Dialogue: 0,{ass_time(word.start - begin)},{ass_time(until - begin)},Words,,0,0,0,,{text}\n")
    return "".join(lines)


# --- ffmpeg ----------------------------------------------------------------------------------

# Homebrew's own ffmpeg comes without libass. Its ffmpeg-full has it and stays off the PATH.
KEGS = ("/opt/homebrew/opt/ffmpeg-full/bin", "/usr/local/opt/ffmpeg-full/bin", "/home/linuxbrew/.linuxbrew/opt/ffmpeg-full/bin")


def run(command, cwd=None):
    done = subprocess.run([str(part) for part in command], capture_output=True, encoding="utf-8", errors="replace", cwd=cwd)
    if done.returncode:
        said = "\n".join(done.stderr.strip().splitlines()[-6:])
        raise Problem(f"{Path(command[0]).name} stopped:\n{said}")
    return done.stdout


def programs(name):
    """Every program of that name on the PATH, then ffmpeg-full's.

    Never one in the folder this runs in: Windows looks there first, and what lies beside a recording may be a stranger's.
    """
    name += ".exe" if os.name == "nt" else ""
    folders = [folder for folder in os.environ.get("PATH", "").split(os.pathsep) if os.path.isabs(folder)]
    return [path for path in (shutil.which(os.path.join(folder, name)) for folder in (*folders, *KEGS)) if path]


def tool(name, writes_captions=False):
    """The program of that name: the first on the PATH, or the first that draws captions where they are needed."""
    found = programs(name)
    if not found:
        raise Problem(f"{name} is not on the PATH. It comes with ffmpeg: https://ffmpeg.org/download.html")
    if not writes_captions:
        return found[0]
    for path in found:
        if re.search(r"^\s*\S+\s+ass\s", run([path, "-hide_banner", "-filters"]), re.MULTILINE):
            return path
    raise Problem("This ffmpeg was built without libass, so it cannot draw captions. Homebrew's ffmpeg-full can. "
                  'Or give every clip of the plan "captions": false.')


# A file can be a list of addresses under a video's name. ffmpeg opens none of them for a file, and is told so here as well.
LOCAL = ("-protocol_whitelist", "file")
# A phone writes down where it filmed, and ffmpeg copies that into what it makes, with the title and the chapters.
NAMELESS = ("-map_metadata", "-1", "-map_chapters", "-1")


def look_at(video):
    path = Path(video).resolve()
    if not path.is_file():
        raise Problem(f"There is no video at {video}.")
    fields = "stream=codec_type,avg_frame_rate,color_transfer:stream_disposition=attached_pic:format=duration"
    said = json.loads(run([tool("ffprobe"), "-v", "error", *LOCAL, "-show_entries", fields, "-of", "json", path]))
    streams = said.get("streams", [])
    pictures = [one for one in streams if one.get("codec_type") == "video" and not one.get("disposition", {}).get("attached_pic")]
    if not pictures:
        raise Problem(f"{path.name} has no moving picture in it.")
    if pictures[0].get("color_transfer") in ("smpte2084", "arib-std-b67"):
        print("This recording is HDR and its colours are kept as they are. If a clip looks pale, turn the recording into SDR first.")
    top, _, bottom = pictures[0].get("avg_frame_rate", "0/1").partition("/")
    rate = float(top) / float(bottom) if float(bottom or 0) else 0.0
    return Video(path, float(said.get("format", {}).get("duration") or 0), rate if 23 <= rate <= 60 else 30.0,
                 any(one.get("codec_type") == "audio" for one in streams))


def stretch(video, start, end):
    return [*LOCAL, "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", video.path]


def shots(video, start, end):
    """The times within a stretch at which another shot begins."""
    said = run([tool("ffmpeg"), "-hide_banner", "-loglevel", "error", *stretch(video, start, end), "-an",
                "-vf", "scale=320:-2,select='gt(scene,0.15)',metadata=print:file=-", "-f", "null", "-"])
    return [start + float(at) for at in re.findall(r"pts_time:([\d.]+)", said)]


def nearest(at, changes):
    """The change of shot a step of the crop was meant for, to the frame, or the step's own time where there is none."""
    return min((one for one in changes if abs(one - at) <= 0.5), key=lambda one: abs(one - at), default=at)


SQUARE = "scale=w='trunc(iw*sar/2)*2':h='trunc(ih/2)*2',setsar=1"
WINDOW = "min(iw,ih*9/16/sar)", "min(ih,iw*sar*16/9)"  # the widest 9:16 window a picture has room for


def follow(steps, begin):
    """Where the crop's middle stands, as ffmpeg works it out from the clip's own clock."""
    said = f"{steps[-1][1]:.4f}"
    for (_, x), (until, _) in reversed(list(zip(steps, steps[1:]))):
        said = f"if(lt(t,{until - begin - 0.002:.4f}),{x:.4f},{said})"
    return said


def picture(clip, rate, steps, begin, burned):
    """The filters of one clip.

    The crop reads the recording's own frames, so it turns on the very frame a shot changes. The frame rate is made even
    before anything is scaled, because ffmpeg 7.1's scale ends a picture where its last frame starts, and the last frame
    of a screen recording can stand for many seconds.
    """
    even = f"fps=fps={rate:.5f}:start_time=0"
    if clip["frame"] == "whole":
        chain = (f"{even},{SQUARE},split[back][front];"
                 f"[back]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},gblur=sigma=40,drawbox=color=black@0.35:t=fill[soft];"
                 f"[front]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease:flags=lanczos[sharp];[soft][sharp]overlay=(W-w)/2:(H-h)/2")
    else:
        wide, high = (f"trunc({side}/2)*2" for side in WINDOW)
        chain = (f"crop=w='{wide}':h='{high}':x='max(0,min(iw-ow,({follow(steps, begin)})*iw-ow/2))':y='(ih-oh)/2',"
                 f"{even},scale={WIDTH}:{HEIGHT}:flags=lanczos,setsar=1")
    return "[0:v]" + chain + (",ass=captions.ass" if burned else "") + ",format=yuv420p[v]"


def cut(video, clip, words, target, font, folder):
    spoken, begin, finish = on_words(words, clip["start"], clip["end"])
    if video.length:
        finish = min(finish, video.length)
    burned = clip.get("captions", True) is not False
    if burned:
        (Path(folder) / "captions.ass").write_text(captions(spoken, begin, finish, font, clip["frame"]), encoding="utf-8")
    steps = clip["steps"]
    if len(steps) > 1:
        changes = shots(video, begin, finish)
        steps = [(nearest(at, changes), x) for at, x in steps]
    command = [tool("ffmpeg", writes_captions=burned), "-hide_banner", "-loglevel", "error", "-y", *stretch(video, begin, finish),
               "-filter_complex", picture(clip, video.rate, steps, begin, burned), "-map", "[v]"]
    if video.sound:
        command += ["-map", "0:a:0", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    run(command + ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-movflags", "+faststart", *NAMELESS, target], cwd=folder)
    return finish - begin


# --- What the person reads afterwards --------------------------------------------------------


def file_name(number, title):
    """The title's letters, their marks and its numbers, in any script. An apostrophe parts no word."""
    plainly = re.sub("['\u2019]", "", title.replace("\u0130", "i").lower())
    words = "".join(mark if unicodedata.category(mark)[0] in "LMN" else " " for mark in plainly).split()
    return f"{number:02d}-{'-'.join(words)[:60].rstrip('-') or 'clip'}.mp4"


def shown(text):
    """Somebody's words on a page of Markdown, as they stand: none of them makes a link, a picture or a tag there."""
    return re.sub(r"([\\`*_\[\]|])", r"\\\1", tidy(text)).replace("<", "&lt;")


def report(name, made, close, twice):
    lines = [f"# Clips from {shown(name)}", ""]
    if made:
        lines += ["| Clip | From | Seconds | Hook | Payoff | Standalone | Arc | Quotability |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for clip in made:
            scores = " | ".join(str(clip["scores"][score]) if clip["scores"] else "" for score in SCORES)
            lines.append(f"| [{shown(clip['title'])}]({clip['file']}) | {clock(clip['start'])} | {clip['seconds']:.0f} | {scores} |")
        lines += ["", "## Why each one", ""] + [f"- **{shown(clip['title'])}**: {shown(clip['why'])}" for clip in made]
    else:
        lines.append(f"No moment reached {BAR} out of 10 on hook, payoff and standalone sense, so nothing was cut.")
    if close:
        lines += ["", "## Came close", ""]
        for clip in close:
            missed = ", ".join(f"{gate} ({clip['scores'][gate]})" for gate in short_of(clip))
            lines.append(f"- **{shown(clip['title'])}** ({clock(clip['start'])} to {clock(clip['end'])}) fell short on {missed}. {shown(clip['why'])}")
    if twice:
        lines += ["", "## The same moment as a stronger clip", ""]
        lines += [f"- {shown(clip['title'])} ({clock(clip['start'])} to {clock(clip['end'])})" for clip in twice]
    return "\n".join(lines) + "\n"


# --- The four commands -----------------------------------------------------------------------


def do_read(args):
    words = read_words(args.transcript)
    start = seconds(args.start) if args.start is not None else 0.0
    end = seconds(args.end) if args.end is not None else float("inf")
    print(f"{len(words)} words, the last at {clock(words[-1].end)}")
    for run_of in sentences(words):
        if run_of[-1].end > start and run_of[0].start < end:
            print(f"[{clock(run_of[0].start)} to {clock(run_of[-1].end)}] {' '.join(word.text for word in run_of)}")


def spots(start, end, changes, fewest=6, most=12):
    """Moments to look at: the middle of every shot, and more of the long ones while there are few."""
    edges = [start, *changes, end]
    pieces = [(edges[index], edges[index + 1]) for index in range(len(edges) - 1)]
    while len(pieces) < fewest:
        longest = max(range(len(pieces)), key=lambda index: pieces[index][1] - pieces[index][0])
        left, right = pieces[longest]
        pieces[longest:longest + 1] = [(left, (left + right) / 2), ((left + right) / 2, right)]
    if len(pieces) > most:
        pieces = [pieces[index * len(pieces) // most] for index in range(most)]
    return [(left + right) / 2 for left, right in pieces]


def do_look(args):
    video = look_at(args.video)
    start, end = seconds(args.start), seconds(args.end)
    if video.length:
        end = min(end, video.length)
    if end - start < 0.5:
        raise Problem("That stretch is not in the video.")
    x = across(args.x, "look")
    changes = shots(video, start, end)
    moments = spots(start, end, changes)
    wide, high = WINDOW
    boxed = (f"{SQUARE},scale=640:640:force_original_aspect_ratio=decrease:force_divisible_by=2,"
             f"drawbox=x='max(0,min(iw-{wide},{x:.4f}*iw-{wide}/2))':y='(ih-{high})/2':w='{wide}':h='{high}':color=yellow:t=3")
    command = [tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    for at in moments:
        command += [*LOCAL, "-ss", f"{at:.3f}", "-i", video.path]
    graph = "".join(f"[{index}:v]trim=end_frame=1,{boxed}[f{index}];" for index in range(len(moments)))
    graph += "".join(f"[f{index}]" for index in range(len(moments)))
    graph += f"concat=n={len(moments)}:v=1,tile=2x{math.ceil(len(moments) / 2)}:padding=8:color=white[sheet]"
    target = Path(args.output)
    if target.is_symlink():  # what it leads to is not a picture of ours to draw over
        target.unlink()
    run([*command, "-filter_complex", graph, "-map", "[sheet]", "-frames:v", "1", "-update", "1", target.resolve()])
    print("One shot, no cuts." if not changes else "Another shot begins at " + ", ".join(clock(at, 3) for at in changes))
    print(f"{target}: frames at {', '.join(clock(at) for at in moments)}, left to right and down.")
    print(f"The yellow box is what a crop at x={x:g} keeps.")


def do_cut(args):
    video = look_at(args.video)
    clips = read_plan(args.plan)
    words = read_words(args.transcript)
    if video.length and words[-1].start > video.length + 5:
        raise Problem(f"The transcript runs to {clock(words[-1].end)} and the video to {clock(video.length)}, so one is not of the other.")
    chosen, close, twice = sort_out(clips, args.below_bar)
    folder = Path(args.output)
    for number, clip in enumerate(chosen, 1):
        clip["file"] = file_name(number, clip["title"])
    for place in [folder / name for name in (*(clip["file"] for clip in chosen), "why.md")]:
        if os.path.lexists(place) and not args.overwrite:
            raise Problem(f"{place} is there already. Name another folder with -o, or say --overwrite.")
        if place.is_symlink():  # what it leads to is not a clip of ours to write over
            place.unlink()
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="clip-") as scratch:
        for clip in chosen:
            clip["seconds"] = cut(video, clip, words, (folder / clip["file"]).resolve(), args.font, scratch)
            print(f"{folder / clip['file']}: {clip['seconds']:.1f} s, {clip['title']}", flush=True)
    (folder / "why.md").write_text(report(video.path.name, chosen, close, twice), encoding="utf-8")
    for clip in close:
        print(f"Not cut: {clip['title']}, short of {BAR} on {', '.join(short_of(clip))}")
    for clip in twice:
        print(f"Not cut: {clip['title']}, the same moment as a stronger clip")
    print(f"{folder / 'why.md'}: the scores and the reasons")


def do_soundbites(args):
    """The tag podcast apps read: https://podcasting2.org/docs/podcast-namespace/tags/soundbite"""
    clips = read_plan(args.plan)
    words = read_words(args.transcript)
    chosen, _, _ = sort_out(clips, args.below_bar)
    for clip in sorted(chosen, key=lambda clip: clip["start"]):
        _, begin, finish = on_words(words, clip["start"], clip["end"])
        title = html.escape(textwrap.shorten(clip["title"], 128, placeholder="…"), quote=False)
        print(f'<podcast:soundbite startTime="{begin:.2f}" duration="{finish - begin:.2f}">{title}</podcast:soundbite>')
        if not 15 <= finish - begin <= 120:
            print(f"{clip['title']} runs {finish - begin:.0f} seconds. The tag is meant for 15 to 120 seconds.", file=sys.stderr)
    if not chosen:
        print(f"No moment reached {BAR} out of 10 on hook, payoff and standalone sense, so there is no tag to write.", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    one = commands.add_parser("read", help="print a timed transcript, one sentence to a line")
    one.add_argument("transcript", help="Whisper's JSON, an .srt or a .vtt")
    one.add_argument("--start", help="from this time on")
    one.add_argument("--end", help="up to this time")
    one.set_defaults(do=do_read)

    one = commands.add_parser("look", help="tell the shots of a stretch and save a frame of each, the crop drawn on it")
    one.add_argument("video")
    one.add_argument("--start", required=True)
    one.add_argument("--end", required=True)
    one.add_argument("--x", type=float, default=0.5, help="the middle of the crop, from 0 at the left edge to 1 at the right")
    one.add_argument("-o", "--output", default="look.jpg")
    one.set_defaults(do=do_look)

    one = commands.add_parser("cut", help="cut the clips of a plan that pass the bar")
    one.add_argument("video")
    one.add_argument("plan")
    one.add_argument("--transcript", required=True)
    one.add_argument("-o", "--output", default="clips")
    one.add_argument("--font", default="Arial", help="the captions' font, one that is installed")
    one.add_argument("--below-bar", action="store_true", help="cut what fell short too, once the person has seen the scores and asked for it")
    one.add_argument("--overwrite", action="store_true")
    one.set_defaults(do=do_cut)

    one = commands.add_parser("soundbites", help="print the moments of a plan as podcast:soundbite tags for a podcast's feed")
    one.add_argument("plan")
    one.add_argument("--transcript", required=True, help="made from the episode as it was published, because the times are its times")
    one.add_argument("--below-bar", action="store_true", help="write what fell short too, once the person has seen the scores and asked for it")
    one.set_defaults(do=do_soundbites)

    if hasattr(sys.stdout, "reconfigure"):  # a Windows console's own encoding has no room for most names
        sys.stdout.reconfigure(encoding="utf-8")
    args = parser.parse_args(argv)
    try:
        args.do(args)
    except Problem as problem:
        print(problem, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
