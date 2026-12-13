# Documents: build plan

A cut-down version of blue's Library document editor, for the FMS. Written 8 December 2026 from blue as it stands, after Darren marked each of blue's 42 editor capabilities Needed or Not needed (the capability sheet: https://claude.ai/artifact/N8KxDbc7ZVPzt22sSkVfJW). 25 are needed.

## 1. What is in and what is out

| # | Capability | In | Where it comes from in blue |
| --- | --- | --- | --- |
| 1 | Rich-text toolbar | Yes | `frontend/librarycore/src/components/RichTextEditor.jsx` |
| 2 | Markdown storage and the rendered / Markdown switch | Yes | `RichTextEditor.jsx`, `tiptap-markdown` |
| 3 | Format pasted Markdown | Yes | `RichTextEditor.jsx` |
| 4 | Tables, kept in Markdown's shape | Yes | `frontend/markdown-tables`, `lib/tableRows.js` |
| 5 | Cell colours | Yes | `lib/cellColours.js` (editor only: no Word download) |
| 6 | Pictures | Yes (13 December 2026) | First taken out; brought back from blue at Darren's request: `apps/docs/pictures.py`, `components/pictureNode.js` (CONVENTIONS decision 142) |
| 7 | Adjustable page width | Yes | `RichTextEditor.jsx` |
| 8 | Placeholder text | Yes | `@tiptap/extension-placeholder` |
| 9 | Autosave and concurrent editing | Yes | `lib/merge.js`, the save in `pages/LibraryDocumentPage.jsx` |
| 10 | Links to documents | Yes | `LibraryLinks` in `RichTextEditor.jsx` |
| 11 | Links to a line in another document | Yes | `apps/library/line_links.py`, `LineAnchor` |
| 12 | Versions | Yes | `PolicyVersion` |
| 13 | Change summary | No | |
| 14 | Diff view | Yes | `components/VersionDiffModal.jsx` |
| 15 | Document metadata | Minimal | Title, reference, author only (decision D2) |
| 16 | Staged review | No | |
| 17 | Tracked changes | Yes | `lib/trackedMarkup.js`, the replay in `apps/library/reviews.py` |
| 18 | Accept or reject each change | Yes, by the author | `reviews.py`, `components/ReviewPanel.jsx` |
| 19 | Choice of what to compare against | Yes, published versions only | `ReviewPanel.jsx` |
| 20 | Locked meeting papers | No | |
| 21 | Comments | Yes | `apps/documents`, `components/CommentSidebar.jsx` |
| 22 | Comments follow edits | Yes | `apps/documents/anchors.py`, `lib/commentAnchors.js` |
| 23 | Replies, resolve, delete | Yes | `CommentSidebar.jsx` |
| 24 | Private comments and highlights | Yes | `CommentSidebar.jsx` |
| 25 | Comments on a published version read-only | Yes | `apps/documents/views.py` |
| 26 | Meeting extras | No | |
| 27 | Download as .md | Yes | `components/DocumentActionsPanel.jsx` |
| 28-30 | Word download, Word and PDF import | No | |
| 31 | Backup and restore | No | |
| 32 | Reset document | Yes, redefined | Decision D5 |
| 33 | Audit log | Yes anyway | The FMS's `core_audit_log` (decision D7) |
| 34 | Role permissions | Two capabilities | Decision D6 |
| 35 | Create AI Draft | Yes | `apps/library/ai_draft.py` |
| 36 | AI Change | Yes | `apps/library/library_edits.py`, `components/LibraryEditPanel.jsx`, `lib/aiSuggestions.js` |
| 37 | AI Chat | Yes | `apps/library/library_chat.py`, `components/LibraryChatPanel.jsx` |
| 38-42 | AI review tools, acknowledgements, requirement links, procedure extras, APRA | No | |

## 2. Decisions

| # | Question | Decision | Why |
| --- | --- | --- | --- |
| D1 | Where documents live | A new app, `apps/docs` (label `docs`, tables `docs_*`), and a new SPA, `frontend/docscore`, served at `/docs/`. `('docs', 'Documents')` added to `APPS`, so a function opens it like any other app | One SPA per app, as blue and the FMS do. Documents are used by operators and site admins alike, so they belong in neither app |
| D2 | Metadata | A document has a title, a reference and an author, nothing else. The reference is `DOC-NNNN`, given on creation and never changed. The author is the person who created it | Darren, 8 December. Links (10, 11) need a reference; accept and reject (18) need an author |
| D3 | Who accepts and rejects | The author, and only the author. They decide every tracked change, their own included. The author also publishes, and cannot publish while a change is undecided (as blue's `publish_blocker`) | Darren, 8 December. Publishing with changes undecided would publish text nobody chose |
| D4 | Tracked changes without a review | A draft's changes are tracked against the last published version, each credited to whoever made it. A document never published has no mark-up: its first version is simply written. The author may compare against any earlier published version to read, but accepts and rejects only against the last one (as blue's default comparison) | Blue starts its mark-up when a review begins; with no review stages, publishing is the only fixed point |
| D5 | Reset | The author or an administrator resets a document: every version but the latest is deleted, published ones included, with every tracked change, every comment and every highlight. The latest text is kept as v1, a draft. A reason is required, and the audit log records how much was removed | Darren, 8 December: lose all versioning, keep the current text, in draft. Comments go too, as in blue's reset: their versions are gone |
| D6 | Permissions | `docs` app access lets a person read documents, comment and highlight. Capability `docs.documents` lets them create documents and edit drafts. Accepting, rejecting, publishing and resetting are the author's (an administrator may reset). No roles beyond that | "Role permissions" was marked not needed; this is the least the FMS's permission model needs |
| D7 | Audit | Creating, publishing, accepting, rejecting and resetting are written to `core_audit_log`. Saves are not: the version's own history is their record | Marked not needed, but FMS-AUD-01 asks for every material change to be audited, and `apps.core.audit.record` makes it a line each |
| D8 | A person's colour | Each person's tracked changes and highlights take a colour from a fixed palette of 12, chosen by their user id. No colour field on the profile | Blue reads a colour set on the People page; the FMS has none, and nobody needs to choose one |
| D9 | AI | The Anthropic Python SDK, the key in `ANTHROPIC_API_KEY` (decouple, `.env.example`), the model in `DOCS_AI_MODEL` defaulting to the latest Opus. Calls run as Celery tasks, each leaving a record with its status, so a failure shows on the page (no silent failures). Without a key the AI buttons are hidden and the API answers 503 | Darren, 8 December: the on-site servers may reach the internet. Celery is already there |
| D10 | What the AI reads | AI Draft and AI Chat read every published document (and the asker's own drafts); AI Change proposes edits only in drafts the asker may edit | Blue's library has hundreds of documents; the FMS starts with none, so no selection step is needed until it grows |

## 3. Models (`apps/docs`)

| Model | Holds |
| --- | --- |
| `Document` (`docs_document`) | `reference` (unique), `title`, `author`, `created_at`, `updated_at` |
| `Version` (`docs_version`) | `document`, `number`, `status` (draft, published, superseded), `content` (Markdown), `saved_by`, `saved_at`, `published_at`. One draft at most per document; one published |
| `Save` (`docs_save`) | Each save of a draft: who, when, the text. The tracked changes are replayed from these, so each word is credited to whoever wrote it (blue's `PolicyVersionStep` and `ReviewReplay`, cut down) |
| `ChangeDecision` (`docs_change_decision`) | The author's accept or reject of one tracked change, by its id (blue's `PolicyReviewEdit`) |
| `LineAnchor` (`docs_line_anchor`) | A line other documents link to: key, quote, prefix, suffix (as blue) |
| `Comment` (`docs_comment`) | On a version: whole-document or anchored to words (quote, prefix, suffix), `parent` for replies, `private`, `resolved`, a highlight is a private comment with no text (blue's `apps.documents.DocumentComment`) |
| `AiRequest` (`docs_ai_request`) | One AI Draft, AI Change or AI Chat request: kind, who, the prompt, status, error, result |
| `AiEdit` (`docs_ai_edit`) | One edit AI Change proposes: the version, the passage, the replacement, status (pending, approved, dismissed, stale) |
| `ChatTurn` (`docs_chat_turn`) | A question and its answer, the asker's alone |

## 4. Slices

Each slice ends with its tests passing, the pre-push hook clean, and a section in CONVENTIONS.md (what was built, decisions, acceptance), as the S-slices do.

**D-1. Documents and the editor.** `apps/docs` with `Document`, `Version`, `Save`; create, list, open, save (autosave with the merge of someone else's save), publish (a new draft follows, equal to the published text), diff any two versions, download .md, reset (D5); the `docs` app and capability; the audit records. `frontend/docscore`: the list page (search by reference and title), the document page, the editor with the toolbar, tables, cell colours, page width, placeholder, the rendered / Markdown switch and Format pasted Markdown; `frontend/markdown-tables` copied in as a shared package. Pictures taken out.

**D-2. Comments and links.** `Comment` and `LineAnchor`; comments on the document and on words, replies, resolve, delete, private comments and highlights; comments moved onto reworded words after each save (`anchors.py`); read-only on a published version; links to documents and to lines (Copy link, followed links highlighted, the "no longer there" notice).

**D-3. Tracked changes.** The replay of saves against the last published version, credited per person (D4, D8); the Original, Marked up and Final views in the editor; the author's list of changes in document order, accept, reject, and publish blocked while any is undecided; comparing against an earlier published version, read only. The largest slice: blue's `trackedMarkup.js` is ported whole (it mirrors the server's word diff), and `reviews.py` is cut to the replay and the decisions, without stages, reviewers or rounds.

**D-4. AI.** The SDK and settings (D9); `AiRequest` as Celery tasks; Create AI Draft (a new document from a prompt, linking to others by reference); AI Change (edits proposed in plain words, marked up in the document, approved or dismissed one at a time or Accept all, stale if the passage has changed); AI Chat (questions answered from the documents, downloadable as .md).

## 5. Risks

- **Tracked changes (D-3).** The client and the server must split a person's changes the same way, or the list and the mark-up disagree. Blue solves this by porting Python's `difflib.SequenceMatcher` to JavaScript; the port and blue's tests for it come across together.
- **Taking pictures out.** They are threaded through the editor, the mark-up and comment anchoring. Removing them is a careful cut, tested against blue's own tests with the picture cases dropped.
- **AI on site.** Document text leaves the site for Anthropic's API. Agreed by Darren; the README will say so.
- **Reset is final.** No backup is kept (capability 31 is out). The page asks for the reason and says plainly what will be lost before it acts.
