"""Template structure of the guess series numbers admin page.

The page follows the established mass_assign_series conventions: a
combinable GET search without results until a filter is enabled, an
explicit book selection, and a preview over exactly that selection.

What: Checks that the guess template keeps its structure: search form,
      results with selection, preview, warnings and history with the
      delete dialog.
When: Runs with the local regression suite, after every change to the
      guess template or to this suite.
How:  Each test reads the template file as text and asserts on the
      exact form elements, endpoints and labels.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a live Calibre installation.
"""
from pathlib import Path
import unittest


def template():
    # What: Read the guess template file as plain text for the checks.
    return (Path(__file__).resolve().parents[1] /
            "metadata_tools/guess_series_numbers/templates/guess_series_numbers.html").read_text()


class GuessSearchFormTest(unittest.TestCase):
    # What: Suite for the search form at the top of the page.

    def test_search_form_is_get_with_rule_and_filters(self):
        # What: The search form uses GET, carries the rule dropdown and
        #      both combinable filters, and ends with the reset link.
        text = template()
        start = text.index('<form method="get"')
        end = text.index("</form>", start)
        form = text[start:end]
        self.assertIn("url_for('guess_series_numbers.index')", form)
        self.assertIn('id="guess-search"', form)
        # Rule dropdown participates in the search.
        self.assertIn('<select class="form-control" id="guess-rule" name="rule">', form)
        self.assertIn('<option value="{{ rule.id }}"{% if rule.id == filters.rule %} selected{% endif %}>'
                      '{{ rule.label }}</option>', form)
        # Both combinable filters follow the addon convention.
        self.assertIn('name="metadata_filter" value="1"', form)
        self.assertIn('<select class="form-control" id="guess-field" name="field"', form)
        self.assertIn('<option value="empty"{% if filters.mode == \'empty\' %} selected{% endif %}>'
                      '{{ _(\'Is empty\') }}</option>', form)
        self.assertIn('placeholder="{{ _(\'One value or pattern per line\') }}"', form)
        self.assertIn('name="title_filter" value="1"', form)
        self.assertIn('placeholder="{{ _(\'One title or pattern per line\') }}"', form)
        self.assertIn('id="guess-search-submit"', form)
        reset = ('<p><a class="btn btn-danger" href="{{ url_for(\'guess_series_numbers.index\') }}">'
                 '{{ _(\'Reset\') }}</a></p>')
        self.assertEqual(text.count(reset), 1)
        form_end = text.index("</form>", text.index('id="guess-search"'))
        self.assertTrue(text[form_end + len("</form>"):].lstrip().startswith(reset))

    def test_no_results_without_search(self):
        # What: The results block lives only inside the search results
        #      branch, so the page shows no results before the first
        #      search.
        text = template()
        # Results render only inside the search results branch.
        results = text.split("{% elif groups %}", 1)[1].split("</form>", 1)[0]
        self.assertIn('id="guess-results"', results)
        self.assertIn("{{ _('No matching books.') }}", text)


class GuessPreviewTest(unittest.TestCase):
    # What: Suite for the preview section: the proposal with exclusions
    #      and the confirm and back buttons.

    def test_preview_section_apply_and_back(self):
        # What: The preview posts the record id, allows single-book
        #      exclusions, shows old and new indices, and offers the
        #      confirm and back buttons.
        text = template()
        preview = text.split('id="guess-preview">', 1)[1].split("</section>", 1)[0]
        self.assertIn("url_for('guess_series_numbers.apply'", preview)
        self.assertIn('name="record_id" value="{{ proposal.id }}"', preview)
        self.assertIn('name="csrf_token" value="{{ csrf_token() }}"', preview)
        self.assertIn('name="exclude" value="{{ id }}"', preview)
        self.assertEqual(preview.count("{{ _('Confirm Series Numbers') }}"), 1)
        self.assertIn("formaction=\"{{ url_for('guess_series_numbers.index') }}\"", preview)
        self.assertIn('{{ change.old_index|series_index }}', preview)
        self.assertIn('{{ change.new_index|series_index }}', preview)

    def test_selection_posts_to_preview_with_filters(self):
        # What: The results form posts the selected book ids to the
        #      preview endpoint.
        text = template()
        self.assertIn('<form method="post" action="{{ url_for(\'guess_series_numbers.preview\') }}"'
                      ' id="guess-results">', text)
        results = text.split('id="guess-results">', 1)[1].split("</form>", 1)[0]
        self.assertIn('name="books" value="{{ row.id }}"', results)
        self.assertIn("{{ _('Preview Series Numbers') }}", results)

    def test_guess_columns_in_matching_books(self):
        # What: Each result row shows the guessed change (old and new
        #      index), the confidence and the note of the rule.
        text = template()
        results = text.split('id="guess-results">', 1)[1].split("</form>", 1)[0]
        self.assertIn("{{ row.old_index|series_index }} &rarr; {{ row.new_index|series_index }}", results)
        self.assertIn("{{ row.confidence }}", results)
        self.assertIn("{{ _(note) }}", results)


class GuessWarningsTest(unittest.TestCase):
    # What: Suite for the safety notes of the page.

    def test_without_series_is_a_count_not_a_listing(self):
        # What: Books without a series are shown as a count only and
        #      are never listed or touched by the tool.
        text = template()
        self.assertIn("{{ result.without_series|length }} {{ _('books without a series are never changed') }}", text)
        self.assertNotIn("{% for id in result.without_series %}", text)
        self.assertNotIn("alert-danger", text)


class GuessHistoryTest(unittest.TestCase):
    # What: Suite for the history block and its delete confirmation.

    def test_history_section_and_delete_modal(self):
        # What: The history offers undo, single-record deletion and
        #      clearing, each with the shared confirm dialog.
        text = template()
        self.assertIn("{% if history and not proposal %}", text)
        history = text.split("{% if history and not proposal %}", 1)[1]
        self.assertIn("url_for('guess_series_numbers.undo'", history)
        self.assertIn("url_for('guess_series_numbers.delete_history'", history)
        self.assertIn("url_for('guess_series_numbers.clear_history'", history)
        self.assertIn('data-guess-delete="all"', history)
        self.assertIn("confirmDialog('guess-delete'", history)
        modal = text.split("{% block modal %}", 1)[1].split("{% endblock %}", 1)[0]
        self.assertIn("{{ delete_confirm_modal() }}", modal)


if __name__ == "__main__":
    unittest.main()
