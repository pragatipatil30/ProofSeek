import json
import unittest

from app.importer import normalize_search_json
from app.passage_filter import segment_relevant_markdown


class PassageFilteringTests(unittest.TestCase):
    def test_standalone_navigation_signin_and_social_actions_are_removed(self):
        raw_content = """# Page

The actual article passage is useful.

[Home](https://example.org/)
[Profile](https://example.org/profile)

Sign in to continue

Like

Comment

Share
"""
        emitted = segment_relevant_markdown(raw_content)
        self.assertEqual([segment.text for segment in emitted], ["The actual article passage is useful."])

    def test_filters_linkedin_recommendations_and_standalone_ui_but_keeps_mend_owasp_content(self):
        raw_content = """# OWASP LLM01:2025

Mend.io explains that prompt injection occurs when untrusted input changes model behavior.

## Recommended for you · LinkedIn

An unrelated post about weekend travel and a restaurant opening.

Like
Comment
Share

Sign in to continue

## Mitigations

Mend.io recommends validating input and constraining model actions.
"""
        emitted = segment_relevant_markdown(raw_content)
        text = "\n".join(segment.text for segment in emitted)

        self.assertIn("Mend.io explains that prompt injection occurs", text)
        self.assertIn("Mend.io recommends validating input", text)
        self.assertNotIn("weekend travel", text)
        self.assertNotIn("Like\nComment\nShare", text)
        self.assertNotIn("Sign in to continue", text)
        self.assertTrue(all("Recommended for you" not in (segment.locator or "") for segment in emitted))

    def test_import_keeps_original_content_while_filtering_derived_passages(self):
        raw_content = """# Article

The useful OWASP passage remains available.

## Related posts

An unrelated embedded social post.
"""
        payload = normalize_search_json(json.dumps([{
            "url": "https://example.org/article",
            "raw_content": raw_content,
            "extraction_status": "success",
        }]))
        self.assertEqual(payload["documents"][0]["raw_content"], raw_content)
        self.assertEqual([passage["text"] for passage in payload["passages"]], [
            "The useful OWASP passage remains available.",
        ])


if __name__ == "__main__":
    unittest.main()
