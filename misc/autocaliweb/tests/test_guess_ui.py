"""Template structure of the guess series numbers admin page."""
from pathlib import Path
import unittest


def template():
    return (Path(__file__).resolve().parents[1] /
            "metadata_tools/guess_series_numbers/templates/guess_series_numbers.html").read_text()


class GuessTemplateTest(unittest.TestCase):
    def test_rule_dropdown_and_reset_convention(self):
        text = template()
        self.assertIn('<select class="form-control" id="guess-rule" name="rule">', text)
        self.assertIn('<option value="{{ rule.id }}"{% if rule.id == current_rule %} selected{% endif %}>'
                      '{{ rule.label }}</option>', text)
        self.assertIn("{{ _('Preview Series Numbers') }}", text)
        reset = ('<p><a class="btn btn-danger" href="{{ url_for(\'guess_series_numbers.index\') }}">'
                 '{{ _(\'Reset\') }}</a></p>')
        self.assertEqual(text.count(reset), 1)
        form_end = text.index("</form>", text.index('id="guess-search"'))
        self.assertTrue(text[form_end + len("</form>"):].lstrip().startswith(reset))

    def test_error_alert_and_preview_section(self):
        text = template()
        self.assertIn('glyphicon glyphicon-warning-sign', text)
        preview = text.split('id="guess-preview">', 1)[1].split("</section>", 1)[0]
        self.assertIn("url_for('guess_series_numbers.apply'", preview)
        self.assertIn('name="record_id" value="{{ proposal.id }}"', preview)
        self.assertIn('name="csrf_token" value="{{ csrf_token() }}"', preview)
        self.assertIn('name="exclude" value="{{ id }}"', preview)
        self.assertEqual(preview.count("{{ _('Confirm Series Numbers') }}"), 1)
        self.assertIn("formaction=\"{{ url_for('guess_series_numbers.index') }}\"", preview)
        self.assertIn('{{ change.old_index }}', preview)
        self.assertIn('{{ change.new_index }}', preview)

    def test_result_tables_and_counters(self):
        text = template()
        self.assertIn("books without a series are never changed", text)
        self.assertIn('{{ proposal.old_index }} &rarr; {{ proposal.new_index }}', text)
        self.assertIn("{{ proposal.confidence }}", text)
        self.assertIn("{{ _(note) }}", text)
        self.assertIn("{{ _(item.reason) }}", text)
        self.assertIn("{{ result.correct|length }}", text)
        self.assertIn("{{ _('No proposed series numbers.') }}", text)

    def test_history_section_and_delete_modal(self):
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
