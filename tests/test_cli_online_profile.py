"""equanta profile while this Mac is connected to the online portfolio: it goes to the site, never the local file."""

from test_cli_online import connected, run


def test_online_profile_sets_shows_and_clears_the_cash_on_the_site(tmp_path, capsys):
    world, _, services, _ = connected(tmp_path)
    capsys.readouterr()

    def go(*argv):
        code = run(tmp_path, "profile", *argv, services=services)
        return code, capsys.readouterr()

    code, out = go()
    assert code == 0 and out.out.strip() == "No cash set."
    code, out = go("--cash", "150,000")
    assert code == 0 and "$150,000" in out.out
    assert world.store.doc["profile"] == {"cash": 150_000}
    code, out = go()
    assert code == 0 and "Cash you can put in: $150,000." in out.out
    code, out = go("--cash", "$150k")
    assert code == 2 and "cash" in out.err and world.store.doc["profile"] == {"cash": 150_000}
    code, out = go("--clear")
    assert code == 0 and "profile" not in world.store.doc
    assert not (tmp_path / "mac" / "portfolio.json").exists()
