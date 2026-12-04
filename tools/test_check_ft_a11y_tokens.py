"""Tests for check-ft-a11y-tokens.py.

    python3 -m unittest discover -s tools -v

Copied from fael-tech-design-system/tools/test_check_ft_a11y_tokens.py; only
this usage line changed.
"""
import importlib.util
import pathlib
import unittest

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("check_ft_a11y_tokens", HERE / "check-ft-a11y-tokens.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

# Smallest tokens file with the real layers and pairs
BASE = """:root {
  /* ═══ 1. Primitives ═══ */
  --ft-ink: #111827;
  --ft-paper: #F7F8F5;
  --ft-white: #FFFFFF;
  --ft-stone-100: #EEF2ED;
  --ft-stone-500: #818B7F;
  --ft-gray-500: #636A76;
  --ft-teal-700: #0F766E;
  --ft-teal-300: #2DD4BF;
  --ft-night-950: #0A0F10;
  --ft-night-900: #121A1B;
  --ft-night-800: #1A2426;
  --ft-night-500: #657375;
  --ft-mist-400: #9AA3A0;
  --ft-mist-200: #E6EBE8;

  /* ═══ 2. Semantics ═══ */
  --ft-bg: light-dark(var(--ft-paper), var(--ft-night-950));
  --ft-bg-raised: light-dark(var(--ft-white), var(--ft-night-900));
  --ft-bg-sunken: light-dark(var(--ft-stone-100), var(--ft-night-800));
  --ft-fg: light-dark(var(--ft-ink), var(--ft-mist-200));
  --ft-fg-muted: light-dark(var(--ft-gray-500), var(--ft-mist-400));
  --ft-line: light-dark(var(--ft-stone-100), var(--ft-night-900));
  --ft-line-strong: light-dark(var(--ft-stone-100), var(--ft-night-900));
  --ft-line-control: light-dark(var(--ft-stone-500), var(--ft-night-500));
  --ft-accent: light-dark(var(--ft-teal-700), var(--ft-teal-300));
  --ft-on-accent: light-dark(var(--ft-white), var(--ft-ink));
}
"""


def failures(css):
    return check.check(css)[1]


class RatioTest(unittest.TestCase):
    def test_black_on_white_is_21(self):
        self.assertAlmostEqual(check.ratio("#000000", "#FFFFFF"), 21.0, places=2)

    def test_order_does_not_matter(self):
        self.assertEqual(check.ratio("#0F766E", "#F7F8F5"), check.ratio("#F7F8F5", "#0F766E"))


class CheckTest(unittest.TestCase):
    def test_base_passes(self):
        self.assertEqual(failures(BASE), 0)

    def test_real_tokens_pass(self):
        self.assertEqual(failures(check.TOKENS.read_text()), 0)

    def test_missing_line_control_fails_every_pair(self):
        css = BASE.replace("  --ft-line-control: light-dark(var(--ft-stone-500), var(--ft-night-500));\n", "")
        lines, count = check.check(css)
        # one structure failure plus the six pairs, never SKIP
        self.assertEqual(count, 7)
        self.assertFalse(any("SKIP" in line for line in lines))

    def test_line_control_below_3_on_sunken_fails(self):
        # 3.07:1 on paper but 2.89:1 on stone-100: only bg-sunken catches it
        css = BASE.replace("--ft-stone-500: #818B7F", "--ft-stone-500: #879185")
        lines, count = check.check(css)
        self.assertEqual(count, 1)
        self.assertTrue(any(line.startswith("  FAIL line-control #879185 on bg-sunken") for line in lines))

    def test_line_control_dark_below_3_fails(self):
        self.assertGreater(failures(BASE.replace("--ft-night-500: #657375", "--ft-night-500: #5F6D6F")), 0)

    def test_line_control_with_raw_hex_fails(self):
        css = BASE.replace("light-dark(var(--ft-stone-500), var(--ft-night-500))", "light-dark(#818B7F, #657375)")
        self.assertEqual(failures(css), 1)

    def test_line_control_in_primitives_fails(self):
        css = BASE.replace("  --ft-gray-500: #636A76;\n", "  --ft-gray-500: #636A76;\n  --ft-line-control: #818B7F;\n")
        self.assertGreater(failures(css), 0)

    def test_text_pair_below_4_5_fails(self):
        self.assertEqual(failures(BASE.replace("--ft-gray-500: #636A76", "--ft-gray-500: #8A9488")), 3)

    def test_decorative_lines_do_not_fail(self):
        lines, count = check.check(BASE)
        self.assertEqual(count, 0)
        self.assertTrue(any(line.startswith("  INFO line ") for line in lines))

    def test_light_dark_with_nested_commas(self):
        tokens = {"ft-x": "light-dark(rgba(0, 0, 0, 0.5), #FFFFFF)"}
        self.assertIsNone(check.resolve(tokens, "ft-x", "light"))
        self.assertEqual(check.resolve(tokens, "ft-x", "dark"), "#FFFFFF")


if __name__ == "__main__":
    unittest.main()
