"""The words on the page: complete in both languages, used, and the same in the help."""

import ast
import re
import unittest

from context import ROOT
import build
import importlib.util
import os

LETTERS = re.compile(r'^    (\w+): "((?:[^"\\]|\\.)*)",?$', re.M)


def load(name):
    spec = importlib.util.spec_from_file_location("site_pages", os.path.join(ROOT, "tools", name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def constants(node):
    """The words a value can have: "a", or "a" if ... else "b"."""
    if isinstance(node, ast.IfExp):
        return constants(node.body) | constants(node.orelse)
    return {node.value} if isinstance(node, ast.Constant) and node.value else set()


class Words(unittest.TestCase):
    def setUp(self):
        text = build.read("webui", "strings.js").decode("utf-8")
        english, chinese = re.split(r"^  (?:\"zh\"|zh): \{$", text, flags=re.M)
        self.en, self.zh = dict(LETTERS.findall(english)), dict(LETTERS.findall(chinese))
        self.script = build.read("webui", "app.js").decode("utf-8")

    def test_both_languages_have_the_same_words_and_places(self):
        self.assertGreater(len(self.en), 200)
        self.assertEqual(set(self.en), set(self.zh))
        for key in self.en:
            places = [sorted(set(re.findall(r"\{(\w+)\}", words[key]))) for words in (self.en, self.zh)]
            self.assertEqual(places[0], places[1], key)

    def test_every_word_the_script_names_exists(self):
        for key in re.findall(r'\bt\("(\w+)"[,)]', self.script) + re.findall(r'\b(?:button|link)\("(\w+)"', self.script):
            self.assertIn(key, self.en)

    def test_every_result_has_its_words(self):
        kinds = {(call.args[0].value, kind) for call in self.calls() for kind in constants(call.args[2])}
        kinds |= {("sharing", "off"), ("sharing", "stopped")}       # made in a variable
        self.assertGreater(len(kinds), 35)
        for area, kind in kinds:
            key = "c_%s_%s" % (area, kind)
            self.assertTrue(key in self.en or key + "_n" in self.en, key)

    def test_every_hint_has_its_words(self):
        hints = {hint for call in self.calls() if len(call.args) > 4 for hint in constants(call.args[4])}
        hints |= {"docker_stopped", "php_stopped", "app_stopped", "service_stopped"}
        self.assertGreater(len(hints), 30)
        for hint in hints:
            self.assertIn("h_" + hint, self.en)
        unused = {key[2:] for key in self.en if key.startswith("h_")} - hints
        self.assertEqual(unused, {"port_taken_tos"}, "chosen on the page")

    @staticmethod
    def calls():
        tree = ast.parse(build.read("app", "rollcall", "compare.py"))
        return [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute) and node.func.attr == "add"
                and node.args and isinstance(node.args[0], ast.Constant)]

    def test_help_uses_the_words_of_the_page(self):
        text = build.read("site", "help.html").decode("utf-8")
        english, chinese = text.split('<section id="zh"')
        for part, words in ((english, self.en), (chinese, self.zh)):
            known = set(words.values()) | {"NAS Roll Call", "NAS 点名", "Enable", "Disable", "启用", "停用"}
            for bold in re.findall(r"<b>([^<]+)</b>", part):
                if not re.search(r"[?？.]$", bold):
                    self.assertIn(bold.split(" › ")[-1], known)
            for row in re.findall(r"<tr><td>([^<]+)</td>", part):
                self.assertTrue(row in known or any(
                    re.fullmatch(re.sub(r"\\\{\w+\\\}", r"\\d+", re.escape(w)), row) for w in known), row)


class Script(unittest.TestCase):
    """Rules that are easy to break when the page is changed."""

    def setUp(self):
        self.script = build.read("webui", "app.js").decode("utf-8")

    def body(self, name):
        return re.search(r"function %s\(.*?^}$" % name, self.script, re.S | re.M).group(0)

    def test_the_report_names_what_was_set_aside(self):
        self.assertIn("sorted.aside", self.body("reportText"))

    def test_a_look_at_the_past_gives_no_orders(self):
        self.assertIn("!what.now", self.body("comparison"))
        self.assertIn("!past && advice(change)", self.body("entry"))
        self.assertIn("!past && advice(note)", self.body("notesBlock"))
        self.assertIn("notesBlock(sorted, !what.now)", self.body("comparison"))

    def test_a_closed_volume_is_named_in_the_settings(self):
        self.assertIn("one.closed", self.body("areaTable"))


class Pages(unittest.TestCase):
    def test_docs_are_up_to_date(self):
        for name, text in load("site.py").pages().items():
            with open(os.path.join(ROOT, "docs", name), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), text, name)

    def test_privacy_page_has_all_tables_and_both_languages(self):
        text = load("site.py").pages()["privacy.html"]
        self.assertEqual((text.count("<table>"), text.count("<h1 ")), (2, 2))
        self.assertNotRegex(text, r"\*\*|\| ")

    def test_versions_are_the_same_everywhere(self):
        number = build.version()
        policy = build.read("PRIVACY.md").decode("utf-8")
        self.assertIn("NAS Roll Call version %s " % number, policy)
        self.assertIn("NAS 点名 %s 版" % number, policy)
        self.assertRegex(build.read("CHANGELOG.md").decode(), r"(?m)^## %s \(" % re.escape(number))


if __name__ == "__main__":
    unittest.main()
