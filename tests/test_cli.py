from typer.testing import CliRunner

from skillos.cli import app

runner = CliRunner()


def test_cli_happy_path(tmp_path):
    assert runner.invoke(app, ["init"]).exit_code == 0
    out = runner.invoke(app, ["list"]).output
    assert "code-review" in out
    res = runner.invoke(app, ["search", "slow sql query", "-k", "2", "--json"])
    assert res.exit_code == 0 and "sql-optimization" in res.output

    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def add(a, b):\n    return a - b\n")
    res = runner.invoke(app, ["run", "code-review", "--input", str(src), "--provider", "mock"])
    assert res.exit_code == 0, res.output
    assert "Review Report" in res.output

    res = runner.invoke(app, ["plan", "find coupling problems in the architecture", "--json"])
    assert res.exit_code == 0 and '"steps"' in res.output

    res = runner.invoke(app, ["compose", "code-review", "test-generation", "--input", str(src), "--provider", "mock"])
    assert res.exit_code == 0, res.output
    assert "test-generation" in runner.invoke(app, ["traces"]).output
    assert runner.invoke(app, ["eval", "--mode", "keyword"]).exit_code == 0


def test_run_reports_missing_input():
    runner.invoke(app, ["init"])
    res = runner.invoke(app, ["run", "debugging-assistant", "--provider", "mock"])
    assert res.exit_code == 1 and "error_description" in res.output
