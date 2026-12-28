import copy
import json

import pytest

from sigma import guide as guide_mod
from sigma import published


def test_stated_rule_publication_stops_on_a_tip_a_reader_could_not_trust_or_carry_out(tmp_path):
    """The owner's list of what must stop the build: a missing action or example, our own example on sleep, feeding, health or
    safety, a changed quote, a dead reference, and a tip no summary points to."""
    run, public, guides = tmp_path / "runs" / "day", tmp_path / "published" / "day", tmp_path / "guides"
    for folder in (run, public, guides):
        folder.mkdir(parents=True)
    (run / "talk.md").write_text("## Transcript\n[0:00:00] Guest: Hand over the red cup and tell them the game is done.\n[0:01:00] Guest: Goodbye.\n")
    row = {"episode_id": "rss:talk", "file": "talk.md", "title": "Talk", "source": "Example show", "has_transcript": True}
    (run / "manifest.json").write_text(json.dumps({"kind": "custom", "episodes": [row]}))
    (public / "episodes.json").write_text(json.dumps([{"episode_id": "rss:talk", "title": "Talk"}]))
    (tmp_path / "entities.json").write_text(json.dumps({"topic_names": {"games": "Games"}, "topic_groups": [
        {"id": "games", "name": "Games", "topics": ["games"], "rated": False}]}))
    tip = {"id": "end-it", "updated": "2026-01-01", "title": "End the game with a cup", "do": ["Offer a cup.", "Say “the game is done.”"],
           "sources": [{"speaker": "Ann Example", "episode_id": "rss:talk", "spans": [[0, 50]]}], "our_example": "Put the board away together."}
    good = {"version": 1, "guests": {"Ann Example": "a coach"}, "tips": [tip], "problems": [
        {"id": "ending", "name": "Ending a game", "groups": [{"when": "Right now", "steps": [{"do": "Offer a cup.", "tips": ["end-it"]}]}]}]}

    def publish(change):
        guide = copy.deepcopy(good)
        change(guide, guide["tips"][0])
        (guides / "games.json").write_text(json.dumps(guide))
        published.validate_publication_inputs(tmp_path / "published", tmp_path / "runs")

    publish(lambda guide, tip: None)
    for change, fault in (
        (lambda guide, tip: tip.pop("do"), "'do' is a required property"),
        (lambda guide, tip: tip.pop("our_example"), "tips/0"),
        (lambda guide, tip: tip.update(our_example="Read a story at bedtime."), "bedtime"),
        (lambda guide, tip: tip.update(do=["Say “the game is over.”"]), "the game is over"),
        (lambda guide, tip: guide["problems"][0]["groups"][0]["steps"][0].update(tips=["gone"]), "no tip called gone"),
        (lambda guide, tip: tip["sources"][0].update(episode_id="rss:gone"), "rss:gone is not a published episode"),
        (lambda guide, tip: guide["tips"].append({**tip, "id": "unused"}), "tip unused: no step points to it"),
    ):
        with pytest.raises(ValueError) as refused:
            publish(change)
        assert fault in str(refused.value)


def _extended_guide(tmp_path):
    run, public, guides = tmp_path / "runs" / "day", tmp_path / "published" / "day", tmp_path / "guides"
    for folder in (run, public, guides):
        folder.mkdir(parents=True)
    (run / "talk.md").write_text("## Transcript\n[0:00:00] Guest: Hand over the red cup and tell them the game is done.\n[0:01:00] Guest: Goodbye.\n")
    row = {"episode_id": "rss:talk", "file": "talk.md", "title": "Talk", "source": "Example show", "has_transcript": True}
    (run / "manifest.json").write_text(json.dumps({"kind": "custom", "episodes": [row]}))
    (public / "episodes.json").write_text(json.dumps([{"episode_id": "rss:talk", "title": "Talk"}]))
    (tmp_path / "entities.json").write_text(json.dumps({"topic_names": {"games": "Games"}, "topic_groups": [
        {"id": "games", "name": "Games", "topics": ["games"], "rated": False}]}))
    tip = {"id": "end-it", "updated": "2026-01-01", "title": "End the game with a cup", "do": ["Offer a cup.", "Say “the game is done.”"],
           "if_not": "Set the cup down, then say “the game is done.”",
           "sources": [{"speaker": "Ann Example", "episode_id": "rss:talk", "spans": [[0, 50]]}], "our_example": "Put the board away together."}
    good = {"version": 1, "guests": {"Ann Example": "a coach"}, "tips": [tip], "problems": [
        {"id": "ending", "name": "Ending a game", "groups": [{"when": "Right now", "steps": [
            {"do": "Offer a cup.", "if_not": "Put the cup down and say “the game is done.”",
             "if_that_fails": "Wait a minute, then offer it once more.", "tips": ["end-it"]}]}]}],
        "agent_guide": {"how_to_use": ["Start with the short steps."], "when_to_call_doctor": ["Call a doctor for breathing trouble."],
                        "red_flags": ["Trouble breathing."]},
        "when_to_call_doctor": "Call promptly for dehydration.",
        "disagreements": [{"topic": "Time outs", "summary": "Schools differ on stepping out.", "sides": [
            {"school": "Gentle", "authors": "Ann Example", "position": "Stay close.",
             "evidence_episode_id": "rss:talk", "evidence_timestamp": 10},
            {"school": "Firm", "authors": ["Bo Example"], "position": "Step out briefly.", "source_url": "https://example.com/firm",
             "source_label": "Publisher"}]}],
        "references": [{"title": "Calm Homes", "authors": "Ann Example", "school": "Gentle", "use_for": "Ending a game",
                        "url": "https://example.com/calm", "age_range": "1 to 4", "episode_ids": ["rss:talk"],
                        "problem_ids": ["ending"], "tier": "core"}],
        "books": [{"title": "Firm Boundaries", "authors": ["Bo Example"], "school": "Firm", "use_for": "Boundaries",
                   "url": "https://example.com/firm-book", "tier": "second_shelf"}]}
    return guides, good


def test_stated_rule_publication_stops_on_an_ungrounded_disagreement_side_or_reference(tmp_path):
    """Owner's grounding rule for the new fields: a disagreement side cites an episode second or a source link, and a
    reference links out over http(s) to published episodes; a fallback quote still has to be the guest's exact words."""
    guides, good = _extended_guide(tmp_path)

    def publish(change):
        changed = copy.deepcopy(good)
        change(changed)
        (guides / "games.json").write_text(json.dumps(changed))
        published.validate_publication_inputs(tmp_path / "published", tmp_path / "runs")

    publish(lambda g: None)
    for change, fault in (
        (lambda g: g["disagreements"][0]["sides"][0].pop("evidence_timestamp"), "has no timestamp"),
        (lambda g: (g["disagreements"][0]["sides"][0].pop("evidence_episode_id"), g["disagreements"][0]["sides"][0].pop("evidence_timestamp")),
         "cites no episode and timestamp and no source_url"),
        (lambda g: g["disagreements"][0]["sides"][0].update(evidence_episode_id="rss:gone"), "rss:gone is not a published episode"),
        (lambda g: g["disagreements"][0]["sides"][0].update(evidence_timestamp=99999), "outside the transcript"),
        (lambda g: g["references"][0].update(url="javascript:alert(1)"), "references/0/url"),
        (lambda g: g["references"][0].update(episode_ids=["rss:gone"]), "rss:gone is not a published episode"),
        (lambda g: g["references"][0].update(tier="bogus"), "references/0/tier"),
        (lambda g: g["references"][0].update(problem_ids=["gone-problem"]), "no problem called gone-problem"),
        (lambda g: g["books"][0].update(url="ftp://example.com/book"), "books/0/url"),
        (lambda g: g["problems"][0]["groups"][0]["steps"][0].update(if_not="Say “the game is over.”"), "the game is over"),
    ):
        with pytest.raises(ValueError) as refused:
            publish(change)
        assert fault in str(refused.value), fault


def test_guide_schema_accepts_the_aliases_and_a_guide_without_the_new_fields():
    """Backwards compatibility stated for the schema: the old shape still validates, `books`, `if_that_fails` and a
    top-level `when_to_call_doctor` are the same fields under their other names, and an unknown key is refused."""
    import jsonschema

    validator = jsonschema.Draft202012Validator(json.loads(guide_mod.SCHEMA.read_text()))
    minimal = {"version": 1, "guests": {"Ann Example": "a coach"},
               "tips": [{"id": "end-it", "updated": "2026-01-01", "title": "End it", "do": ["Offer a cup."],
                         "sources": [{"speaker": "Ann Example", "episode_id": "rss:talk", "spans": [[0, 50]]}],
                         "our_example": "Put the board away."}],
               "problems": [{"id": "ending", "name": "Ending", "groups": [{"when": "Now", "steps": [{"do": "Offer a cup.", "tips": ["end-it"]}]}]}]}
    assert list(validator.iter_errors(minimal)) == []
    aliased = copy.deepcopy(minimal)
    aliased["when_to_call_doctor"] = ["Call a doctor if breathing is hard."]
    aliased["books"] = [{"title": "Calm Homes", "authors": "Ann Example", "school": "Gentle", "use_for": "Ending",
                         "url": "https://example.com/calm"}]
    aliased["problems"][0]["groups"][0]["steps"][0]["if_that_fails"] = "Wait a minute."
    assert list(validator.iter_errors(aliased)) == []
    unknown = copy.deepcopy(aliased)
    unknown["surprise"] = True
    assert list(validator.iter_errors(unknown))
    no_url = copy.deepcopy(aliased)
    del no_url["books"][0]["url"]
    assert list(validator.iter_errors(no_url))


def test_disagreement_citations_are_only_judged_against_episodes_when_some_are_available():
    """`problems` needs the published episodes to judge a citation; with none to judge against, a side that names an
    episode second is not faulted for the episode, while a side with no citation at all still is."""
    good = {"version": 1, "guests": {"Ann Example": "a coach"},
            "tips": [{"id": "end-it", "updated": "2026-01-01", "title": "End it", "do": ["Offer a cup."],
                      "sources": [{"speaker": "Ann Example", "episode_id": "rss:talk", "spans": [[0, 50]]}],
                      "our_example": "Put the board away."}],
            "problems": [{"id": "ending", "name": "Ending", "groups": [{"when": "Now", "steps": [{"do": "Offer a cup.", "tips": ["end-it"]}]}]}],
            "disagreements": [{"topic": "Time outs", "summary": "Differ.", "sides": [
                {"school": "Gentle", "authors": "Ann Example", "position": "Stay close.",
                 "evidence_episode_id": "rss:talk", "evidence_timestamp": 10}]}],
            "references": [{"title": "Calm Homes", "authors": "Ann Example", "school": "Gentle", "use_for": "Ending",
                            "url": "https://example.com/calm", "episode_ids": ["rss:talk"]}]}
    faults = guide_mod.problems(copy.deepcopy(good), {})
    assert not [f for f in faults if "disagreement" in f or "reference" in f]
    ungrounded = copy.deepcopy(good)
    del ungrounded["disagreements"][0]["sides"][0]["evidence_episode_id"]
    del ungrounded["disagreements"][0]["sides"][0]["evidence_timestamp"]
    faults = guide_mod.problems(ungrounded, {})
    assert any("cites no episode and timestamp and no source_url" in f for f in faults)
