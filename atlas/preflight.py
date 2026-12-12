"""Checks made before a file is read: credentials (by name or by unmistakable content) and unfinished downloads.

Protected files are listed by name only: no text, embeddings, captions or model calls.
"""
import re

INCOMPLETE_EXT = (".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload")
SECRET_EXT = (".kdbx", ".keystore", ".jks", ".pem", ".key", ".pfx", ".p12", ".ovpn")
_W = r"(?:^|[^a-z0-9])"          # word start (names use _ - . and spaces as separators)
_E = r"(?:$|[^a-z0-9])"          # word end
SECRET_NAME = re.compile(
    r"(?i)(^\.env(\.|$)|^id_(rsa|dsa|ecdsa|ed25519)" +
    rf"|{_W}(api|access|auth|bearer|github|refresh)[-_ ]?(key|token)s?{_E}" +
    r"|^tokens?(\.[a-z]+)?$" +
    rf"|{_W}(client[-_ ]?)?secrets?(\.json|{_E})|{_W}secret[-_ ]?key" +
    rf"|{_W}credentials?{_E}" +
    rf"|{_W}(recovery|backup)[-_ ]?(codes?|keys?){_E}" +
    rf"|{_W}pass(words?|wd){_E}" +
    rf"|{_W}(private|ssh|rzp)[-_ ]?keys?{_E}|{_W}keys?\.(txt|json|csv)$|{_W}rzp{_E})")
SECRET_CONTENT = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|-----BEGIN PGP PRIVATE KEY BLOCK-----")


_private = [None]


def set_private_words(words):
    """Extra words (from Settings) that mark a file name as private, matched as whole words."""
    words = [re.escape(w.strip()) for w in words if w and w.strip()]
    _private[0] = re.compile(rf"(?i){_W}({'|'.join(words)}){_E}") if words else None


def check(path, name, deep=False):
    """'protected', 'incomplete' or None. Reads the first 4 KB of the file, or the first 2 MB when deep (used
    before extracting text, so a key pasted further down a notes file is still caught)."""
    low = name.lower()
    if low.endswith(INCOMPLETE_EXT):
        return "incomplete"
    if low.endswith(SECRET_EXT) or SECRET_NAME.search(name) or (_private[0] and _private[0].search(name)):
        return "protected"
    try:
        with open(path, "rb") as f:
            head = f.read(2_000_000 if deep else 4096)
    except OSError:
        return None
    if SECRET_CONTENT.search(head):
        return "protected"
    return None
