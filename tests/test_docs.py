import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"


class Docs(unittest.TestCase):
    def test_both_skills_have_the_same_tracking_schema(self):
        # Each skill works on its own, so each has a copy. They must not drift apart.
        ga4 = (SKILLS / "ga4-setup" / "references" / "tracking-schema.md").read_text()
        gtm = (SKILLS / "gtm-setup" / "references" / "tracking-schema.md").read_text()
        self.assertEqual(ga4, gtm, "copy skills/ga4-setup/references/tracking-schema.md to gtm-setup")

    def test_skill_frontmatter(self):
        for skill in SKILLS.iterdir():
            text = (skill / "SKILL.md").read_text()
            match = re.match(r"^---\nname: (.+)\ndescription: (.+)\n---\n", text)
            self.assertIsNotNone(match, skill.name)
            name, description = match.groups()
            self.assertEqual(name, skill.name)
            self.assertLessEqual(len(description), 1024, skill.name)
            self.assertNotRegex(description, "[<>]", skill.name)
            self.assertLess(len(text.splitlines()), 500, skill.name)

    def test_referenced_files_exist(self):
        for skill in SKILLS.iterdir():
            text = (skill / "SKILL.md").read_text()
            for path in re.findall(r"`((?:references|scripts)/[\w./-]+)`", text):
                self.assertTrue((skill / path).exists(), f"{skill.name}: {path}")


if __name__ == "__main__":
    unittest.main()
