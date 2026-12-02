import unittest

from scripts.processing.clean_guardian_html import clean_guardian_html


class CleanGuardianHTMLTests(unittest.TestCase):
    def test_decodes_entities_and_preserves_paragraphs_and_line_breaks(self) -> None:
        result = clean_guardian_html(
            "<p>First&nbsp;paragraph &amp; text<br>second line</p>"
            "<p>Second paragraph &#39;quoted&#39; text.</p>"
        )

        self.assertEqual(
            result,
            "First paragraph & text\nsecond line\n\nSecond paragraph 'quoted' text.",
        )

    def test_removes_markup_but_keeps_inline_text(self) -> None:
        result = clean_guardian_html(
            '<p>Read <a href="https://example.test">the report</a> by '
            "<strong>the committee</strong>.</p>"
        )

        self.assertEqual(result, "Read the report by the committee.")

    def test_discards_script_and_style_contents(self) -> None:
        result = clean_guardian_html(
            "<p>Visible text</p><script>hidden_script()</script>"
            "<style>.hidden { display: none; }</style><p>More text</p>"
        )

        self.assertEqual(result, "Visible text\n\nMore text")

    def test_collapses_excess_whitespace_and_removes_soft_hyphen(self) -> None:
        result = clean_guardian_html("<p>  Several \n words&nbsp;here\u00ad. </p>")

        self.assertEqual(result, "Several words here.")

    def test_accepts_plain_text(self) -> None:
        self.assertEqual(clean_guardian_html("Plain article text."), "Plain article text.")

    def test_rejects_non_string_and_empty_readable_content(self) -> None:
        with self.assertRaises(TypeError):
            clean_guardian_html(None)
        with self.assertRaises(ValueError):
            clean_guardian_html("<script>not article text</script>")


if __name__ == "__main__":
    unittest.main()
