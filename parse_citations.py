import argparse
import json
import os
import re
import requests
import unicodedata
from urllib.parse import urlparse

# ---------------------------
# String helpers
# ---------------------------

def normalize_string(s):
    """Normalizes a string by converting to lowercase, removing diacritics, and non-alphanumeric characters."""
    if not isinstance(s, str):
        return ""
    # Normalize to NFD (Canonical Decomposition) and remove combining characters
    s = ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')
    # Encode to ASCII and decode back to remove non-ASCII characters (like umlauts)
    s = s.encode('ascii', 'ignore').decode('utf-8')
    # Convert to lowercase and remove non-alphanumeric characters (keep spaces for now)
    s = re.sub(r'[^a-z0-9\s]', '', s.lower())
    return s

# ---------------------------
# Heuristic parsing helpers
# ---------------------------

URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)
YEAR_PATTERN = re.compile(r"\b(19|20)\d{2}\b")


def _normalize_title_for_key(title: str | None) -> str | None:
    if not title or not isinstance(title, str):
        return None
    # Ignore capitalization and spacing differences
    t = re.sub(r"\s+", " ", title).strip().lower()
    return t or None


def _lead_author_key(authors: list[str] | None) -> str | None:
    if not authors or not isinstance(authors, list) or not authors:
        return None
    a0 = (authors[0] or "").strip()
    if not a0:
        return None
    if "," in a0:
        surname = a0.split(",", 1)[0].strip()
    else:
        surname = a0.strip()
    k = re.sub(r"\s+", " ", surname).strip().lower()
    return k or None


def split_authors(authors_str):
    """Split an author string into canonicalized authors.

    Logic:
    - Decide human vs organization: if the string begins with a human pattern, parse as humans; otherwise, return a single organization.
    - Humans: first author is 'Surname, Given/Initials'; subsequent authors may be 'Surname, Given/Initials' or 'Given/Initials Surname'.
    - Persons emitted as 'Surname, F.' min; orgs kept as-is.
    """
    if not authors_str:
        return []

    text = authors_str.strip()
    text = re.sub(r"\bet\.?\s*al\.?\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*(?:\band\b|&)\s*", ", ", text, flags=re.IGNORECASE)
    # Normalize suffix commas: "Last, Jr., R." -> "Last Jr., R."
    text = re.sub(r"\b([A-Z][A-Za-z'\-]+)\s*,\s*(Jr\.?|Sr\.?|II|III|IV)\s*,", r"\1 \2,", text)

    ORG_KEYWORDS = (
        'team', 'working group', 'workgroup', 'committee', 'commission', 'council', 'consortium',
        'agency', 'administration', 'department', 'ministry', 'office', 'organization', 'organisation',
        'society', 'association', 'academy', 'laboratory', 'laboratoire', 'institute', 'instituto', 'centre', 'center',
        'university', 'college', 'school', 'press', 'foundation', 'brief',
        'panel', 'report', 'task force', 'working party', 'assessment report', 'special report',
        'secretariat', 'programme', 'program', 'division', 'task group', 'project', 'initiative',
        'authority', 'attribution', 'bureau', 'resource', 'resources'
    )

    def is_org_name(x: str) -> bool:
        if not x:
            return False
        t = x.strip().strip('.').strip()
        if not t:
            return False
        if t.isupper() and len(t) >= 2:
            return True
        if re.fullmatch(r"[A-Z0-9\-]{2,}", t):
            return True
        tl = t.lower()
        if any(k in tl for k in ORG_KEYWORDS):
            return True
        if t in {"NASA", "EPA", "NOAA", "IPCC", "UN", "WHO", "FAO", "OECD", "AR5", "AR6"}:
            return True
        return False

    def is_org_phrase(x: str) -> bool:
        t = x.strip()
        if is_org_name(t):
            return True
        tl = t.lower()
        if re.search(r"\bworking\s+group\b", tl) and re.search(r"\b[A-Z]{2,}\b", t):
            return True
        if re.search(r"\b(task\s+force|assessment\s+report|special\s+report)\b", tl) and re.search(r"\b[A-Z]{2,}\b", t):
            return True
        return False

    def initials_from_given(g: str) -> str:
        parts = [p for p in re.split(r"\s+", g.strip()) if p]
        ini = []
        for p in parts:
            hy = p.split('-')
            hy_out = []
            for hg in hy:
                hg = hg.strip()
                if not hg:
                    continue
                if hg.isupper() and len(hg) > 1:
                    hy_out.append(' '.join([ch.upper() + '.' for ch in hg if ch.isalpha()]))
                elif '.' in hg:
                    letters = [ch for ch in hg if ch.isalpha()]
                    if letters:
                        hy_out.append(' '.join([ch.upper() + '.' for ch in letters]))
                    else:
                        hy_out.append(hg[0].upper() + '.')
                else:
                    hy_out.append(hg[0].upper() + '.')
            ini.append('-'.join(hy_out))
        return " ".join(ini)

    # Regex building blocks
    NAME_TOKEN = r"[A-Z][A-Za-z'\-]+"
    SUFFIX = r"(?:Jr\.?|Sr\.?|II|III|IV)"
    PARTICLE = r"(?:de|del|de la|van|von|der|den|da|dos|di|la|le|du|st\.?|san|santa)"
    LAST_MULTI = rf"(?:{NAME_TOKEN}|{PARTICLE})(?:\s+(?:{NAME_TOKEN}|{PARTICLE}))*"
    LAST_MULTI_SFX = rf"{LAST_MULTI}(?:\s+{SUFFIX})?"
    # Accept capitalized words, dotted initials, or compact undotted initial clusters (e.g., RSJ)
    GIVEN_CHUNK = r"(?:[A-Z][a-z']+(?:-[A-Z][a-z']+)*|(?:[A-Z]\.)+|[A-Z]{2,}|[A-Z]\b)"
    GIVEN_MULTI = rf"{GIVEN_CHUNK}(?:\s+{GIVEN_CHUNK})*"
    GIVEN_INITIALS = r"(?:[A-Z]\.)+(?:\s*[A-Z]\.)*"
    GIVEN_INITIALS_COMPACT = r"[A-Z]{2,6}"

    re_first_last_given = re.compile(rf"^(?P<last>{LAST_MULTI_SFX})\s*,\s*(?P<given>{GIVEN_MULTI})")
    re_first_given_last_sfx = re.compile(rf"^(?P<given>{GIVEN_MULTI})\s+(?P<base_last>{LAST_MULTI})\s+(?P<sfx>{SUFFIX})\b")
    re_first_given_last = re.compile(rf"^(?P<given>{GIVEN_MULTI})\s+(?P<last>{LAST_MULTI_SFX})")
    re_first_last_initials = re.compile(rf"^(?P<last>{LAST_MULTI_SFX})\s+(?P<given>{GIVEN_INITIALS})")
    re_first_last_compact_initials = re.compile(rf"^(?P<last>{LAST_MULTI_SFX})\s+(?P<given>{GIVEN_INITIALS_COMPACT})\b")
    re_first_compact_initials_last = re.compile(rf"^(?P<given>{GIVEN_INITIALS_COMPACT})\s+(?P<last>{LAST_MULTI_SFX})\b")

    def plausible_last(seg: str) -> bool:
        s = seg.strip()
        if not s:
            return False
        tokens = s.split()
        # Allow if any particle (lowercase) is present, or only one token, or ends with suffix
        if len(tokens) == 1:
            return True
        if re.search(rf"\b{PARTICLE}\b", s):
            return True
        if re.search(rf"\b{SUFFIX}$", s):
            return True
        # Otherwise, multiple Titlecase tokens likely 'Given Last' misread; treat as implausible
        return False

    # Decide human vs org based on the start of the string
    human_mode = False
    pos = 0
    m = re_first_last_given.search(text)
    if m and plausible_last(m.group('last')) and not re.fullmatch(r"(?i)(panel|report|brief|authority|attribution|bureau|resources?)", m.group('last').strip()):
        human_mode = True
        last = m.group('last').strip()
        given = m.group('given').strip()
        ini = initials_from_given(re.sub(r"\.+", ".", given))
        if last and ini:
            first_formatted = f"{last}, {ini}"
        else:
            first_formatted = None
        pos = m.end()
    else:
        m = re_first_given_last_sfx.search(text)
        if m:
            last = (m.group('base_last') + ' ' + m.group('sfx')).strip()
            if not is_org_phrase(last):
                human_mode = True
                given = m.group('given').strip()
                ini = initials_from_given(re.sub(r"\.+", ".", given))
                first_formatted = f"{last}, {ini}"
                pos = m.end()
            else:
                first_formatted = None
        else:
            m = re_first_given_last.search(text)
            if m and plausible_last(m.group('last')) and not is_org_phrase(m.group('last')):
                last = m.group('last').strip()
                if not is_org_phrase(last):
                    human_mode = True
                    given = m.group('given').strip()
                    ini = initials_from_given(re.sub(r"\.+", ".", given))
                    first_formatted = f"{last}, {ini}"
                    pos = m.end()
                else:
                    first_formatted = None
            else:
                # As a final exception, allow 'Last Initials' (dotted or compact) or 'CompactInitials Last'
                m = re_first_last_initials.search(text)
                if not m:
                    m = re_first_last_compact_initials.search(text)
                if not m:
                    m = re_first_compact_initials_last.search(text)
                if m and plausible_last(m.group('last')) and not is_org_phrase(m.group('last')):
                    human_mode = True
                    last = m.group('last').strip()
                    given = (m.group('given') or '').strip()
                    ini = initials_from_given(given)
                    first_formatted = f"{last}, {ini}" if ini else last
                    pos = m.end()
                else:
                    first_formatted = None

    if not human_mode:
        return [text] if text else []

    authors_out: list[str] = []
    if first_formatted:
        authors_out.append(first_formatted)

    # Prepare remainder and parse subsequent authors
    remainder = text[pos:]
    # Scan by consuming delimiters + author patterns
    p_last_given = re.compile(rf"^(?P<last>{LAST_MULTI_SFX})\s*,\s*(?P<given>{GIVEN_MULTI})")
    p_last_initials = re.compile(rf"^(?P<last>{LAST_MULTI_SFX})\s+(?P<given>{GIVEN_INITIALS})")
    p_last_compact_initials = re.compile(rf"^(?P<last>{LAST_MULTI_SFX})\s+(?P<given>{GIVEN_INITIALS_COMPACT})\b")
    p_given_last_sfx = re.compile(rf"^(?P<given>{GIVEN_MULTI})\s+(?P<base_last>{LAST_MULTI})\s+(?P<sfx>{SUFFIX})\b")
    p_given_last = re.compile(rf"^(?P<given>{GIVEN_MULTI})\s+(?P<last>{LAST_MULTI_SFX})")
    # Compact initials first (e.g., R.S.J. Tol or RSJ Tol)
    p_compact_initials_last = re.compile(rf"^(?P<given>(?:[A-Z]\.)+|{GIVEN_INITIALS_COMPACT})\s+(?P<last>{LAST_MULTI_SFX})")

    while True:
        if not remainder.strip():
            break
        # consume delimiters (spaces, commas, semicolons)
        m_delim = re.match(r"^[\s,;]+", remainder)
        if m_delim:
            remainder = remainder[m_delim.end():]
        # try patterns in order
        matched = False
        for kind, pat in (
            # Prefer forms that start with initials (compact/dotted) before 'Last, Given' to avoid misreading
            ('compact_ini_last', p_compact_initials_last),
            ('given_last_sfx', p_given_last_sfx),
            ('given_last', p_given_last),
            ('last_initials', p_last_initials),
            ('last_compact_initials', p_last_compact_initials),
            ('last_given', p_last_given),
        ):
            m2 = pat.search(remainder)
            if m2:
                seg = remainder[m2.start():m2.end()]
                # If the matched segment reads like an organization phrase, stop parsing further humans
                if is_org_phrase(seg):
                    matched = True
                    remainder = remainder[m2.end():]
                    break
                if kind == 'given_last_sfx':
                    last2 = (m2.group('base_last') + ' ' + m2.group('sfx')).strip()
                    given2 = m2.group('given').strip()
                elif kind == 'compact_ini_last':
                    last2 = m2.group('last').strip()
                    # Expand compact initials 'R.S.J.' or 'RSJ' into 'R. S. J.'
                    comp = m2.group('given').strip()
                    given2 = ' '.join([ch + '.' for ch in comp if ch.isalpha()])
                else:
                    last2 = m2.group('last').strip()
                    given2 = m2.group('given').strip()
                # Avoid organization-like last names
                if re.fullmatch(r"(?i)(panel|report|committee|commission|council|organization|organisation|working|group|task|force|secretariat|programme|program|ministry|department|office|division|brief)", last2):
                    # treat as end of human parsing
                    remainder = remainder[m2.end():]
                    matched = True
                    break
                ini2 = initials_from_given(re.sub(r"\.+", ".", given2))
                if ini2:
                    authors_out.append(f"{last2}, {ini2}")
                remainder = remainder[m2.end():]
                matched = True
                break
        if not matched:
            break

    # Deduplicate preserving order
    seen = set()
    final = []
    for a in authors_out:
        if a and a not in seen:
            seen.add(a)
            final.append(a)
    return final


def parse_reference_heuristic(full_reference):
    """Best-effort parsing of a reference string into structured fields when Crossref is not used or fails."""
    # URL(s)
    urls = URL_PATTERN.findall(full_reference)
    url = urls[0] if urls else None

    # DOI from raw string
    doi = extract_doi(full_reference)

    # Year: capture year even when parentheses include month/day, e.g., (2020, July 22)
    year = None
    year_span_end = None
    m_paren_year = re.search(r"\(\s*(\d{4})(?:[^)]*)\)", full_reference)
    if m_paren_year:
        year = m_paren_year.group(1)
        year_span_end = m_paren_year.end()
    else:
        m = YEAR_PATTERN.search(full_reference)
        if m:
            year = m.group(0)
            year_span_end = m.end()

    # Try to capture authors before the year (prefer using precise span when parentheses found)
    authors = []
    if year and year_span_end is not None:
        # If parentheses captured, use text before opening paren; otherwise, before the year digits
        if m_paren_year:
            authors_text = full_reference[:m_paren_year.start()]
        else:
            authors_text = full_reference[:year_span_end - len(year)]
        authors_text = re.sub(r"^\s*\d+\.?\s*", "", authors_text)
        authors = split_authors(authors_text)

    # Title: often between year block and the next period. Handle (2020, July 22) patterns robustly.
    title = None
    if year and year_span_end is not None:
        # Start looking after the closing parenthesis when available
        tail = full_reference[year_span_end:]
        # Remove leading punctuation and spaces e.g., "). ", ". ", ", " etc.
        tail = re.sub(r"^[\s\)\.,;:-]+", " ", tail).strip()
        m = re.match(r"(?P<title>[^\.]+)\.", tail)
        if m:
            title = m.group('title').strip()
    if not title:
        # Fallback: take first sentence after authors/year heuristically
        parts = [p.strip() for p in re.split(r"\.\s+", full_reference) if p.strip()]
        if len(parts) > 1:
            title = parts[1]

    # Journal, volume, issue, pages/article id: heuristic after title
    journal = None
    volume = None
    issue = None
    pages = None
    article_id = None

    # Try to locate segment after the title period
    if title and title in full_reference:
        tail = full_reference.split(title, 1)[-1]
        # Remove leading punctuation and spaces
        tail = re.sub(r"^[\s\.,;:-]+", " ", tail).strip()
        # The journal is often the next token before a comma or period
        m = re.match(r"(?P<journal>[^\.,]+)", tail)
        if m:
            journal = m.group('journal').strip()
        # Volume/issue like 12(3) or 12
        m = re.search(r"(?P<vol>\d+)\s*\((?P<iss>\d+)\)", tail)
        if m:
            volume = m.group('vol')
            issue = m.group('iss')
        else:
            m = re.search(r"\bvol\.?\s*(?P<vol>\d+)|\b(?P<vol2>\d{1,4})\b", tail, re.IGNORECASE)
            if m:
                volume = m.group('vol') or m.group('vol2')
        # Pages or article id: ranges like 123-145, 123–145, or e12345
        m = re.search(r"(?P<pages>\b\d+\s*[–-]\s*\d+\b)", tail)
        if m:
            pages = m.group('pages').replace('–', '-')
        else:
            m = re.search(r"\b(e|art\.?|article)\s*[-\s]?\s*(?P<aid>[A-Za-z]?\d+)\b", tail, re.IGNORECASE)
            if m:
                article_id = m.group('aid')

    return {
        'authors': authors,
        'year': year,
        'title': title,
        'journal': journal,
        'volume': volume,
        'issue': issue,
        'pages': pages,
        'article_id': article_id,
        'url': url,
        'doi': doi,
    }


def fields_from_crossref(metadata):
    """Map Crossref message fields into our normalized structure."""
    if not metadata:
        return {}
    # Authors
    authors = []
    def given_to_initials(g: str) -> str:
        parts = [p for p in re.split(r"\s+", g.strip()) if p]
        ini = []
        for p in parts:
            sub = p.split('-')
            ini.append("-".join([f"{q[0].upper()}." for q in sub if q]))
        return " ".join(ini)
    for a in metadata.get('author', []) or []:
        family = (a.get('family') or '').strip()
        given = (a.get('given') or '').strip()
        org_name = (a.get('name') or '').strip()
        if family:
            initials = given_to_initials(given) if given else ''
            if initials:
                authors.append(f"{family}, {initials}")
            else:
                authors.append(family)
        elif org_name:
            authors.append(org_name)
    # Year
    year = None
    for key in ['published-print', 'published-online', 'issued']:
        if key in metadata and metadata[key].get('date-parts'):
            year = str(metadata[key]['date-parts'][0][0])
            break
    # Fields
    title = None
    if isinstance(metadata.get('title'), list) and metadata['title']:
        title = metadata['title'][0]
    journal = None
    if isinstance(metadata.get('container-title'), list) and metadata['container-title']:
        journal = metadata['container-title'][0]
    volume = metadata.get('volume')
    issue = metadata.get('issue')
    pages = metadata.get('page')
    article_id = metadata.get('article-number') or metadata.get('article')
    url = metadata.get('URL')
    doi = metadata.get('DOI')
    publisher = metadata.get('publisher')

    return {
        'authors': authors,
        'year': year,
        'title': title,
        'journal': journal,
        'volume': volume,
        'issue': issue,
        'pages': pages,
        'article_id': article_id,
        'url': url,
        'doi': doi,
        'publisher': publisher,
    }


def merge_fields(primary, fallback):
    """Merge two field dicts, preferring non-empty values from primary."""
    out = dict(fallback or {})
    for k, v in (primary or {}).items():
        if v not in (None, "", [], {}):
            out[k] = v
    return out


# ---------------------------
# Categorization helpers
# ---------------------------

def _domain_from_url(url: str) -> str | None:
    if not url:
        return None
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return None


def _looks_like_publisher(name: str) -> bool:
    if not name:
        return False
    n = name.lower()
    publisher_keywords = [
        'press', 'university press', 'oxford university press', 'cambridge university press',
        'elsevier', 'springer', 'wiley', 'routledge', 'sage', 'mit press', 'harvard university press',
        'palgrave', 'taylor & francis', 'crc press'
    ]
    return any(k in n for k in publisher_keywords)


def classify_category(full_reference: str, fields: dict, metadata: dict | None = None) -> str:
    """Classify a reference into a broad category.

    Categories (best-effort):
    - journal_article, conference_paper, book, book_chapter, thesis, report,
      preprint, dataset, website, blog, legal_case, news_article, standard, other
    """
    fr_l = (full_reference or "").lower()
    url = fields.get('url')
    domain = _domain_from_url(url)
    journal = (fields.get('journal') or "").lower() if fields.get('journal') else None
    publisher = (fields.get('publisher') or "").lower() if fields.get('publisher') else None
    doi = fields.get('doi') or fields.get('extracted_doi')

    # 1) Trust Crossref 'type' when present
    cr_type = (metadata or {}).get('type') if metadata else None
    if cr_type:
        mapping = {
            'journal-article': 'journal_article',
            'journal': 'journal_article',
            'proceedings-article': 'conference_paper',
            'proceedings': 'conference_paper',
            'book': 'book',
            'monograph': 'book',
            'book-chapter': 'book_chapter',
            'book-section': 'book_chapter',
            'reference-book': 'book',
            'report': 'report',
            'posted-content': 'preprint',
            'dataset': 'dataset',
            'dissertation': 'thesis',
            'thesis': 'thesis',
            'standard': 'standard',
            'reference-entry': 'reference_entry',
        }
        if cr_type in mapping:
            return mapping[cr_type]

    # 2) Legal cases: check early so weak 'journal' doesn't override
    # Strong case name pattern: Party v. Party
    if re.search(r"\b[A-Z][\w'’\-]+\s+v\.?\s+[A-Z][\w'’\-]+\b", full_reference):
        return 'legal_case'
    # Reporter citation patterns (e.g., 549 U.S. 497, 410 F.3d 123, 42 S. Ct. 13)
    if re.search(r"\b\d+\s+(U\.S\.|S\.\s?Ct\.|L\.\s?Ed\.?\s?\d*|F\.\s?\d?d|F\.\s?Supp\.?\s?\d*)\s+\d+\b", full_reference):
        return 'legal_case'
    # Known legal domains
    if domain and any(d in domain for d in ['oyez.org','supremecourt.gov','law.cornell.edu','casetext.com','scholar.google.com']):
        return 'legal_case'

    # 3) Preprint/dataset early
    if url and ("arxiv.org" in url.lower() or re.search(r"\b(preprint)\b", fr_l)):
        return 'preprint'
    if url and any(d in url.lower() for d in ["zenodo.org", "figshare.com", "datadryad.org", "dx.doi.org/10.5061", "doi.org/10.5281/zenodo"]):
        return 'dataset'

    # Thesis/dissertation
    if re.search(r"\b(thesis|dissertation)\b", fr_l):
        return 'thesis'

    # Book chapter cues: patterns with "In ... (Eds.)" or explicit 'chapter'
    if re.search(r"\b(in)\s+[^\.]+\b(ed\.?s?\.|editors?|eds\.?)+\b", fr_l) or re.search(r"\bchapter\b", fr_l):
        return 'book_chapter'

    # Book cues: publisher-like tokens and no strong journal signals
    journal_looks_like_publisher = bool(journal and _looks_like_publisher(journal))
    if (journal_looks_like_publisher or _looks_like_publisher(fr_l) or publisher) and not (fields.get('volume') or fields.get('issue') or fields.get('pages') or doi):
        return 'book'

    # Reports and white papers
    if re.search(r"\b(technical report|working paper|white paper|report)\b", fr_l):
        return 'report'

    # News articles
    if domain and any(nd in domain for nd in [
        'nytimes.com','washingtonpost.com','theguardian.com','bbc.co.uk','bbc.com','cnn.com','reuters.com','apnews.com','bloomberg.com'
    ]):
        return 'news_article'

    # Website/blog distinction (prefer over weak journal if no strong journal cues)
    has_strong_journal_cue = bool(doi) or bool(fields.get('volume') or fields.get('issue') or fields.get('pages'))
    if url and not has_strong_journal_cue:
        if domain and ("blog" in domain or any(b in domain for b in [
            'medium.com','substack.com','wordpress.com','blogspot.','dev.to'
        ]) or "/blog" in url.lower()):
            return 'blog'
        # Government/NGO sites (optional granularity)
        if domain and (domain.endswith('.gov') or domain.endswith('.gov.uk') or any(g in domain for g in ['who.int','un.org','epa.gov','europa.eu'])):
            return 'website'
        return 'website'

    # 4) Conference-like containers
    if journal and re.search(r"\b(proc(?:eedings)?|conference|symposium|workshop)\b", journal):
        return 'conference_paper'

    # 5) Journal article if strong cues and container not a publisher
    if journal and not journal_looks_like_publisher and (has_strong_journal_cue or len(journal) > 3):
        return 'journal_article'

    # Conference cues in free text
    if re.search(r"\b(proc(?:eedings)?|conference|symposium|workshop)\b", fr_l):
        return 'conference_paper'

    return 'other'


def derive_missing_json_path(output_file):
    base, ext = os.path.splitext(output_file)
    if ext:
        return f"{base}_missing_core.json"
    return f"{output_file}.missing_core.json"


def derive_duplicates_json_path(output_file):
    base, ext = os.path.splitext(output_file)
    if ext:
        return f"{base}_duplicates.json"
    return f"{output_file}.duplicates.json"


def parse_citations(input_file, output_file, parse_only=False, emit_missing_json=False, dedupe=True, emit_duplicates_json=False):
    parsed_references = []
    dedupe_map = {}  # key -> index of kept record
    duplicates_groups = {}  # key -> {'key': key, 'kept': rec, 'duplicates': [rec,...]}
    references_without_doi = []
    missing_core_records = []  # records missing authors or year

    def handle_record(rec: dict):
        # Compute de-dup key based on lead author surname and title
        key = None
        if dedupe:
            la = _lead_author_key(rec.get('authors'))
            tt = _normalize_title_for_key(rec.get('title'))
            if la and tt:
                key = f"{la}|{tt}"

        if dedupe and key:
            if key in dedupe_map:
                # Add to duplicates group
                if key not in duplicates_groups:
                    kept = parsed_references[dedupe_map[key]]
                    duplicates_groups[key] = {
                        'key': key,
                        'kept': kept,
                        'duplicates': [],
                    }
                duplicates_groups[key]['duplicates'].append(rec)
                return  # Do not append duplicate to main list
            else:
                dedupe_map[key] = len(parsed_references)

        parsed_references.append(rec)
        if not rec.get('authors') or not rec.get('year'):
            missing_core_records.append(rec)

    with open(input_file, 'r', encoding='utf-8') as f:
        for line in f:
            full_reference = line.strip()
            if not full_reference:
                continue

            # Heuristic parse first
            heuristic = parse_reference_heuristic(full_reference)
            doi = heuristic.get('doi')
            metadata = None

            if parse_only:
                # Add category based on heuristic fields only
                temp_fields = dict(heuristic)
                temp_fields['full_reference'] = full_reference
                category = classify_category(full_reference, temp_fields, None)
                record = {
                    'full_reference': full_reference,
                    'source': 'heuristic',
                    **heuristic,
                    'category': category,
                    'metadata': None,
                }
                handle_record(record)
                continue

            found_doi_and_validated = False

            if doi:
                metadata = query_crossref_api(doi, full_reference)
                if metadata:
                    found_doi_and_validated = True

            if not found_doi_and_validated:
                print(f"Attempting full-text search for: {full_reference[:50]}...")
                found_doi = search_doi_via_full_text(full_reference)
                if found_doi:
                    # If full-text search found a DOI, query its metadata to store it
                    # No need for retries here, validation already done in search_doi_via_full_text
                    metadata = query_crossref_api(found_doi, full_reference, retries=1)
                    if metadata:
                        doi = found_doi # Assign the found DOI
                        found_doi_and_validated = True

            # Build normalized record, prefer Crossref fields when available
            crossref_fields = fields_from_crossref(metadata) if metadata else {}
            combined = merge_fields(crossref_fields, heuristic)
            # If Crossref found a different DOI, prefer it
            if metadata and metadata.get('DOI'):
                combined['doi'] = metadata.get('DOI')
            # Ensure URL present from Crossref if available
            if metadata and metadata.get('URL'):
                combined['url'] = metadata.get('URL')

            # Compute category on the merged fields (prefer Crossref when available)
            category = classify_category(full_reference, combined, metadata)
            record = {
                'full_reference': full_reference,
                'source': 'crossref' if metadata else 'heuristic',
                **combined,
                'category': category,
                'extracted_doi': doi,
                'metadata': metadata,
            }

            handle_record(record)

            if not found_doi_and_validated:
                references_without_doi.append(full_reference)

    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(parsed_references, f, indent=4)

    # Write output JSON
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(parsed_references, f, indent=4, ensure_ascii=False)

    # Optionally write missing-core JSON
    if emit_missing_json and missing_core_records:
        missing_json_path = derive_missing_json_path(output_file)
        with open(missing_json_path, 'w', encoding='utf-8') as mf:
            json.dump(missing_core_records, mf, indent=4, ensure_ascii=False)

    # Optionally write duplicates JSON
    if emit_duplicates_json and duplicates_groups:
        duplicates_json_path = derive_duplicates_json_path(output_file)
        # Convert dict to list for stability
        dup_list = []
        for k, grp in duplicates_groups.items():
            dup_list.append(grp)
        with open(duplicates_json_path, 'w', encoding='utf-8') as df:
            json.dump(dup_list, df, indent=4, ensure_ascii=False)

    if not parse_only:
        if references_without_doi:
            print("\n--- References without a validated DOI after all attempts ---")
            for ref in references_without_doi:
                print(f"- {ref}")
            print("------------------------------------------------------------")
        else:
            print("\nAll references successfully processed with a validated DOI.")

def extract_doi(reference_string):
    # Regex to find common DOI patterns
    # This pattern looks for 'doi:' followed by the DOI, or just the DOI itself
    # It's designed to be broad but might need refinement based on actual data
    doi_match = re.search(r'(?:doi:)?\s*(10.\d{4,9}/[-._;()/:a-zA-Z0-9]+)', reference_string, re.IGNORECASE)
    if doi_match:
        return doi_match.group(1).strip()
    return None

def query_crossref_api(doi, full_reference, retries=3):
    base_url = "https://api.crossref.org/v1/works/"
    current_doi = doi

    for i in range(retries):
        try:
            url = base_url + current_doi
            print(f"Attempting to query CrossRef for DOI: {current_doi} (Attempt {i+1}/{retries})")
            response = requests.get(url, timeout=10) # Using requests for direct API call
            response.raise_for_status()  # Raise an exception for HTTP errors
            data = response.json()

            if data and data.get('status') == 'ok' and 'message' in data:
                metadata = data['message']
                if validate_metadata(metadata, full_reference):
                    print(f"Successfully retrieved and validated metadata for DOI: {current_doi}")
                    return metadata
                else:
                    print(f"Metadata validation failed for DOI: {current_doi}. Retrying with truncated DOI if possible.")
            else:
                print(f"CrossRef API returned an unexpected status or no message for DOI: {current_doi}. Retrying with truncated DOI if possible.")

        except requests.exceptions.RequestException as e:
            print(f"Request failed for DOI {current_doi}: {e}")

        # If validation fails or request fails, try truncating the DOI
        if '/' in current_doi:
            current_doi = current_doi.rsplit('/', 1)[0] # Remove content after last slash
            print(f"Truncating DOI to: {current_doi}")
        else:
            print(f"Cannot truncate DOI further: {current_doi}. Aborting retries.")
            break # No more slashes to truncate

    print(f"Failed to retrieve valid metadata for DOI: {doi} after {retries} attempts.")
    return None

def search_doi_via_full_text(full_reference, retries=1):
    search_url = "https://api.crossref.org/v1/works"
    params = {"query.bibliographic": full_reference, "rows": 1}

    for i in range(retries):
        try:
            print(f"Attempting full-text search for reference: '{full_reference[:50]}...' (Attempt {i+1}/{retries})")
            response = requests.get(search_url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()

            if data and data.get('status') == 'ok' and 'message' in data and 'items' in data['message'] and data['message']['items']:
                item = data['message']['items'][0] # Take the first result
                found_doi = item.get('DOI')
                if found_doi:
                    print(f"Found potential DOI via full-text search: {found_doi}")
                    # Validate this found DOI against the original reference
                    if validate_metadata(item, full_reference):
                        print(f"Validated DOI from full-text search: {found_doi}")
                        return found_doi
                    else:
                        print(f"Validation failed for DOI {found_doi} from full-text search.")
                else:
                    print("No DOI found in full-text search result.")
            else:
                print("Full-text search returned no relevant items.")

        except requests.exceptions.RequestException as e:
            print(f"Full-text search request failed: {e}")
        except Exception as e:
            print(f"An unexpected error occurred during full-text search: {e}")

    print(f"Full-text search failed to find a valid DOI for reference: '{full_reference[:50]}...' ")
    return None

def validate_metadata(metadata, full_reference):
    # Check year
    published_year = None
    if 'published-print' in metadata and 'date-parts' in metadata['published-print'] and metadata['published-print']['date-parts']:
        published_year = str(metadata['published-print']['date-parts'][0][0])
    elif 'published-online' in metadata and 'date-parts' in metadata['published-online'] and metadata['published-online']['date-parts']:
        published_year = str(metadata['published-online']['date-parts'][0][0])

    year_in_reference = re.search(r'\b(19|20)\d{2}\b', full_reference)

    year_match = False
    if published_year and year_in_reference:
        if published_year == year_in_reference.group(0):
            year_match = True
        else:
            print(f"Year mismatch: API year {published_year}, Reference year {year_in_reference.group(0)}")
    elif published_year and not year_in_reference:
        print(f"API returned year {published_year} but no year found in reference.")
    elif not published_year and year_in_reference:
        print(f"Reference has year {year_in_reference.group(0)} but no year found in API metadata.")
    else:
        print("No year found in either API metadata or reference.")

    # Check first author's last name
    author_match = False
    if 'author' in metadata and metadata['author']:
        first_author_surname = metadata['author'][0].get('family')
        if first_author_surname:
            normalized_api_surname = normalize_string(first_author_surname)
            normalized_full_reference = normalize_string(full_reference)

            if normalized_api_surname and normalized_api_surname in normalized_full_reference:
                author_match = True
            else:
                print(f"Author mismatch: Normalized API author surname '{normalized_api_surname}' not found in normalized reference.")
        else:
            print("First author surname not found in API metadata.")
    else:
        print("No author information in API metadata.")

    return year_match and author_match

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Parse references; enable Crossref lookups with --with-crossref.')
    parser.add_argument('input_file', type=str, help='Path to the input text file with one reference per line.')
    parser.add_argument('output_file', type=str, help='Path to the output JSON file.')
    parser.add_argument('--with-crossref', '--crossref', dest='with_crossref', action='store_true',
                        help='Enable Crossref lookups and validation (default is parse-only, no network).')
    parser.add_argument('--emit-missing-json', dest='emit_missing_json', action='store_true',
                        help='Also save a JSON file containing records missing authors or year.')
    parser.add_argument('--no-dedupe', dest='no_dedupe', action='store_true',
                        help='Disable duplicate reference removal based on lead author surname + title.')
    parser.add_argument('--emit-duplicates-json', dest='emit_duplicates_json', action='store_true',
                        help='Also save a JSON file listing groups of duplicate references that were removed.')
    args = parser.parse_args()

    parse_citations(
        args.input_file,
        args.output_file,
        parse_only=(not args.with_crossref),
        emit_missing_json=args.emit_missing_json,
        dedupe=(not args.no_dedupe),
        emit_duplicates_json=args.emit_duplicates_json,
    )
