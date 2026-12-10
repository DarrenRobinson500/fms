"""Comments that follow the edits made to their words. Copied from blue (apps.documents.anchors).

A comment on highlighted text keeps the words (quote) and the words either side (prefix, suffix), and the
editor finds them again by searching for them (docscore lib/commentAnchors). That fails the moment the
words themselves are reworded, which is what a comment usually asks for. So each time a document's text is
saved, follow_edit works out where each comment's words went: it finds them in the text as it was, compares
the old text with the new word by word, and moves the comment onto what took their place:

- text changed elsewhere: the comment's words are the same, only the words either side may differ;
- its words reworded: the comment is now on the new words, and keeps the words it was first made on
  (first_quote, first_prefix, first_suffix) so the editor can still find it in the Original view and the
  sidebar can say "Wording changed since this comment";
- its words deleted outright: the comment is left as it was, on the deleted words (the Mark-up view draws
  them in, struck through, and finds it there, as before).

The comparison is of the text as the editor shows it (plain_text: Markdown's formatting taken out, a '\n'
between blocks, as lib/commentAnchors docText reads a document), so a comment's words are found as the
editor found them. A comment whose words can't be found in the old text (formatting this doesn't read as
the editor does) is left alone: it's no worse off than before.
"""
import difflib
import html
import re

# A table cell's colour tag, `| {bg:green} Low |` (docscore lib/cellColours): not part of the cell's words.
CELL_COLOURS = ('green', 'amber', 'red', 'blue', 'grey')

CONTEXT = 40        # characters kept either side of the quote (as lib/commentAnchors)
OBJECT = '\uFFFC'   # a line break within a paragraph (the editor's non-text inline node)

# ── The text as the editor shows it ──────────────────────────────────────────

_ESCAPED = re.compile(r'\\([!-/:-@\[-`{-~])')
_HARD_BREAK = re.compile(r'(?: {2,}|\\)$')
_TABLE_ROW = re.compile(r'^\s*\|.*\|\s*$')
_TABLE_RULE = re.compile(r'^\s*\|?(\s*:?-+:?\s*\|)+\s*(:?-+:?\s*)?$')
_HEADING = re.compile(r'^\s{0,3}#{1,6}\s+')
_LIST_ITEM = re.compile(r'^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?')
_QUOTE = re.compile(r'^\s*>\s?')
_FENCE = re.compile(r'^\s*(```|~~~)')
_IMAGE = re.compile(r'!\[[^\]]*\]\([^)]*\)')
_LINK = re.compile(r'\[([^\]]*)\]\((?:[^()\s]|\([^)]*\))*(?:\s+"[^"]*")?\)')
_RULE = re.compile(r'^\s{0,3}(?:-{3,}|\*{3,}|_{3,}|={3,})\s*$')
_CELL_TAG = re.compile(r'^\{bg:(' + '|'.join(CELL_COLOURS) + r')\} ?')
_EMPHASIS = re.compile(r'\*+|~~|`+|(?<![A-Za-z0-9])_+|_+(?![A-Za-z0-9])')
_SPACES = re.compile(r'[ \t]+')


def _protect(text):
    """Escaped characters set aside (as private-use characters), so they aren't read as formatting."""
    return _ESCAPED.sub(lambda m: chr(0xE000 + ord(m[1])), text)


def _restore(text):
    return re.sub('[\uE000-\uE07F]', lambda m: chr(ord(m[0]) - 0xE000), text)


def _inline(text):
    """A block's words as shown: links as their words, formatting marks taken out. HTML is shown as written
    (the editor reads Markdown with html off), so tags are words too."""
    text = _IMAGE.sub(OBJECT, text)
    text = _LINK.sub(lambda m: m[1], text)
    text = _EMPHASIS.sub('', text)
    return html.unescape(_restore(text))


def _cells(line):
    """A table row's cells, as written (split on the | not escaped)."""
    body = line.strip()
    if body.startswith('|'):
        body = body[1:]
    if body.endswith('|'):
        body = body[:-1]
    return [_CELL_TAG.sub('', c.strip()) for c in body.split('|')]


def plain_text(markdown):
    """The document's text as the editor reads it (lib/commentAnchors docText): each block's words, a '\\n'
    between blocks (each table cell, list item, heading, paragraph), formatting taken out, runs of spaces
    as one."""
    blocks, para = [], []

    def end_para():
        if para:
            blocks.append(para[:])
            para.clear()

    in_code = False
    for raw in _protect(markdown or '').split('\n'):
        line = raw.rstrip('\r')
        if _FENCE.match(line):
            end_para()
            in_code = not in_code
            continue
        if in_code:                                   # a code block: each line as it is, one block
            para.append(_restore(line))
            continue
        if not line.strip():
            end_para()
            continue
        if _TABLE_RULE.match(line):
            continue
        if _RULE.match(line):                         # a rule, or the line under a heading: no words
            end_para()
            continue
        if _TABLE_ROW.match(line):
            end_para()
            blocks.extend([_inline(c)] for c in _cells(line))
            continue
        while _QUOTE.match(line):
            line = _QUOTE.sub('', line, count=1)
        starts = _HEADING.match(line) or _LIST_ITEM.match(line)
        if starts:
            end_para()
            line = line[starts.end():]
            if _HEADING.match(raw):                   # a heading is a block of its own
                blocks.append([_inline(line)])
                continue
        hard = bool(_HARD_BREAK.search(line))
        line = _HARD_BREAK.sub('', line).strip()
        para.append(_inline(line) + (OBJECT if hard else ''))
    end_para()
    out = []
    for parts in blocks:
        text = ''
        for part in parts:                            # a paragraph's lines read as one, a space between
            text += part if not text or text.endswith(OBJECT) else ' ' + part
        out.append(_SPACES.sub(' ', text).strip())
    return '\n'.join(out)


# ── Finding a comment's words ────────────────────────────────────────────────

def _common_end(a, b):
    n = 0
    while n < len(a) and n < len(b) and a[-1 - n] == b[-1 - n]:
        n += 1
    return n


def _common_start(a, b):
    n = 0
    while n < len(a) and n < len(b) and a[n] == b[n]:
        n += 1
    return n


def find_in_text(text, quote, prefix='', suffix=''):
    """The quote's place in `text` as (start, end), or None: of each place it appears, the one whose
    surrounding words best match (lib/commentAnchors findInText)."""
    if not quote:
        return None
    best, best_score = None, -1
    i = text.find(quote)
    while i >= 0:
        score = (_common_end(prefix or '', text[max(0, i - len(prefix or '')):i])
                 + _common_start(suffix or '', text[i + len(quote):i + len(quote) + len(suffix or '')]))
        if score > best_score:
            best, best_score = i, score
        i = text.find(quote, i + 1)
    return None if best is None else (best, best + len(quote))


# ── Following an edit ────────────────────────────────────────────────────────

_WORDS = re.compile(r'\s+|\w+|[^\w\s]')     # words, spaces, and each mark of punctuation on its own


_LINES = re.compile(r'[^\n]*\n|[^\n]+$')
_MOST_WORDS = 4000      # changed paragraphs compared word by word up to this many words a side; past it, one change


def _starts(tokens):
    at, out = 0, []
    for t in tokens:
        out.append(at)
        at += len(t)
    out.append(at)
    return out


def _char_ops(old, new):
    """[(equal, a0, a1, b0, b1)]: the old text's characters [a0, a1) against the new's [b0, b1), each run
    the same or changed. Paragraph by paragraph first, then word by word within the paragraphs that
    changed, so a small edit to a long document is quick."""
    out = []

    def compare(a, b, a_at, b_at, pattern):
        ta, tb = pattern.findall(a), pattern.findall(b)
        sa, sb = _starts(ta), _starts(tb)
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
            yield op, a_at + sa[i1], a_at + sa[i2], b_at + sb[j1], b_at + sb[j2]

    for op, a0, a1, b0, b1 in compare(old, new, 0, 0, _LINES):
        if op == 'equal':
            out.append((True, a0, a1, b0, b1))
        elif a1 > a0 and b1 > b0 and max(len(_WORDS.findall(old[a0:a1])),
                                         len(_WORDS.findall(new[b0:b1]))) <= _MOST_WORDS:
            out.extend((w == 'equal', *at) for w, *at in compare(old[a0:a1], new[b0:b1], a0, b0, _WORDS))
        else:
            out.append((False, a0, a1, b0, b1))
    return out


class _Mapping:
    """Where each place in the old text is in the new."""

    def __init__(self, old, new):
        self.ops = _char_ops(old, new)
        self.new_len = len(new)

    def start(self, p):
        """Where a quote starting at p starts now: in words unchanged, the same place; in words changed,
        where their replacement starts."""
        for same, a0, a1, b0, b1 in self.ops:
            if a0 <= p < a1:
                return b0 + (p - a0) if same else b0
        return self.new_len

    def end(self, p):
        """Where a quote ending at p ends now: in words changed, where their replacement ends."""
        for same, a0, a1, b0, b1 in self.ops:
            if a0 < p <= a1:
                return b0 + (p - a0) if same else b1
        return 0


def _alike(a, b):
    """How alike two passages' words are, 0 to 1."""
    wa, wb = re.findall(r'\w+', a.lower()), re.findall(r'\w+', b.lower())
    return difflib.SequenceMatcher(None, wa, wb, autojunk=False).ratio() if wa and wb else 0


def moved(old_text, new_text, anchor, mapping=None):
    """Where a comment's words are in new_text, given old_text: {quote, prefix, suffix}, or None when the
    words can't be found in the old text, were deleted outright, or now take in so much more (a whole
    rewrite) that it's no longer clear which words the comment is on."""
    at = find_in_text(old_text, anchor['quote'], anchor.get('prefix', ''), anchor.get('suffix', ''))
    if not at:
        return None
    mapping = mapping or _Mapping(old_text, new_text)
    s, e = mapping.start(at[0]), mapping.end(at[1])
    while s < e and new_text[s].isspace():
        s += 1
    while e > s and new_text[e - 1].isspace():
        e -= 1
    if e <= s:
        return None
    if e - s > 3 * len(anchor['quote']) + 200:
        return None
    prefix, suffix = new_text[max(0, s - CONTEXT):s], new_text[e:e + CONTEXT]
    if new_text[s:e] != anchor['quote']:
        # Reworded: only where it's clear these are the same words changed, not new words in their place.
        # Either the words either side are still there (as a sentence rewritten in place has) and the words
        # share some of the old (or are a few words, a figure in a table, say: nothing to compare), or
        # they're much like the old (the row around it reworded too).
        old_prefix, old_suffix = old_text[max(0, at[0] - CONTEXT):at[0]], old_text[at[1]:at[1] + CONTEXT]
        kept = _common_end(old_prefix, prefix) + _common_start(old_suffix, suffix) >= min(
            10, len(old_prefix) + len(old_suffix))
        alike = _alike(anchor['quote'], new_text[s:e])
        few = min(len(re.findall(r'\w+', anchor['quote'])), len(re.findall(r'\w+', new_text[s:e]))) <= 3
        if not (alike >= 0.5 or (kept and (alike >= 0.3 or few))):
            return None
    return {'quote': new_text[s:e], 'prefix': prefix, 'suffix': suffix}


ANCHOR_FIELDS = ['quote', 'quote_prefix', 'quote_suffix', 'first_quote', 'first_prefix', 'first_suffix']


def follow(items, old_markdown, new_markdown):
    """Moves each of `items` (anything with quote, quote_prefix, quote_suffix and first_*: a comment, a line
    a link goes to) from old_markdown onto new_markdown, in place. Returns those changed, to be saved."""
    items = [x for x in items if x.quote]
    if not items:
        return []
    old_text, new_text = plain_text(old_markdown), plain_text(new_markdown)
    if old_text == new_text:
        return []
    mapping = _Mapping(old_text, new_text)
    changed = []
    for x in items:
        now = moved(old_text, new_text, {'quote': x.quote, 'prefix': x.quote_prefix, 'suffix': x.quote_suffix},
                    mapping)
        if not now:
            continue
        if now['quote'] != x.quote and not x.first_quote:
            x.first_quote, x.first_prefix, x.first_suffix = x.quote, x.quote_prefix, x.quote_suffix
        if (now['quote'], now['prefix'][-200:], now['suffix'][:200]) == (x.quote, x.quote_prefix, x.quote_suffix):
            continue
        x.quote, x.quote_prefix, x.quote_suffix = now['quote'], now['prefix'][-200:], now['suffix'][:200]
        changed.append(x)
    return changed


def follow_edit(version, old_markdown, new_markdown):
    """Moves what is anchored to a version's words (its comments and highlights, and the lines other documents
    link to) from old_markdown onto new_markdown. Returns how many were moved."""
    from .models import Comment, LineAnchor
    comments = version.comments.filter(parent__isnull=True).exclude(quote='')
    moved_comments = follow(comments, old_markdown, new_markdown)
    Comment.objects.bulk_update(moved_comments, ANCHOR_FIELDS)
    moved_lines = follow(version.line_anchors.all(), old_markdown, new_markdown)
    LineAnchor.objects.bulk_update(moved_lines, ANCHOR_FIELDS)
    return len(moved_comments) + len(moved_lines)
