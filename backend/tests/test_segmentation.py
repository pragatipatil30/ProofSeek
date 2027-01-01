import unittest

from app.segmentation import segment_markdown


class MarkdownSegmentationTests(unittest.TestCase):
    def test_heading_and_parent_heading_context_are_preserved_as_locators(self):
        segments = segment_markdown("""# OWASP LLM Top 10

Introductory content.

## LLM01: Prompt Injection

Risk detail.

### Mitigations

Mitigation detail.
""")
        self.assertEqual([segment.locator for segment in segments], [
            "OWASP LLM Top 10",
            "OWASP LLM Top 10 > LLM01: Prompt Injection",
            "OWASP LLM Top 10 > LLM01: Prompt Injection > Mitigations",
        ])
        self.assertEqual([segment.text for segment in segments], [
            "Introductory content.", "Risk detail.", "Mitigation detail.",
        ])

    def test_setext_markdown_heading_text_is_preserved(self):
        segments = segment_markdown("Prompt Injection\n================\n\nThe section content.")
        self.assertEqual(segments[0].locator, "Prompt Injection")
        self.assertEqual(segments[0].text, "The section content.")

    def test_groups_paragraphs_and_splits_long_content_at_readable_boundaries(self):
        grouped = segment_markdown("First paragraph.\n\nSecond paragraph.", max_chars=40)
        self.assertEqual(len(grouped), 1)
        self.assertIn("First paragraph.", grouped[0].text)
        self.assertIn("Second paragraph.", grouped[0].text)

        long_text = " ".join(f"Sentence {index} has a complete point." for index in range(20))
        segments = segment_markdown(long_text, max_chars=90)
        self.assertGreater(len(segments), 1)
        self.assertTrue(all(len(segment.text) <= 90 for segment in segments))
        self.assertTrue(all(segment.text.endswith(".") for segment in segments[:-1]))

    def test_complete_body_text_is_covered_without_truncation(self):
        body = " ".join(f"Unique sentence number {index} preserves all its words." for index in range(150))
        segments = segment_markdown(body, max_chars=120)
        self.assertEqual("".join("".join(segment.text.split()) for segment in segments), "".join(body.split()))
        self.assertEqual([segment.index for segment in segments], list(range(1, len(segments) + 1)))

    def test_empty_blocks_and_edge_navigation_are_removed_and_exact_duplicates_collapsed(self):
        segments = segment_markdown("""[Home](https://example.org/)\n[Menu](https://example.org/menu)

# Actual section

The evidence paragraph.


The evidence paragraph.

[Footer](https://example.org/footer)\n[Contact](https://example.org/contact)
""")
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0].locator, "Actual section")
        self.assertEqual(segments[0].text, "The evidence paragraph.")


if __name__ == "__main__":
    unittest.main()
