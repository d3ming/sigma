import copy
import json

import pytest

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
