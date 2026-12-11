import pytest

from atlas import preflight


def mk(tmp_path, name, content=b"hello"):
    p = tmp_path / name
    p.write_bytes(content)
    return str(p)


def test_private_key_with_innocent_name_is_protected(tmp_path):
    p = mk(tmp_path, "notes.txt", b"-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXk\n")
    assert preflight.check(p, "notes.txt") == "protected"


def test_pgp_private_block_protected(tmp_path):
    p = mk(tmp_path, "a.asc", b"-----BEGIN PGP PRIVATE KEY BLOCK-----\n")
    assert preflight.check(p, "a.asc") == "protected"


@pytest.mark.parametrize("name", ["token_ring_notes.pdf", "Disaster recovery plan.pdf", "Keynote tips.pdf",
                                  "Secretary report.docx", "Tokenization in NLP.pdf"])
def test_ordinary_names_not_protected(tmp_path, name):
    assert preflight.check(mk(tmp_path, name), name) is None


@pytest.mark.parametrize("name", [".env", ".env.production", "vault.kdbx", "id_rsa", "server.pem", "api_key.txt",
                                  "github token.txt", "recovery codes.txt", "client_secret.json", "rzp_key.txt",
                                  "passwords.xlsx", "release.keystore", "vpn.ovpn"])
def test_secret_names_protected(tmp_path, name):
    assert preflight.check(mk(tmp_path, name), name) == "protected"


@pytest.mark.parametrize("name", ["setup.exe.crdownload", "movie.mkv.part", "x.tmp", "a.zip.download"])
def test_incomplete(tmp_path, name):
    assert preflight.check(mk(tmp_path, name), name) == "incomplete"


def test_unreadable_file_returns_none_not_crash(tmp_path):
    assert preflight.check(str(tmp_path / "missing.txt"), "missing.txt") is None
