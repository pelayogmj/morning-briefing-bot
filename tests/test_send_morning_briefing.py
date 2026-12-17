import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from send_morning_briefing import (
    add_informal_travel,
    build_briefing_prompt,
    build_weather_block,
    load_style_rules,
    parse_travel_answer,
    safe_error,
    strip_frontmatter,
)


def test_strip_frontmatter_removes_yaml_block():
    text = "---\nname: x\ndescription: y\n---\n\n# Title\nBody"
    assert strip_frontmatter(text) == "# Title\nBody"


def test_strip_frontmatter_leaves_plain_text_alone():
    assert strip_frontmatter("# Title\nBody") == "# Title\nBody"


def test_load_style_rules_reads_real_skill_without_frontmatter():
    rules = load_style_rules()
    assert not rules.startswith("---")
    assert "name: briefing-style" not in rules
    assert "# Briefing Style" in rules


def test_build_briefing_prompt_inlines_rules_and_data():
    prompt = build_briefing_prompt(
        "RULES-HERE", "sunny", "No events today.", "Inbox empty", "clear", "headlines"
    )
    assert "<style_rules>\nRULES-HERE\n</style_rules>" in prompt
    for piece in ("sunny", "No events today.", "Inbox empty", "clear", "headlines"):
        assert piece in prompt
    # The model must not be told to open any file -- it has no tools.
    assert "Read " not in prompt


HOME = {"name": "Zurich", "lat": 47.37, "lon": 8.54, "timezone": "Europe/Zurich"}
PARIS = {"name": "Paris", "lat": 48.86, "lon": 2.35, "timezone": "Europe/Paris"}


def test_parse_travel_answer():
    assert parse_travel_answer("ALLDAY: Paris") == ("Paris", True)
    assert parse_travel_answer("later: Paris\n") == ("Paris", False)
    assert parse_travel_answer("HOME") is None
    assert parse_travel_answer("I think you are in: Paris") is None


def test_build_weather_block_single_and_split_day():
    def line(name, lat, lon):
        return f"sunny in {name}"

    assert build_weather_block([(HOME, None)], line) == "sunny in Zurich"
    block = build_weather_block([(HOME, "until 13:50"), (PARIS, "from 16:00")], line)
    assert "- Zurich, until 13:50: sunny in Zurich" in block
    assert "- Paris, from 16:00: sunny in Paris" in block


def test_informal_travel_is_ignored_while_away():
    # Must return before any LLM or network call.
    assert add_informal_travel([(PARIS, None)], HOME, [{"summary": "x"}]) == [(PARIS, None)]


def test_safe_error_leaves_out_the_message():
    class FakeHttpError(Exception):
        status_code = 503

    assert safe_error(FakeHttpError("?timeZone=Asia/Tokyo")) == "FakeHttpError, HTTP 503"
    assert safe_error(ValueError("Asia/Tokyo")) == "ValueError"
