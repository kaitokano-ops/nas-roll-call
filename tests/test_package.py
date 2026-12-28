"""The finished packages: right by the published rules, and the same at every build."""

import unittest

import context  # noqa: F401
from build import MACHINES, build
from check_package import look


class Package(unittest.TestCase):
    def test_both_pass_every_check(self):
        for platform in MACHINES:
            report = look(build(platform), "nas-roll-call_%s.deb" % platform)
            self.assertEqual(report.problems, [])
            self.assertGreater(report.count, 300)

    def test_the_checks_do_find_mistakes(self):
        report = look(build("x86_64"), "nas-roll-call_aarch64.deb")
        self.assertEqual(report.problems, ["name of the file"])

    def test_two_builds_are_the_same(self):
        self.assertEqual(build("aarch64"), build("aarch64"))


if __name__ == "__main__":
    unittest.main()
