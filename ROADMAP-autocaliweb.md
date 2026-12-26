# AutoCaliWeb

## Metadata Cleanup

- [ ] Improve candidate detection for initials, optional middle names, titles, name particles and multi-character typos where simple, testable rules provide useful results. Keep uncertain matches as suggestions and avoid grouping unrelated authors.
- [ ] Review suspicious single values and misplaced metadata only where simple rules provide clear benefits.
- [ ] Repeat the source-level NextGen comparison and review code readability, maintainability and unnecessary complexity.
- [ ] Complete the pinned ACW runtime integration tests with all required dependencies and native Calibre binaries.
- [ ] Complete native LXC checks for batch cleanup, exclusions, undo, ingest and metadata enforcement, including shared spelling changes, literal series names with numbers, legacy whitespace and separators, and concurrent editor/ingest writes.

## Mass Assign Series

- [ ] Verify the actual ACW forms and native Calibre operations, including exclusion, undo, series indices, series notes and concurrent updates.
- [ ] Complete native LXC installation, update, removal and UI checks.

## Guess Series Numbers

- [ ] Verify the actual ACW forms and native Calibre operations, including apply with exclusions, undo and history deletion.
- [ ] Complete native LXC installation, update, removal and UI checks.
