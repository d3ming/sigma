"""`sigma doctor`: what a fresh clone is missing, and whether that stops the agent."""
import pytest

from sigma.cli import main


def test_doctor_exits_nonzero_only_when_a_check_fails(monkeypatch):
    """README: `sigma doctor` names what is missing and exits 1; a warning alone is not a failure."""
    from sigma import doctor

    monkeypatch.setattr(doctor, "CHECKS", [("a", lambda: ("ok", "fine")), ("b", lambda: ("warn", "meh"))])
    main(["doctor"])
    monkeypatch.setattr(doctor, "CHECKS", [("a", lambda: ("ok", "fine")), ("c", lambda: (_ for _ in ()).throw(RuntimeError("boom")))])
    with pytest.raises(SystemExit) as e:
        main(["doctor"])
    assert e.value.code == 1


def test_doctor_warns_until_the_pre_push_hook_is_set_up(monkeypatch, tmp_path):
    """AGENTS.md (run scripts/setup.sh once per clone): `sigma doctor` is where an agent on a fresh clone finds out it has not."""
    import subprocess

    from sigma import doctor

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(doctor, "ROOT", tmp_path)
    assert doctor.check_hooks()[0] == "warn"
    subprocess.run(["git", "config", "--local", "core.hooksPath", ".githooks"], cwd=tmp_path, check=True)
    assert doctor.check_hooks()[0] == "ok"


def test_doctor_checks_the_configured_data_root(monkeypatch, tmp_path):
    from sigma import doctor

    monkeypatch.setenv("SIGMA_DATA_ROOT", str(tmp_path / "private-data"))
    assert doctor.check_data_dir()[0] == "ok"
    assert (tmp_path / "private-data").is_dir()
