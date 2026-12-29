"""Every agent that installs the skill reads a file of its own. They have to say the same."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class Manifests(unittest.TestCase):
    def setUp(self):
        self.shared = read("plugin.json")

    def test_the_shared_manifest_keeps_to_the_standard(self):
        # agent-plugins.org, version 1.0.0: what Copilot and Codex read.
        self.assertEqual(self.shared["$schema"], "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json")
        self.assertLessEqual(set(self.shared), {
            "$schema", "name", "version", "description", "author", "homepage",
            "repository", "license", "keywords", "extensions",
        })
        self.assertRegex(self.shared["name"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertRegex(self.shared["version"], r"^\d+\.\d+\.\d+$")
        for keyword in self.shared["keywords"]:
            self.assertRegex(keyword, r"^[a-z0-9]+(-[a-z0-9]+)*$")

    def test_claude_is_told_the_same(self):
        # code.claude.com/docs/en/plugins/manifest-reference: what its directory prints beside a plugin.
        # It calls the homepage "Developer website", so that one is the maker's own.
        own = read(".claude-plugin/plugin.json")
        listing = {"displayName", "homepage", "icon", "documentationUrl", "supportUrl", "privacyPolicyUrl", "termsOfServiceUrl"}
        self.assertEqual({key: value for key, value in own.items() if key not in listing},
                         {key: value for key, value in self.shared.items() if key not in {"$schema", "homepage"}})
        self.assertLessEqual(listing, set(own))
        for key in listing - {"displayName", "icon"}:
            self.assertRegex(own[key], r"^https://(www\.snipri\.com|github\.com/snipri/video-clipper)(/|#|$)")
        picture = (ROOT / own["icon"]).read_bytes()
        self.assertEqual(picture[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(picture[16:20], picture[20:24], "the icon is square")
        self.assertEqual(own["displayName"], read(".antigravity-plugin/plugin.json")["displayName"])
        listed = read(".claude-plugin/marketplace.json")["plugins"]
        self.assertEqual([plugin["name"] for plugin in listed], [self.shared["name"]])
        self.assertTrue(self.shared["description"].startswith(listed[0]["description"]))

    def test_gemini_cli_is_told_the_same(self):
        same = {key: self.shared[key] for key in ("name", "version", "description")}
        self.assertEqual(read("gemini-extension.json"), same)

    def test_antigravity_is_told_the_same(self):
        # antigravity.google/docs/build-plugins: the fields its marketplace asks for.
        own = read(".antigravity-plugin/plugin.json")
        extra = {"$schema", "displayName", "logo", "suggestedPrompts"}
        self.assertEqual({key: value for key, value in own.items() if key not in extra},
                         {key: value for key, value in self.shared.items() if key != "$schema"})
        self.assertEqual(own["$schema"], "https://antigravity.google/schemas/v1/plugin.json")
        self.assertNotRegex(own["displayName"], r"^(Antigravity|Gemini|Claude|Cursor)\b")
        self.assertLessEqual(len(own["suggestedPrompts"]), 3)
        self.assertTrue(all(prompt.strip() for prompt in own["suggestedPrompts"]))
        logo = (ROOT / own["logo"]).read_text(encoding="utf-8")
        _, _, width, height = re.search(r'viewBox="([^"]+)"', logo).group(1).split()
        self.assertEqual(width, height)

    def test_the_skill_carries_the_same_name_and_version(self):
        maker, name = self.shared["name"].split("-", 1)
        self.assertEqual(maker, "snipri")
        head = self.skill(name).split("---", 2)[1]
        self.assertEqual(re.search(r"^name: (.+)$", head, re.M).group(1), name)
        self.assertEqual(re.search(r'^  version: "(.+)"$', head, re.M).group(1), self.shared["version"])
        self.assertEqual(re.search(r"^license: (.+)$", head, re.M).group(1), self.shared["license"])

    def skill(self, name="video-clipper"):
        return (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")

    def test_the_skill_installs_nothing(self):
        # A person installs what it needs, from the README. Claude's directory refuses a skill that does it.
        script = (ROOT / "skills/video-clipper/scripts/clip.py").read_text(encoding="utf-8")
        for text in (self.skill(), script):
            self.assertNotRegex(text, r"\b(pip3?|brew|apt|apt-get|choco|winget|npm|conda) install\b|\b(npx|uvx|pipx|curl|wget) |git clone")
        self.assertIn("video-clipper#what-you-need", self.skill())
        self.assertIn("\n## What you need\n", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_the_readme_says_what_stays_with_you(self):
        # The listing's privacy link opens on this heading.
        self.assertTrue(read(".claude-plugin/plugin.json")["privacyPolicyUrl"].endswith("#what-stays-with-you"))
        self.assertIn("\n## What stays with you\n", (ROOT / "README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
