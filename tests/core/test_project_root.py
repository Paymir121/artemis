from core.project_root import resolve_project_root


def test_absolute_path_passes_through(tmp_path):
    root = tmp_path / "dsinvent"
    root.mkdir()
    got = resolve_project_root(str(root))
    assert got == root.resolve()


def test_bare_name_matches_sibling_of_default_root(tmp_path):
    artemis = tmp_path / "artemis"
    artemis.mkdir()
    sibling = tmp_path / "dsinvent"
    sibling.mkdir()
    got = resolve_project_root("dsinvent", default_root=artemis)
    assert got == sibling.resolve()


def test_known_session_root_wins_over_sibling(tmp_path):
    artemis = tmp_path / "artemis"
    artemis.mkdir()
    sibling = tmp_path / "dsinvent"
    sibling.mkdir()
    known = tmp_path / "other" / "dsinvent"
    known.mkdir(parents=True)
    got = resolve_project_root(
        "dsinvent",
        default_root=artemis,
        extra_roots=[str(known)],
    )
    assert got == known.resolve()


def test_bare_name_matches_known_session_root(tmp_path):
    target = tmp_path / "other" / "dsinvent"
    target.mkdir(parents=True)
    got = resolve_project_root(
        "dsinvent",
        extra_roots=[str(target)],
    )
    assert got == target.resolve()


def test_fingerprint_picks_the_matching_clone(tmp_path):
    a = tmp_path / "a" / "dsinvent"
    b = tmp_path / "b" / "dsinvent"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    (a / "CLAUDE.md").write_text("a", encoding="utf-8")
    (b / "README.md").write_text("b", encoding="utf-8")
    got = resolve_project_root(
        "dsinvent",
        extra_roots=[str(a), str(b)],
        files=["CLAUDE.md"],
    )
    assert got == a.resolve()


def test_missing_bare_name_resolves_relative_to_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    got = resolve_project_root("no-such-repo")
    assert got == (tmp_path / "no-such-repo").resolve()
    assert not got.exists()
