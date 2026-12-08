import re

ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}
STOP = {"the", "and", "of", "to", "in", "for", "a", "an", "on", "with", "by", "is", "are", "what",
        "which", "give", "me", "my", "all", "files", "file", "find", "show", "need", "i", "do",
        "have", "about", "from", "that", "this", "it", "be", "or", "as", "at", "where", "get"}


def name_tokens(s):
    """'Lab_ReportWcom8 (1).pdf' -> ['lab', 'report', 'wcom', '8', '1', 'pdf']"""
    return [t.lower() for t in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", s)]


def squash(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def words(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).split()


def to_int(v):
    if v is None:
        return None
    v = str(v).strip().lower()
    if v.isdigit():
        return int(v)
    return ROMAN.get(v)


UNIT_RE = re.compile(r"(?i)(?:unit|module)s?[\s_\-.:–—]*([ivx]+|\d{1,2})(?![a-z0-9])"
                     r"(?:\s*(?:-|_|&|,|and|to|–)\s*([ivx]+|\d{1,2})(?![a-z0-9]))?")


def units_in(s):
    """Return list of unit numbers mentioned (handles 'Unit 1-2', 'Units_I_II', 'unit5')."""
    out = []
    for m in UNIT_RE.finditer(s):
        a, b = to_int(m.group(1)), to_int(m.group(2))
        if a:
            out.append(a)
        if a and b and b > a and b - a <= 5:
            out.extend(range(a + 1, b + 1))
    seen = []
    for u in out:
        if u not in seen:
            seen.append(u)
    return seen


def norm_stem(name):
    """Normalise a file name so copies/versions group together."""
    stem = name.rsplit(".", 1)[0].lower()
    stem = re.sub(r"(\s*\(\d+\))+$", "", stem)
    stem = re.sub(r"(\s*\(\d+\))+", "", stem)
    stem = re.sub(r"[\s_\-]*(copy|final|latest|updated|revised|v\d+)$", "", stem)
    return squash(stem)
