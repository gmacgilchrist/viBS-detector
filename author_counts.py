#!/usr/bin/env python3
import argparse
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path


def strip_diacritics(s: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')


ORG_KEYWORDS = [
    'university','press','agency','ministry','department','office','committee','commission',
    'organization','organisation','society','association','council','institute','laboratory','laboratories',
    'centre','center','bureau','academy','corporation','foundation','company','limited','gov',
    'ipcc','epa','united nations','world bank','oecd','who','unicef','noaa','met office','panel','report','brief',
    'working group','task force','secretariat','programme','program','division'
]
ACRONYM_RE = re.compile(r"\b[A-Z]{2,}[A-Z0-9\-]*\b")

PARTICLES = {
    'de','del','de la','van','von','der','den','da','dos','di','la','le','du','st','san','santa'
}
SUFFIXES = {'jr','jr.','sr','sr.','ii','iii','iv'}


def looks_like_org(name: str) -> bool:
    n = (name or '').strip()
    if not n:
        return False
    nl = n.lower()
    if any(k in nl for k in ORG_KEYWORDS):
        return True
    if ACRONYM_RE.search(n):
        return True
    return False


def canonicalize_org_key(name: str) -> str:
    """Return a conservative canonical key for organizations without reformatting names.

    - Trim, collapse internal whitespace
    - Normalize obvious acronym dots (e.g., I.P.C.C. -> IPCC)
    - Lowercase for the key to cluster case variants, but do not alter variants recorded
    """
    n = (name or '').strip().strip('.')
    # Collapse multiple spaces
    n = re.sub(r"\s+", " ", n)
    # Remove dots within all-caps acronym tokens like I.P.C.C.
    def undot_token(tok: str) -> str:
        if len(tok) >= 3 and tok.replace('.', '').isupper() and all(ch.isalpha() or ch == '.' for ch in tok):
            return tok.replace('.', '')
        return tok
    n = ' '.join(undot_token(t) for t in n.split(' '))
    return n.lower()


def _initials_from_tokens(tokens):
    initials = []
    last_added = None
    for t in tokens:
        t = t.strip()
        if not t:
            continue
        # Hyphenated given names
        parts = t.split('-')
        hy = []
        for p in parts:
            p = p.strip()
            if not p:
                continue
            if p.isupper() and len(p) > 1:
                # e.g., RSJ -> R. S. J.
                hy.append(' '.join(ch.upper() + '.' for ch in p if ch.isalpha()))
            elif '.' in p:
                # e.g., R.S.J. -> R. S. J.
                letters = [ch for ch in p if ch.isalpha()]
                hy.append(' '.join(ch.upper() + '.' for ch in letters))
            else:
                hy.append(p[0].upper() + '.')
        token_initial = '-'.join(hy)
        if token_initial and token_initial != last_added:
            initials.append(token_initial)
            last_added = token_initial
    return ' '.join(initials)


def canonicalize_person(name: str) -> str | None:
    s = (name or '').strip().strip('.')
    if not s:
        return None
    # Normalize suffix punctuation in comma form: "Last, Jr., R." -> "Last Jr., R."
    s = re.sub(r"\b([A-Z][A-Za-z'\-]+)\s*,\s*(Jr\.?|Sr\.?|II|III|IV)\s*,", r"\1 \2,", s)
    # Comma form: Last, Given
    if ',' in s:
        last, given = s.split(',', 1)
        last = last.strip()
        given = given.strip()
        # Move leading suffix from given onto last if present
        m_sfx = re.match(r'^\s*(Jr\.?|Sr\.?|II|III|IV)\s*,?\s*(.*)$', given)
        if m_sfx:
            last = f"{last} {m_sfx.group(1)}".strip()
            given = m_sfx.group(2)
        given_letters = re.findall(r"[A-Za-z]+(?:-[A-Za-z]+)?|[A-Z]+", given)
        ini = _initials_from_tokens(given_letters)
        last_clean = re.sub(r"\s+", " ", strip_diacritics(last)).strip()
        return f"{last_clean}, {ini}" if ini else last_clean
    # No comma: Given ... Last [Suffix]
    tokens = [t for t in re.split(r"\s+", s) if t]
    if len(tokens) < 2:
        return strip_diacritics(s)
    suffix = None
    if tokens[-1].lower() in SUFFIXES and len(tokens) >= 3:
        suffix = tokens.pop()
    # Determine last-name span including particles
    last_tokens = [tokens[-1]]
    i = len(tokens) - 2
    while i >= 0:
        t = tokens[i].lower()
        if t in PARTICLES:
            last_tokens.insert(0, tokens[i])
            i -= 1
            continue
        if i >= 1 and (tokens[i-1].lower() + ' ' + t) in PARTICLES:
            last_tokens[:0] = [tokens[i-1], tokens[i]]
            i -= 2
            continue
        break
    given_tokens = tokens[:i+1]
    if suffix:
        last_tokens.append(suffix)
    ini = _initials_from_tokens(given_tokens)
    last_clean = strip_diacritics(' '.join(last_tokens))
    return f"{last_clean}, {ini}" if ini else last_clean


def normalize_author(name: str) -> tuple[str, str] | tuple[None, None]:
    if not isinstance(name, str):
        return None
    name = name.strip()
    if not name:
        return None
    # Remove trailing 'et al.'
    name = re.sub(r"\bet\.?\s*al\.?\b", "", name, flags=re.IGNORECASE).strip()
    # Handle organizations: return a conservative canonical key + original variant
    if looks_like_org(name):
        key = canonicalize_org_key(name)
        return key, name
    # Otherwise a person
    person = canonicalize_person(name)
    return (person, name) if person else (None, None)


def main():
    parser = argparse.ArgumentParser(description='Aggregate author counts from parsed citations JSON.')
    parser.add_argument('input', help='Path to parsed citations JSON (array of records)')
    parser.add_argument('-o', '--output', default='author_counts.json', help='Output JSON filepath')
    args = parser.parse_args()

    inp = Path(args.input)
    data = json.loads(Path(inp).read_text(encoding='utf-8'))

    author_map: dict[str, set] = defaultdict(set)  # key -> set of variants
    work_counts: dict[str, int] = defaultdict(int)  # key -> works count
    canonical_label: dict[str, str] = {}  # key -> display label (for persons, canonical; for orgs, best variant)

    for rec in data:
        authors = rec.get('authors') or []
        if not isinstance(authors, list):
            continue
        seen_in_work = set()
        for a in authors:
            key, variant = normalize_author(a)
            if not key:
                continue
            author_map[key].add(variant)
            # For persons, the canonical label is their canonical person form (key already); for orgs, choose a stable variant
            if key not in canonical_label:
                # Heuristic: for org keys (lowercase strings), choose lexicographically smallest variant case-insensitive
                # For persons, if variant looks like 'Last, F.' keep the canonical (key title-cased already by person canon)
                if looks_like_org(variant):
                    canonical_label[key] = sorted({variant}, key=lambda s: s.lower())[0]
                else:
                    canonical_label[key] = key
            seen_in_work.add(key)
        for k in seen_in_work:
            work_counts[k] += 1

    # Build sorted output
    out = []
    for k in sorted(work_counts.keys(), key=lambda s: (canonical_label.get(k, k)).lower()):
        variants = sorted(author_map.get(k, []), key=lambda s: s.lower())
        label = canonical_label.get(k, k)
        out.append({
            'author': label,
            'works_count': work_counts[k],
            'variants': variants,
        })

    Path(args.output).write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding='utf-8')
    print(f"Wrote {len(out)} authors to {args.output}")


if __name__ == '__main__':
    main()
