from pytest_bdd import given, scenarios, then, when

from mcp_lab.provider import Polza

scenarios("settings.feature")


@given("the original, weekly and daily dotenv files", target_fixture="week")
def week(tmp_path, monkeypatch):
    for folder, value in (("W1/D1", "original"), ("W4", "weekly"), ("W4/D1", "daily")):
        directory = tmp_path / folder
        directory.mkdir(parents=True, exist_ok=True)
        (directory / ".env").write_text(f"POLZA_API_KEY={value}\n")
    monkeypatch.delenv("POLZA_API_KEY", raising=False)
    monkeypatch.setenv("CHALLENGE_ENV_REPO", str(tmp_path))
    monkeypatch.setenv("CHALLENGE_WEEK", str(tmp_path / "W4"))
    return tmp_path / "W4"


@when("two daily projects load their settings", target_fixture="clients")
def clients():
    return Polza(None, day=16), Polza(None, day=17)


@then("each uses the applicable key and the same budget")
def verify(week, clients):
    first, second = clients
    assert first.key == "daily"
    assert second.key == "weekly"
    assert first.budget.path == second.budget.path == week / ".lab/budget.sqlite3"
