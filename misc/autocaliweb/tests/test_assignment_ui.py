"""Selection behavior of the actual assignment form script.

What: Checks the live JavaScript of the assignment page: the filters
      keep their state, the submit button enables only for a valid
      search, and group, book and all-selection stay in sync.
When: Runs with the local regression suite, after every change to the
      assignment template or to this suite; skips without Node.js.
How:  The test extracts the inline script from the template, replaces
      template expressions with plain strings, and runs it in Node.js
      against fake form elements that record every change.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a live Calibre installation.
"""
from pathlib import Path
import re
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
class AssignmentSelectionTest(unittest.TestCase):
    def test_group_and_book_selection_remain_synchronized(self):
        # What: Enable the filters step by step and click through the
        #      selection: the search button and field states, the
        #      group/book checkboxes and the counter must always agree.
        template = (Path(__file__).resolve().parents[1] /
                    "metadata_tools/mass_assign_series/templates/mass_assign_series.html").read_text()
        script = re.search(r"<script>(.*?)</script>", template, re.S).group(1)
        script = re.sub(r"{{.*?}}", '"test"', script)
        setup = """
const assert = require('node:assert/strict');
function box(value) {
  return {value, checked: false, addEventListener(event, fn) { this[event] = fn; }};
}
const books = [box('1'), box('2'), box('3')];
const groups = [box(), box()];
groups[0].dataset = {assignBooks: '1 2'};
groups[1].dataset = {assignBooks: '2 3'};
const all = box(), count = {}, submits = [{}, {}];
const metadata = box(), title = box(), field = box("series"), mode = box("empty"),
      query = box("retained"), titleMode = box("contains"), titleQuery = box("Gespenster Geschichten");
for (const [control, name] of [[field, "field"], [mode, "mode"], [query, "query"],
  [titleMode, "title_mode"], [titleQuery, "title_query"]]) control.name = name;
const searchForm = {addEventListener(event, fn) { this[event] = fn; }};
const searchButton = {};
const form = {querySelectorAll: selector => selector === '[data-assign-books]' ? groups
  : selector === 'button[type="submit"]' ? submits : books};
const document = {getElementById: id => ({'assign-results': form, 'assign-all': all, 'assign-count': count, 'assign-search': searchForm, 'assign-metadata-filter': metadata, 'assign-title-filter': title, 'assign-field': field, 'assign-mode': mode, 'assign-query': query, 'assign-title-mode': titleMode, 'assign-title-query': titleQuery, 'assign-search-submit': searchButton}[id]),
                  querySelectorAll: () => []};
const window = {addEventListener() {}};
"""
        assertions = """
assert.equal(searchButton.disabled, true);
assert.equal(field.disabled, true);
assert.equal(titleQuery.disabled, true);
metadata.checked = true;
searchForm.change();
assert.equal(searchButton.disabled, false);
assert.equal(query.disabled, true);
mode.value = "exact";
searchForm.change();
assert.equal(query.disabled, false);
query.value = " ";
searchForm.input();
assert.equal(searchButton.disabled, true);
title.checked = true;
searchForm.change();
assert.equal(searchButton.disabled, true);
metadata.checked = false;
searchForm.change();
assert.equal(searchButton.disabled, false);
query.value = "retained";
const data = new Map();
searchForm.formdata({formData: data});
assert.equal(data.get("query"), "retained");
assert.equal(data.get("mode"), "exact");
assert.equal(data.has("title_query"), false);
metadata.checked = true;
searchForm.change();
assert.equal(query.value, "retained");
assert.equal(searchButton.disabled, false);
titleQuery.value = "";
searchForm.input();
assert.equal(searchButton.disabled, true);
let prevented = false;
searchForm.submit({preventDefault() { prevented = true; }});
assert.equal(prevented, true);
title.checked = false;
searchForm.change();
assert.equal(searchButton.disabled, false);
assert.ok(submits.every(button => button.disabled));
groups[0].checked = true;
groups[0].change();
assert.equal(count.textContent, 2);
assert.equal(books[1].checked, true);
assert.equal(groups[1].indeterminate, true);
assert.ok(submits.every(button => !button.disabled));
books[1].checked = false;
books[1].change();
assert.equal(groups[0].indeterminate, true);
assert.equal(groups[1].checked, false);
assert.equal(count.textContent, 1);
all.checked = true;
all.change();
assert.equal(count.textContent, 3);
assert.equal(groups[0].checked, true);
assert.equal(groups[1].checked, true);
all.checked = false;
all.change();
assert.equal(count.textContent, 0);
assert.ok(submits.every(button => button.disabled));
"""
        subprocess.run(["node", "-e", setup + script + assertions], check=True)


class AssignmentTemplateTest(unittest.TestCase):
    # What: Suite for the structure of the assignment template itself.

    def test_visible_flat_book_table_and_batch_actions(self):
        # What: The results show a flat, visible book table (no
        #      details fold) with per-book checkboxes and batch
        #      preview buttons; the target field sits above the table.
        template = (Path(__file__).resolve().parents[1] /
                    "metadata_tools/mass_assign_series/templates/mass_assign_series.html").read_text()
        result = template.split('id="assign-results">', 1)[1].split("</form>", 1)[0]
        self.assertNotIn("<details", result)
        self.assertIn('{% for book in rows %}', result)
        self.assertIn('name="books" value="{{ book.id }}"', result)
        self.assertIn("{{ book.authors|join(' & ') }}", result)
        self.assertIn("{{ book.series|join(', ') }}", result)
        self.assertIn("data-assign-books=\"{{ group.books|join(' ') }}\"", result)
        self.assertEqual(result.count("Preview Assignment"), 2)
        self.assertLess(result.index('id="assign-target"'), result.index('{% for book in rows %}'))


    def test_preview_and_results_are_mutually_exclusive(self):
        # What: Preview and search results never render at the same
        #      time; the preview carries the hidden fields to
        #      re-submit the selection, and the results carry the
        #      history branch.
        template = (Path(__file__).resolve().parents[1] /
                    "metadata_tools/mass_assign_series/templates/mass_assign_series.html").read_text()
        preview, results = template.split("{% if proposal %}", 1)[1].split("{% elif groups %}", 1)
        self.assertIn('id="assignment-preview"', preview)
        self.assertNotIn('id="assign-results"', preview)
        self.assertEqual(preview.count("<table "), 1)
        self.assertIn("formaction=\"{{ url_for('mass_assign_series.index') }}\"", preview)
        self.assertIn('name="books" value="{{ id }}"', preview)
        self.assertIn('name="target" value="{{ target }}"', preview)
        self.assertIn('name="assignment" value="{{ assignment }}"', preview)
        self.assertIn("url_for('mass_assign_series.preview')", results)
        self.assertIn("{% if history and not proposal %}", results)

    def test_reset_below_search_forms_in_both_admin_pages(self):
        # What: Both admin pages (cleanup and assignment) have exactly
        #      one reset link, directly below the search form.
        root = Path(__file__).resolve().parents[1] / "metadata_tools"
        for path, endpoint in (("metadata_cleanup/templates/metadata_cleanup.html", "metadata_cleanup.index"),
                               ("mass_assign_series/templates/mass_assign_series.html", "mass_assign_series.index")):
            with self.subTest(path=path):
                template = (root / path).read_text()
                reset = f"<p><a class=\"btn btn-danger\" href=\"{{{{ url_for('{endpoint}') }}}}\">{{{{ _('Reset') }}}}</a></p>"
                self.assertEqual(template.count(reset), 1)
                form_end = template.index("</form>", template.index('<form method="get"'))
                self.assertTrue(template[form_end + len("</form>"):].lstrip().startswith(reset))
