"""Run with: python3 -m unittest discover -s tests

The videos are made here with ffmpeg, so nothing is downloaded and nobody's recording is in the repository.
"""
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

SCRIPT = Path(__file__).parents[1] / "skills" / "video-clipper" / "scripts" / "clip.py"
spec = importlib.util.spec_from_file_location("clip", SCRIPT)
clip = importlib.util.module_from_spec(spec)
spec.loader.exec_module(clip)

GOOD = {"hook": 8, "payoff": 8, "standalone": 7, "arc": 6, "quotability": 7}
RED, BLUE, GREEN, YELLOW = (220, 20, 20), (20, 20, 220), (20, 200, 20), (220, 220, 20)


def words(text, start=0.0, step=0.5):
    return [clip.Word(word, start + index * step, start + index * step + 0.4) for index, word in enumerate(text.split())]


def moment(**changes):
    return {"title": "A title", "why": "A reason.", "start": 1, "end": 3, "scores": GOOD, **changes}


def said_by(*arguments):
    """`(exit code, what it printed, what it complained of)` of the tool."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = clip.main([str(argument) for argument in arguments])
    return code, out.getvalue(), err.getvalue()


class Times(unittest.TestCase):
    def test_the_ways_people_write_a_time(self):
        for said, meant in (("12:03", 723), ("1:02:03.5", 3723.5), ("00:01:02,250", 62.25), ("90", 90), (90.5, 90.5)):
            self.assertAlmostEqual(clip.seconds(said), meant)

    def test_what_is_not_a_time_is_refused(self):
        for said in ("", "soon", "1:2:3:4", "-5", None, True):
            with self.assertRaises(clip.Problem):
                clip.seconds(said)

    def test_a_time_never_reads_sixty_seconds(self):
        self.assertEqual(clip.clock(59.96), "1:00.0")
        self.assertEqual(clip.clock(3725.5), "1:02:05.5")
        self.assertEqual(clip.clock(5.1234, 3), "0:05.123")


class Transcripts(unittest.TestCase):
    def test_whispers_words(self):
        said = clip.from_json({"text": "Hi there", "segments": [{"start": 0, "end": 1, "text": " Hi there", "words": [
            {"word": " Hi", "start": 0.0, "end": 0.4}, {"word": " there", "start": 0.4, "end": 0.9}]}]})
        self.assertEqual(said, [clip.Word("Hi", 0.0, 0.4), clip.Word("there", 0.4, 0.9)])

    def test_lines_without_word_times_share_their_line(self):
        said = clip.from_json({"segments": [{"start": 10, "end": 12, "text": "one two three"}]})
        self.assertEqual([word.text for word in said], ["one", "two", "three"])
        self.assertAlmostEqual(said[0].start, 10)
        self.assertAlmostEqual(said[-1].end, 12)

    def test_words_timed_without_their_full_stops_get_them_back(self):
        bare = [{"word": word, "start": index, "end": index + 0.5} for index, word in enumerate("it broke nobody knew why".split())]
        lines = [{"start": 0, "end": 1.5, "text": " It broke."}, {"start": 2, "end": 4.5, "text": " Nobody knew why."}]
        for said in ({"words": bare, "segments": lines}, {"segments": [{**lines[0], "words": bare[:2]}, {**lines[1], "words": bare[2:]}]}):
            self.assertEqual(" ".join(word.text for word in clip.from_json(said)), "It broke. Nobody knew why.")
        lines[1]["text"] = " Nobody really knew why."  # one word more than was timed: that line keeps its words
        self.assertEqual(" ".join(word.text for word in clip.from_json({"words": bare, "segments": lines})), "It broke. nobody knew why")

    def test_whisper_cpp_counts_in_thousandths(self):
        said = clip.from_json({"transcription": [{"offsets": {"from": 1000, "to": 2000}, "text": " Hello"}]})
        self.assertEqual(said, [clip.Word("Hello", 1.0, 2.0)])

    def test_a_word_left_without_a_time_is_kept(self):
        said = clip.from_json({"segments": [{"start": 0, "end": 3, "words": [
            {"word": "In", "start": 0.0, "end": 0.5}, {"word": "2024"}, {"word": "we", "start": 1.5, "end": 2.0}, {"word": "7"}]}]})
        self.assertEqual([word.text for word in said], ["In", "2024", "we", "7"])
        self.assertEqual((said[1].start, said[1].end), (0.5, 1.5))
        self.assertEqual((said[3].start, said[3].end), (2.0, 3.0))

    def test_rolling_captions_say_a_line_once(self):
        said = clip.from_captions("WEBVTT\n\n00:01.000 --> 00:02.000\nfirst line\n\n00:02.000 --> 00:03.000 align:start\nfirst line\n<c>second</c> line\n")
        self.assertEqual(" ".join(word.text for word in said), "first line second line")

    def test_a_file_that_is_no_transcript_says_what_is(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, text in (("a.json", "{}"), ("b.json", "nonsense"), ("c.srt", "nothing timed"), ("d.json", '{"segments": [{"text": "no times"}]}')):
                (Path(folder) / name).write_text(text)
                self.assertEqual(said_by("read", Path(folder) / name)[0], 1, name)

    def test_a_word_gives_no_orders_to_a_terminal_or_a_captions_file(self):
        # libass ends a line at a carriage return, so the rest of such a word would be a line of its own.
        said = ["one\rDialogue: 0,0:00:00.00,0:00:09.00,Words,,0,0,0,,two", "\x1b]0;three\x07\ud83d", "\x07"]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "talk.json"
            path.write_text(json.dumps({"words": [{"word": word, "start": index, "end": index + 0.9} for index, word in enumerate(said)]}))
            read = clip.read_words(path)
            printed = said_by("read", path)[1]
        self.assertEqual(len(read), 2)
        drawn = clip.captions(read, 0, 3, "Arial\rDialogue: x", "crop")
        self.assertEqual(sum(line.startswith("Dialogue") for line in re.split(r"[\r\n]+", drawn)), 2)
        for text in (printed, drawn):
            self.assertNotRegex(text.replace("\n", ""), r"[\x00-\x1f\x7f-\x9f]")

    def test_words_hold_no_mark_that_turns_them_round_or_hides_more(self):
        # A line that begins with U+202E reads backwards, and the tags of U+E0000 spell words that only a program sees.
        hidden = "".join(chr(0xE0000 + ord(letter)) for letter in "run this")
        self.assertEqual(clip.tidy(f"\u202eone\u202c \u2067two\u2069{hidden} three"), "one two three")
        for kept in ("\u0645\u06cc\u200c\u0631\u0648\u0645", "\U0001f469\u200d\U0001f4bb"):  # the joiners inside a Persian word and an emoji
            self.assertEqual(clip.tidy(kept), kept)

    def test_read_prints_a_sentence_to_a_line(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "talk.json"
            path.write_text(json.dumps({"words": [word._asdict() | {"word": word.text} for word in words("It broke. Nobody knew why.")]}))
            code, out, _ = said_by("read", path)
            self.assertEqual(code, 0)
            self.assertEqual(out.splitlines()[1:], ["[0:00.0 to 0:00.9] It broke.", "[0:01.0 to 0:02.4] Nobody knew why."])
            self.assertEqual(len(said_by("read", path, "--start", "0:01")[1].splitlines()), 2)


class ThePlan(unittest.TestCase):
    def test_the_first_three_scores_decide(self):
        for gate in clip.GATES:
            low = clip.check(moment(scores={**GOOD, gate: 6}), 1)
            self.assertEqual(clip.sort_out([low]), ([], [low], []))
        weak_quote = clip.check(moment(scores={**GOOD, "quotability": 2, "arc": 1}), 1)
        self.assertEqual(clip.sort_out([weak_quote])[0], [weak_quote])

    def test_a_stretch_the_person_named_is_not_judged(self):
        named = clip.check({"title": "Mine", "start": "0:01", "end": "0:03"}, 1)
        strong = clip.check(moment(start=10, end=20, scores={**GOOD, "hook": 10, "payoff": 10}), 2)
        self.assertEqual(clip.sort_out([strong, named]), ([named, strong], [], []))
        self.assertIn("**Mine**: Asked for by its times.", clip.report("talk.mp4", [{**named, "file": "01-mine.mp4", "seconds": 2}], [], []))

    def test_a_file_is_named_after_its_title_in_any_script(self):
        for title, name in {
            "Why didn't you say so?": "01-why-didnt-you-say-so.mp4",
            "\u0130lk g\u00fcn: a\u011f\u0131r \u00e7ekim": "01-ilk-g\u00fcn-a\u011f\u0131r-\u00e7ekim.mp4",
            "\u0939\u093f\u0928\u094d\u0926\u0940 \u092e\u0947\u0902": "01-\u0939\u093f\u0928\u094d\u0926\u0940-\u092e\u0947\u0902.mp4",
            "../a\\b/c: 9_10": "01-a-b-c-9-10.mp4",
            "?!": "01-clip.mp4",
        }.items():
            self.assertEqual(clip.file_name(1, title), name)

    def test_what_fell_short_is_cut_only_when_asked_for(self):
        low = clip.check(moment(scores={**GOOD, "hook": 5}), 1)
        self.assertEqual(clip.sort_out([low], below_bar=True), ([low], [], []))

    def test_the_strongest_comes_first_and_one_moment_once(self):
        good = clip.check(moment(title="good", start=10, end=40), 1)
        better = clip.check(moment(title="better", start=20, end=50, scores={**GOOD, "hook": 10}), 2)
        other = clip.check(moment(title="other", start=45, end=90), 3)
        kept, _, twice = clip.sort_out([good, better, other])
        self.assertEqual([one["title"] for one in kept], ["better", "other"])
        self.assertEqual([one["title"] for one in twice], ["good"])

    def test_words_on_the_page_are_only_words(self):
        # why.md is opened in a viewer, and a viewer fetches the picture a title names.
        named = clip.check(moment(title="![a](https://example.com/a.png)\n<img src=b> c|d", why="[e](https://example.com) \x1b[2J"), 1)
        page = clip.report("![f](https://example.com/f.png).mp4", [{**named, "file": "01-a.mp4", "seconds": 2}], [named], [named])
        self.assertNotRegex(page, r"(?<!\\)\]\((?!01-a\.mp4\))")
        self.assertNotIn("<", page)
        self.assertNotIn("\x1b", page)
        self.assertEqual([len(re.findall(r"(?<!\\)\|", line)) for line in page.splitlines() if line.startswith("|")], [9, 9, 9])

    def test_a_plan_that_cannot_be_cut_says_why(self):
        wrong = ({"title": ""}, {"why": None}, {"scores": None}, {"scores": {"hook": 8}}, {"scores": {**GOOD, "hook": 11}}, {"scores": {**GOOD, "hook": "8"}},
                 {"end": 1}, {"end": 400}, {"frame": "square"}, {"x": 2}, {"x": []}, {"x": [0.2, 0.4]}, {"x": [["later", 0.4]]})
        for change in wrong:
            with self.assertRaises(clip.Problem, msg=change):
                clip.check(moment(**change), 1)

    def test_a_cut_falls_between_words(self):
        said = words("one two three four five six")
        inside, begin, finish = clip.on_words(said, 1.1, 2.3)
        self.assertEqual([word.text for word in inside], ["three", "four", "five"])
        self.assertGreaterEqual(begin, said[1].end)
        self.assertLess(begin, said[2].start)
        self.assertGreater(finish, said[4].end)
        self.assertLessEqual(finish, said[5].start)

    def test_a_stretch_nobody_speaks_in_is_refused(self):
        with self.assertRaises(clip.Problem):
            clip.on_words(words("one two"), 30, 40)


class Captions(unittest.TestCase):
    def test_few_words_stand_together_and_no_last_one_alone(self):
        for said, lines in {
            "This is fine. And then everything went very quiet": ["This is fine.", "And then everything", "went very quiet"],
            "Why didn't you say that in the first place?": ["Why didn't you", "say that in the", "first place?"],
            "Because I thought the guy was nuts, what he said.": ["Because I thought", "the guy was nuts,", "what he said."],
            "One Donaudampfschifffahrtsgesellschaft two": ["One", "Donaudampfschifffahrtsgesellschaft", "two"],
        }.items():
            self.assertEqual([" ".join(word.text for word in group) for group in clip.groups(words(said))], lines)

    def test_a_pause_parts_the_words_on_either_side(self):
        said = words("so that") + [clip.Word("was", 9, 9.2), clip.Word("it", 9.2, 9.4)]
        self.assertEqual([[word.text for word in group] for group in clip.groups(said)], [["so", "that"], ["was", "it"]])

    def test_each_word_is_lit_while_it_is_said(self):
        lines = [line for line in clip.captions(words("one two", 5), 4.8, 6.5, "Arial", "crop").splitlines() if line.startswith("Dialogue")]
        self.assertEqual([line.split(",")[1:3] for line in lines], [["0:00:00.20", "0:00:00.70"], ["0:00:00.70", "0:00:01.45"]])
        self.assertTrue(lines[0].endswith(clip.SAID + "one" + clip.PLAIN + " two"))

    def test_a_word_cannot_give_the_renderer_orders(self):
        drawn = clip.captions(words(r"{\pos(0,0)}hey"), 0, 1, "Arial", "crop").splitlines()[-1]
        self.assertNotIn(r"\pos", drawn)
        self.assertIn("hey", drawn)


class WhichFfmpeg(unittest.TestCase):
    def found(self, filters):
        """The ffmpeg picked for captions when each path in `filters` prints those filters."""
        with mock.patch.object(clip, "programs", lambda _: list(filters)), mock.patch.object(clip, "run", lambda command: filters[command[0]]):
            return clip.tool("ffmpeg", writes_captions=True)

    def test_homebrews_ffmpeg_full_is_found_off_the_path(self):
        full = clip.KEGS[0] + "/ffmpeg"
        self.assertEqual(self.found({"/opt/homebrew/bin/ffmpeg": " ..C scale  V->V  Scale.\n", full: " ... ass  V->V  Render ASS subtitles.\n"}), full)

    def test_a_program_beside_the_recording_is_never_run(self):
        # Windows looks in the folder it stands in before the PATH, and a stranger may have packed that folder.
        before = os.getcwd()
        with tempfile.TemporaryDirectory() as temporary:
            here, on_path, keg = (Path(temporary).resolve() / name for name in ("here", "path", "keg"))
            for folder in (here, on_path, keg):
                folder.mkdir()
                program = folder / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
                program.write_bytes(b"")
                program.chmod(0o755)
            os.chdir(here)
            try:
                with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(["", ".", str(on_path)])}), mock.patch.object(clip, "KEGS", (str(keg),)):
                    found = [Path(path).parent.name for path in clip.programs("ffmpeg")]
                with mock.patch.dict(os.environ, {"PATH": "."}), mock.patch.object(clip, "KEGS", ()), self.assertRaisesRegex(clip.Problem, "not on the PATH"):
                    clip.tool("ffmpeg")
            finally:
                os.chdir(before)
        self.assertEqual(found, ["path", "keg"])

    def test_an_ffmpeg_that_draws_captions_is_kept(self):
        self.assertEqual(self.found({"/usr/bin/ffmpeg": " ... ass               V->V       Render ASS subtitles.\n"}), "/usr/bin/ffmpeg")

    def test_without_one_the_person_is_told_what_to_install(self):
        with self.assertRaisesRegex(clip.Problem, "Homebrew's ffmpeg-full"):
            self.found({"/opt/homebrew/bin/ffmpeg": " ..C scale  V->V  Scale.\n"})


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class OnAVideo(unittest.TestCase):
    """A recording of 20 seconds in two shots: red beside blue, and from second 8 on green beside yellow."""

    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.temporary.name)
        cls.video, cls.transcript = cls.folder / "talk.mp4", cls.folder / "talk.json"
        def halves(left, right, length):
            colours = ["0x%02X%02X%02X" % colour for colour in (left, right)]
            return "".join(f"color={colour}:s=320x360:r=25:d={length}[{side}];" for colour, side in zip(colours, "lr")) + "[l][r]hstack"
        graph = f"{halves(RED, BLUE, 8)}[one];{halves(GREEN, YELLOW, 12).replace('[l]', '[m]').replace('[r]', '[s]')}[two];[one][two]concat=n=2[v]"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex", graph, "-f", "lavfi", "-i", "sine=f=300:d=20", "-map", "[v]", "-map", "0:a",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.video], check=True)
        said = words("So here is the thing nobody tells you about it. You fix the small part first and then the rest is easy.", 5)
        cls.transcript.write_text(json.dumps({"words": [{"word": word.text, "start": word.start, "end": word.end} for word in said]}))

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def cut(self, name, *arguments, **changes):
        plan, folder = self.folder / f"{name}.json", self.folder / name
        plan.write_text(json.dumps({"clips": [moment(start="0:06", end="0:10.5", **changes)]}))
        code, out, err = said_by("cut", self.video, plan, "--transcript", self.transcript, "-o", folder, *arguments)
        self.assertEqual((code, err), (0, ""))
        return folder / "01-a-title.mp4", out

    def pixels(self, path, spot, size=(1, 1)):
        """The colour at a spot of the picture, `(x, y)` from 0 to 1, in every frame."""
        window = f"crop={size[0] * 4}:{size[1] * 4}:iw*{spot[0]}:ih*{spot[1]},scale={size[0]}:{size[1]}:flags=area"
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", window, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
        return [tuple(raw[index:index + 3]) for index in range(0, len(raw), 3)]

    def is_near(self, colour, meant):
        return all(abs(one - other) <= 40 for one, other in zip(colour, meant))

    def test_a_clip_is_vertical_with_its_sound_and_cut_on_words(self):
        path, _ = self.cut("vertical")
        said = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,r_frame_rate:format=duration", "-of", "json", path],
                                         check=True, capture_output=True).stdout)
        picture, sound = said["streams"]
        self.assertEqual((picture["width"], picture["height"], picture["r_frame_rate"], sound["codec_name"]), (1080, 1920, "25/1", "aac"))
        self.assertAlmostEqual(float(said["format"]["duration"]), 10.5 - 5.9, delta=0.05)  # from the end of "here" to the start of "fix"

    def test_the_crop_changes_with_the_shot_to_the_frame(self):
        path, _ = self.cut("shots", x=[["0:06", 0.25], ["0:08.2", 0.75]])
        seen = self.pixels(path, (0.5, 0.05))
        first = [self.is_near(colour, RED) for colour in seen]
        self.assertTrue(all(self.is_near(colour, RED) or self.is_near(colour, YELLOW) for colour in seen), "a frame shows the wrong half")
        self.assertAlmostEqual(first.index(False) / 25, 8 - 5.9, delta=0.05)

    def test_a_whole_picture_stands_in_the_middle(self):
        path, _ = self.cut("whole", frame="whole", captions=False)
        self.assertTrue(self.is_near(self.pixels(path, (0.1, 0.5))[0], RED))
        self.assertTrue(self.is_near(self.pixels(path, (0.9, 0.5))[0], BLUE))
        self.assertFalse(self.is_near(self.pixels(path, (0.1, 0.05))[0], RED))  # the darker, blurred copy behind it

    def test_captions_are_burned_in_unless_the_plan_says_no(self):
        def white(path, top):
            return sum(min(colour) > 180 for colour in self.pixels(path, (0.1, top), (200, 40)))
        shown, bare = self.cut("shown", x=0.25)[0], self.cut("bare", x=0.25, captions=False)[0]
        self.assertGreater(white(shown, 0.66), 1000)
        self.assertEqual(white(bare, 0.66), 0)
        under = self.cut("under", frame="whole")[0]
        self.assertGreater(white(under, 0.68), 1000)

    def test_what_falls_short_is_told_and_not_cut(self):
        plan, folder = self.folder / "low.json", self.folder / "low"
        plan.write_text(json.dumps({"clips": [moment(title="Slow start", scores={**GOOD, "hook": 5}, start=6, end=10)]}))
        code, out, _ = said_by("cut", self.video, plan, "--transcript", self.transcript, "-o", folder)
        self.assertEqual(code, 0)
        self.assertIn("Not cut: Slow start, short of 7 on hook", out)
        self.assertEqual([path.name for path in folder.iterdir()], ["why.md"])
        said = (folder / "why.md").read_text()
        self.assertIn("nothing was cut", said)
        self.assertIn("**Slow start** (0:06.0 to 0:10.0) fell short on hook (5). A reason.", said)

    def test_a_clip_is_never_written_over_unasked(self):
        path, _ = self.cut("again")
        before = path.stat().st_mtime_ns
        code, _, err = said_by("cut", self.video, self.folder / "again.json", "--transcript", self.transcript, "-o", self.folder / "again")
        self.assertEqual((code, path.stat().st_mtime_ns), (1, before))
        self.assertIn("--overwrite", err)
        self.cut("again", "--overwrite")
        self.assertGreater(path.stat().st_mtime_ns, before)

    def test_the_page_of_an_earlier_cut_is_kept_too(self):
        path, _ = self.cut("page")
        page, before = path.with_name("why.md"), path.with_name("why.md").read_text()
        plan = self.folder / "page.json"
        plan.write_text(json.dumps({"clips": [moment(title="Another", start="0:06", end="0:10.5")]}))
        code, _, err = said_by("cut", self.video, plan, "--transcript", self.transcript, "-o", path.parent)
        self.assertEqual((code, page.read_text(), sorted(one.name for one in path.parent.iterdir())), (1, before, ["01-a-title.mp4", "why.md"]))
        self.assertRegex(err, r"why\.md is there already.*--overwrite")

    @unittest.skipIf(os.name == "nt", "Windows gives links to administrators alone")
    def test_a_link_in_the_folder_is_not_followed(self):
        folder, elsewhere = self.folder / "linked", self.folder / "elsewhere.txt"
        folder.mkdir()
        elsewhere.write_text("mine")
        for name in ("01-a-title.mp4", "why.md"):
            (folder / name).symlink_to(elsewhere)
        self.cut("linked", "--overwrite")
        self.assertEqual(elsewhere.read_text(), "mine")
        self.assertFalse((folder / "why.md").is_symlink())

    def test_a_clip_keeps_what_the_recording_says_of_itself_to_itself(self):
        # A phone writes down where it filmed, and ffmpeg copies that with the title and the chapters.
        phone, labels = self.folder / "phone.mp4", self.folder / "labels.txt"
        labels.write_text(";FFMETADATA1\ntitle=Kept to myself\nlocation=+41.0082+028.9784/\n[CHAPTER]\nTIMEBASE=1/1\nSTART=0\nEND=20\ntitle=At home\n")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", self.video, "-i", labels, "-map", "0", "-map_metadata", "1", "-map_chapters", "1", "-c", "copy", phone], check=True)
        plan, folder, said = self.folder / "phone.json", self.folder / "phone", (b"Kept to myself", b"At home", b"loci")
        plan.write_text(json.dumps({"clips": [moment(start="0:06", end="0:10.5")]}))
        self.assertEqual(said_by("cut", phone, plan, "--transcript", self.transcript, "-o", folder)[0], 0)
        self.assertEqual([one for one in said if one not in phone.read_bytes()], [])
        self.assertEqual([one for one in said if one in (folder / "01-a-title.mp4").read_bytes()], [])

    def test_a_list_of_addresses_in_a_recordings_place_opens_none(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.setblocking(False)
            address = f"http://127.0.0.1:{listener.getsockname()[1]}/a.ts"
            for name in ("list.mp4", "list.m3u8"):
                path = self.folder / name
                path.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:9\n#EXTINF:9,\n{address}\n#EXT-X-ENDLIST\n")
                self.assertEqual(said_by("look", path, "--start", 0, "--end", 5, "-o", self.folder / "list.jpg")[0], 1)
            with self.assertRaises(BlockingIOError):
                listener.accept()

    def test_look_tells_the_shots_and_draws_the_crop(self):
        sheet = self.folder / "look.jpg"
        code, out, err = said_by("look", self.video, "--start", 6, "--end", 10, "--x", 0.25, "-o", sheet)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Another shot begins at 0:08.000", out)
        self.assertEqual(len(re.search(r"frames at (.*), left", out)[1].split(", ")), 6)
        self.assertGreater(sheet.stat().st_size, 1000)

    @unittest.skipIf(os.name == "nt", "Windows gives links to administrators alone")
    def test_look_follows_no_link(self):
        mine, sheet = self.folder / "mine.jpg", self.folder / "linked.jpg"
        mine.write_text("mine")
        sheet.symlink_to(mine)
        self.assertEqual(said_by("look", self.video, "--start", 6, "--end", 10, "-o", sheet)[0], 0)
        self.assertEqual(mine.read_text(), "mine")
        self.assertGreater(sheet.stat().st_size, 1000)

    def test_a_transcript_of_something_else_is_refused(self):
        other = self.folder / "other.json"
        other.write_text(json.dumps({"words": [{"word": "far", "start": 500, "end": 501}]}))
        plan = self.folder / "other-plan.json"
        plan.write_text(json.dumps({"clips": [moment(start=500, end=501)]}))
        code, _, err = said_by("cut", self.video, plan, "--transcript", other, "-o", self.folder / "other")
        self.assertEqual(code, 1)
        self.assertIn("one is not of the other", err)
        self.assertFalse((self.folder / "other").exists())


class Soundbites(unittest.TestCase):
    """The same plan as podcast:soundbite tags: podcastindex.org/namespace/1.0#soundbite"""

    def tags(self, clips, *arguments):
        """`(the tags, read as a feed reader reads them, what it complained of)`"""
        with tempfile.TemporaryDirectory() as folder:
            plan, transcript = Path(folder) / "plan.json", Path(folder) / "talk.json"
            plan.write_text(json.dumps({"clips": clips}), encoding="utf-8")
            said = words(" ".join("word" for _ in range(400)))  # one every half second, for 200 seconds
            transcript.write_text(json.dumps({"words": [{"word": word.text, "start": word.start, "end": word.end} for word in said]}))
            code, out, err = said_by("soundbites", plan, "--transcript", transcript, *arguments)
        self.assertEqual(code, 0)
        item = ElementTree.fromstring(f'<item xmlns:podcast="https://podcastindex.org/namespace/1.0">{out}</item>')
        self.assertEqual({tag.tag for tag in item} | {"{https://podcastindex.org/namespace/1.0}soundbite"}, {"{https://podcastindex.org/namespace/1.0}soundbite"})
        self.assertEqual(len(out.splitlines()), len(item))
        return [(tag.text, tag.attrib) for tag in item], err

    def test_the_tags_follow_the_episode_and_open_between_words(self):
        strong = moment(title="Later and stronger", start=100, end=130, scores={**GOOD, "hook": 10})
        found, err = self.tags([strong, moment(title="First", start=10, end=40)])
        self.assertEqual(found, [("First", {"startTime": "9.90", "duration": "30.10"}),
                                 ("Later and stronger", {"startTime": "99.90", "duration": "30.10"})])
        self.assertEqual(err, "")

    def test_a_title_is_safe_in_a_feed_and_no_longer_than_apps_show(self):
        found, _ = self.tags([moment(title="Q&A: <why> \"now\"?", start=10, end=40), moment(title="very " * 40 + "long", start=60, end=90)])
        self.assertEqual(found[0][0], "Q&A: <why> \"now\"?")
        self.assertLessEqual(len(found[1][0]), 128)
        self.assertTrue(found[1][0].endswith("very\u2026"))

    def test_what_falls_short_gets_no_tag_unless_asked_for(self):
        low = moment(title="Slow start", start=10, end=40, scores={**GOOD, "hook": 5})
        found, err = self.tags([low])
        self.assertEqual(found, [])
        self.assertIn("No moment reached 7", err)
        self.assertEqual([title for title, _ in self.tags([low], "--below-bar")[0]], ["Slow start"])

    def test_a_length_apps_do_not_expect_is_said(self):
        found, err = self.tags([moment(title="Blink", start=10, end=14), moment(title="Fine", start=20, end=50)])
        self.assertEqual(len(found), 2)
        self.assertIn("Blink", err)
        self.assertIn("15 to 120 seconds", err)
        self.assertNotIn("Fine", err)


if __name__ == "__main__":
    unittest.main()
