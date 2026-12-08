"""The texts a reader follows: the rules block for agents and references to README sections."""

import re
import unittest
from pathlib import Path

import tests.helpers  # noqa: F401  (puts src on the path)

from planmap import __version__, connect

ROOT = Path(__file__).resolve().parent.parent
BLOCK = re.compile(r"```markdown\n(<!-- planmap:rules start -->\n.*?)```", re.S)


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def headings(text: str) -> set[str]:
    inside = False
    found = set()
    for line in text.splitlines():
        if line.startswith("```"):
            inside = not inside
        elif not inside and re.match(r"#{1,6} ", line):
            found.add(line.lstrip("#").strip())
    return found


class AgentBlockTest(unittest.TestCase):
    def test_both_blocks_are_the_same_in_readme_and_install(self):
        readme, install = BLOCK.findall(read("README.md")), BLOCK.findall(read("INSTALL.md"))
        self.assertEqual(len(readme), 2)
        self.assertEqual(readme, install)
        self.assertNotEqual(readme[0], readme[1])

    def test_the_blocks_are_what_setup_writes(self):
        written = [f"{connect.START}\n{rules}{connect.END}\n" for rules in (connect.MCP_RULES, connect.CLI_RULES)]
        for name in ("README.md", "INSTALL.md"):
            self.assertEqual(BLOCK.findall(read(name)), written, name)
            self.assertIn(f"```markdown\n{connect.BOTH_LINE}```\n", read(name), name)


class SectionLinkTest(unittest.TestCase):
    def test_referenced_sections_exist_in_readme(self):
        known = headings(read("README.md"))
        checked = 0
        for name in ("INSTALL.md", "prompts/new-project.md", "prompts/transfer.md", "prompts/architect.md",
                     "prompts/task-template.md"):
            text = " ".join(read(name).split())
            for title in re.findall(r'README[^"]{0,80}?section "([^"]+)"', text):
                self.assertIn(title, known, f"{name}: no README heading {title!r}")
                checked += 1
        self.assertGreaterEqual(checked, 2)

    def test_links_to_readme_anchors(self):
        known = {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in headings(read("README.md"))}
        for name in ("INSTALL.md", "prompts/new-project.md", "prompts/transfer.md", "prompts/architect.md"):
            for anchor in re.findall(r"README\.md#([\w-]+)", read(name)):
                self.assertIn(anchor, known, f"{name}: no README anchor {anchor!r}")


class ReadmeLanguageTest(unittest.TestCase):
    def test_cyrillic_only_in_the_column_names_line(self):
        lines = [n for n, line in enumerate(read("README.md").splitlines(), 1) if re.search("[а-яА-Я]", line)]
        self.assertEqual(len(lines), 1)


class PlaceholderTest(unittest.TestCase):
    def test_no_placeholders_in_install_and_readme_installation(self):
        readme = read("README.md")
        start = readme.index("\n## Installation\n")
        section = readme[start:readme.index("\n## ", start + 1)]
        for name, text in (("INSTALL.md", read("INSTALL.md")), ("README.md Installation", section)):
            for placeholder in ("<repository-url>", "<tag>"):
                self.assertNotIn(placeholder, text, f"{name}: {placeholder}")


class VersionTest(unittest.TestCase):
    def test_package_and_install_instructions_name_the_same_version(self):
        self.assertIn(f'\nversion = "{__version__}"\n', read("pyproject.toml"))
        for name in ("INSTALL.md", "README.md"):
            self.assertEqual(re.findall(r"checkout (v[\d.]+)", read(name)), [f"v{__version__}"], name)


class DocsLanguageTest(unittest.TestCase):
    def test_no_cyrillic_in_docs_outside_code(self):
        for path in sorted((ROOT / "docs").glob("*.md")):
            inside = False
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if line.startswith("```"):
                    inside = not inside
                elif not inside:
                    prose = re.sub(r"`[^`]*`", "", line)
                    self.assertIsNone(re.search("[а-яА-ЯёЁ]", prose), f"{path.name}:{number}: Cyrillic outside code")


if __name__ == "__main__":
    unittest.main()
