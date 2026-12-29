# Video clipper: a clipping skill for Claude Code, Codex and other agents

A free, open source skill for Claude Code, Codex, GitHub Copilot CLI, Antigravity, Gemini CLI and other agents. It turns a long video (a podcast, interview, webinar or talk) into captioned vertical clips for Shorts, Reels and TikTok, and says why each one deserves to be a clip.

![A film scene playing, a yellow box on whoever is speaking, and beside it the vertical clip cut from it, its captions lighting up word by word](.github/example.webp)

One scene of three shots, cut with this skill. The yellow box is what the crop keeps. Footage from [Meridian](https://opencontent.netflix.com/) by Netflix, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

Ask for clips and your agent reads the whole transcript, gives every candidate moment five scores, and shows you a short list with a reason for each. What fell short is listed too, with the score that kept it out. Then it cuts the ones you pick to 1080x1920 with the captions burned in. All of it runs on your own computer, with no account and no API key.

## Install

For any agent that reads skills:

```bash
npx skills add snipri/video-clipper
```

As a plugin, in Claude Code:

```
/plugin marketplace add snipri/video-clipper
/plugin install snipri-video-clipper@snipri
```

In Codex:

```bash
codex plugin marketplace add snipri/video-clipper
codex plugin add snipri-video-clipper@snipri
```

In GitHub Copilot CLI:

```bash
copilot plugin marketplace add snipri/video-clipper
copilot plugin install snipri-video-clipper@snipri
```

In Antigravity:

```bash
agy plugin install https://github.com/snipri/video-clipper
```

In Gemini CLI:

```bash
gemini extensions install https://github.com/snipri/video-clipper
```

By hand: copy `skills/video-clipper` into `~/.claude/skills/`, or into your agent's own skills folder.

## What you need

- Python 3.9 or newer. The script uses its standard library and nothing else.
- An [ffmpeg](https://ffmpeg.org/download.html) that can draw captions, which means one built with libass. On a Mac that is `brew install ffmpeg-full`, because Homebrew's plain `ffmpeg` leaves libass out. On Ubuntu and Debian `sudo apt install ffmpeg` has it. The skill tells you when yours cannot.
- A transcript with times: an `.srt`, a `.vtt`, or Whisper's JSON, which is the best of them. If you have none, [Whisper](https://github.com/openai/whisper) makes one on your computer: `pip install -U openai-whisper`.

## Use it

> Find the best clips in ~/podcast/episode-42.mp4

> Which parts of this webinar are worth posting, and why?

> Cut 12:03 to 12:48 of talk.mp4 into a Short with captions

> Pick the soundbites of episode-42.mp3 for my podcast's feed

It works from the transcript you have. If there is none and Whisper is installed, it makes one first.

## What it hands you

The clips, and a page that says why each one is there. This one is from a made-up webinar about email fraud:

| Clip | From | Seconds | Hook | Payoff | Standalone | Arc | Quotability |
| --- | --- | --- | --- | --- | --- | --- | --- |
| The one who clicks and stays quiet | 8:11.6 | 48 | 9 | 8 | 8 | 8 | 8 |
| The invoice that nearly cost $18,000 | 4:15.7 | 50 | 9 | 8 | 8 | 8 | 7 |

- **The one who clicks and stays quiet**: Turns the usual blame around, then proves it: thanking people took reports from two a month to about thirty before a real attack came.
- **The invoice that nearly cost $18,000**: Takes one fake email apart in three tells and ends on the two-minute phone call that kept the money where it was.

Came close:

- **What your spam filter cannot know** (3:13.7 to 4:02.5) fell short on payoff (3), standalone (6). The first two sentences promise a secret about spam filters, and the rest is a family dinner that never comes back to it.

When nothing in a recording is good enough, it says so and cuts nothing.

### Soundbites for a podcast's feed

A podcast's feed can point to an episode's best moments with the [`podcast:soundbite`](https://podcasting2.org/docs/podcast-namespace/tags/soundbite) tag, and some podcast apps and hosts show them. The skill writes the tags from the same scores, and an episode with no picture will do:

```xml
<podcast:soundbite startTime="255.55" duration="50.17">The invoice that nearly cost $18,000</podcast:soundbite>
<podcast:soundbite startTime="491.45" duration="47.82">The one who clicks and stays quiet</podcast:soundbite>
```

Work from the episode as it was published, because the times are the times of that file.

## How it judges a moment

| Score | The question | Must reach 7 |
| --- | --- | --- |
| Hook | Do the opening seconds make a stranger stay? | Yes |
| Payoff | Does it arrive somewhere by its end? | Yes |
| Standalone | Does it make sense with nothing before it? | Yes |
| Arc | Does it have a shape of its own? | No |
| Quotability | Is there a line in it someone would repeat? | No |

The scores are never added up, because a total lets a strong ending pay for an opening nobody sits through. In five public talks that Snipri scored, 16 of the 20 moments that just missed the bar added up to at least as much as the weakest clip that passed it. [Three gates decide a clip, not a total score](https://www.snipri.com/blog/how-snipri-scores-a-moment) has the count.

The whole guide the agent scores by is [references/scoring.md](skills/video-clipper/references/scoring.md). Change it to suit your show.

## What stays with you

`clip.py` runs `ffmpeg` and `ffprobe` from your own computer and nothing else. It installs nothing, opens no connection and never changes your recording. A clip carries none of what the recording's file says of itself: not its title, not its chapters and not the place where a phone filmed it. Whisper, if you use it, works on your computer too, and downloads its model the first time. Snipri gets nothing from any of it.

Your agent reads the transcript, and the few frames it looks at to place the crop, the way it reads any file you give it, so those go to whichever model you run it with.

## What it does not do

- It does not download videos. Bring the file.
- The crop changes with each shot and stands still within one, so it does not follow somebody who walks about.
- Two people in one shot get the whole picture, not half a screen each.
- There is one caption style, for languages that put a space between words.
- It has no editor and posts nothing for you. A hosted tool such as Opus Clip does both; this one gives you the files, and the reasons.
- It does not predict views, and nothing here should be read as if it did.

[Snipri](https://www.snipri.com) makes this skill and also runs a hosted clipper, with a free allowance and paid plans. That one keeps the crop on a person who moves, gives two people half a screen each and animates the captions in 26 languages. Nothing in this skill needs it.

## Tests

```bash
python3 -m unittest discover -s tests
```

They make their own test video with ffmpeg and need nothing else.

## Licence

[MIT](LICENSE), but for the film's footage in the picture, which keeps the licence named under it. Use it, change it, put it in your own work. No link back is asked for. It is written with an AI assistant and looked after by Snipri: hello@snipri.com.
