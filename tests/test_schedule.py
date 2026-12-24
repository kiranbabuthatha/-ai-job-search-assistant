"""How often the app runs. Nothing is installed here."""
import pytest

from jobagent import config, schedule


def test_a_number_is_spread_over_the_day():
    assert schedule.spread(3) == ["08:00", "13:00", "18:00"] and schedule.spread(1) == ["08:00"] and schedule.spread(0) == []
    assert schedule.spread(4) == ["08:00", "11:20", "14:40", "18:00"]
    assert len(set(schedule.spread(24))) == 24


def test_times_you_choose():
    assert schedule.parse(["18:30,", "7:05"]) == ["07:05", "18:30"] and schedule.parse(["2"]) == ["08:00", "18:00"]
    for bad in (["25:00"], ["8"  "h"], ["-1"], ["30"]):
        with pytest.raises(ValueError):
            schedule.parse(bad)


def test_jobs_and_cron_lines():
    cfg = {"schedule": {"times": ["08:00", "18:30"], "links_every_minutes": 15}}
    jobs = schedule.jobs(cfg)
    assert jobs["runs"]["StartCalendarInterval"] == [{"Hour": 8, "Minute": 0}, {"Hour": 18, "Minute": 30}] and jobs["links"]["StartInterval"] == 900
    assert jobs["runs"]["ProgramArguments"][-1] == "--scheduled" and "--links" not in jobs["runs"]["ProgramArguments"]
    lines = schedule.cron_lines(cfg)
    assert [l.split(" cd ")[0] for l in lines] == ["0 8 * * *", "30 18 * * *", "*/15 * * * *"]
    assert schedule.jobs({"schedule": {}}) == {} == schedule.jobs({})


def test_config_keeps_its_comments(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text('a: 1\ns:\n  times: ["08:00"]   # when\n  links_every_minutes: 15\n  id:\n')
    config.set_value("times", '["09:00"]', p)
    config.set_value("id", "abc", p)
    assert p.read_text() == 'a: 1\ns:\n  times: ["09:00"]   # when\n  links_every_minutes: 15\n  id: abc\n'
    with pytest.raises(ValueError):
        config.set_value("nothing", "1", p)


def test_env_file(tmp_path, monkeypatch):
    p = tmp_path / ".env"
    p.write_text("# c\nT_ONE='a b'\n#T_TWO=x\nT_THREE=\nT_FOUR=new\n")
    monkeypatch.setenv("T_FOUR", "old")
    monkeypatch.delenv("T_ONE", raising=False)
    config.load_env(p)
    import os
    assert os.environ.pop("T_ONE") == "a b" and "T_TWO" not in os.environ and "T_THREE" not in os.environ and os.environ["T_FOUR"] == "old"
