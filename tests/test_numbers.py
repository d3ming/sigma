"""Number grounding: the figures in a claim must be spoken near its timestamp (sigma.report, used by `sigma export`)."""
from sigma import grounding, report as report_mod


def test_spoken_numbers_ground_the_figures_a_claim_cites():
    """Transcript wordings seen in real runs, Whisper's split digits among them, and the observed rejection of a faithful
    shared-unit valuation range. Every expected value is the figure the words say, worked out by hand."""
    words = [(w, 0) for w in "a billion and a half one and a half million two billion and a half".split()]
    spoken = report_mod.spoken_numbers(words)
    assert spoken == [(0, "1500000000"), (0, "1500000"), (0, "2500000000")]
    for phrase in ("a billion and a half million", "two billion and a half million"):
        assert report_mod.spoken_numbers([(w, 0) for w in phrase.split()]) == []
    near = {"episode_id": "synthetic", "signal": [{"text": "Raised 1.5 billion", "timestamp": 120}], "sections": []}
    assert report_mod._number_warnings(near, spoken[:1]) == []
    wrong = {"episode_id": "synthetic", "signal": [{"text": "Raised 1.6 billion", "timestamp": 120}], "sections": []}
    distant = {"episode_id": "synthetic", "signal": [{"text": "Raised 1.5 billion", "timestamp": 121}], "sections": []}
    assert len(report_mod._number_warnings(wrong, spoken[:1])) == 1
    assert len(report_mod._number_warnings(distant, spoken[:1])) == 1
    spoken_amount = report_mod.spoken_numbers([(w, 284) for w in "a hundred thousand units are available".split()])
    correct_amount = {"episode_id": "synthetic", "signal": [{"text": "Amount is $100,000", "timestamp": 404}], "sections": []}
    coefficient_amount = {"episode_id": "synthetic", "signal": [{"text": "Amount is 100 thousand dollars", "timestamp": 404}], "sections": []}
    wrong_amount = {"episode_id": "synthetic", "signal": [{"text": "Amount is $100,001", "timestamp": 404}], "sections": []}
    outside_window = {"episode_id": "synthetic", "signal": [{"text": "Amount is $100,000", "timestamp": 405}], "sections": []}
    assert report_mod._number_warnings(correct_amount, spoken_amount) == []
    assert report_mod._number_warnings(coefficient_amount, spoken_amount) == []
    assert len(report_mod._number_warnings(wrong_amount, spoken_amount)) == 1
    assert len(report_mod._number_warnings(outside_window, spoken_amount)) == 1
    whisper = [{"start": 0, "text": t} for t in ("maybe $ 100, 000 to $ 200, 000 a year", "retest the 70 000 level",
                                                  "forecast to be $ 1. 1 trillion", "it will be 80 plus percent")]
    assert [k for _, k in report_mod.spoken_numbers(grounding.stream(whisper))] == [
        "100000", "200000", "70000", "1100000000000", "percent:80"]
    assert report_mod.cite_numbers("be 80-plus percent an insurance company") == [("percent:80", "80")]
    spoken_trillion = report_mod.spoken_numbers([(w, 284) for w in "a trillion dollars".split()])
    trillion_claim = {"episode_id": "synthetic", "signal": [{"text": "Market is worth $1t", "timestamp": 284}], "sections": []}
    assert report_mod._number_warnings(trillion_claim, spoken_trillion) == []
    spoken_millions = report_mod.spoken_numbers([(w, 284) for w in "fifty million dollars are forecast".split()])
    wrong_magnitude = {"episode_id": "synthetic", "signal": [{"text": "Revenue is $50 billion", "timestamp": 284}], "sections": []}
    correct_magnitude = {"episode_id": "synthetic", "signal": [{"text": "Revenue is $50m", "timestamp": 284}], "sections": []}
    assert len(report_mod._number_warnings(wrong_magnitude, spoken_millions)) == 1
    assert report_mod._number_warnings(correct_magnitude, spoken_millions) == []
    pricing_source = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": "one point two million emails"}]))
    pricing_claim = {"episode_id": "synthetic", "signal": [{"text": "A 1.2-million-email price check", "timestamp": 284}], "sections": []}
    assert report_mod._number_warnings(pricing_claim, pricing_source) == []
    bcf_source = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": "25 BCF a day"}]))
    gas_claim = {"episode_id": "synthetic", "signal": [{"text": "Demand is 25 billion cubic feet per day", "timestamp": 284}], "sections": []}
    money_claim = {"episode_id": "synthetic", "signal": [{"text": "Spending is $25 billion", "timestamp": 284}], "sections": []}
    assert report_mod._number_warnings(gas_claim, bcf_source) == []
    for range_text in ("25 to 35 BCF a day", "25 to 35 billion cubic feet per day",
                       "twenty five to thirty five BCF", "twenty five to thirty five billion cubic feet"):
        range_source = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": range_text}]))
        assert report_mod._number_warnings(gas_claim, range_source) == []
        assert len(report_mod._number_warnings(money_claim, range_source)) == 1
    mixed_claim = {"episode_id": "synthetic", "signal": [{"text": "Demand is 100,000 BCF", "timestamp": 284}], "sections": []}
    for text in ("100,000 to 1 billion cubic feet", "a hundred thousand to one billion cubic feet"):
        mixed_source = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": text}]))
        assert len(report_mod._number_warnings(mixed_claim, mixed_source)) == 1
    bare_claim = {"episode_id": "synthetic", "signal": [{"text": "Demand is 25", "timestamp": 284}], "sections": []}
    assert report_mod._number_warnings(bare_claim, bcf_source) == []
    assert len(report_mod._number_warnings(money_claim, bcf_source)) == 1
    expanded_source = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": "twenty five billion cubic feet a day"}]))
    shorthand_claim = {"episode_id": "synthetic", "signal": [{"text": "Demand is 25 BCF per day", "timestamp": 284}], "sections": []}
    assert report_mod._number_warnings(shorthand_claim, expanded_source) == []
    money_source = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": "25 billion dollars"}]))
    assert len(report_mod._number_warnings(shorthand_claim, money_source)) == 1
    spoken_percent = report_mod.spoken_numbers([(w, 284) for w in "fifty percent growth".split()])
    percent_claim = {"episode_id": "synthetic", "signal": [{"text": "Growth is 50%", "timestamp": 284}], "sections": []}
    amount_claim = {"episode_id": "synthetic", "signal": [{"text": "Growth is 50", "timestamp": 284}], "sections": []}
    assert report_mod._number_warnings(percent_claim, spoken_percent) == []
    assert len(report_mod._number_warnings(amount_claim, spoken_percent)) == 1
    spoken_percent_range = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": "49 or 50%"}]))
    percent_range_claim = {"episode_id": "synthetic", "signal": [{"text": "Growth is 49–50%", "timestamp": 284}], "sections": []}
    assert report_mod._number_warnings(percent_range_claim, spoken_percent_range) == []
    wrong_multiple = {"episode_id": "synthetic", "signal": [{"text": "Growth is 10x", "timestamp": 284}], "sections": []}
    spoken_ten_percent = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": "ten percent"}]))
    assert len(report_mod._number_warnings(wrong_multiple, spoken_ten_percent)) == 1
    spoken_range = report_mod.spoken_numbers([(w, 284) for w in "1.9 to 2 billion".split()])
    assert spoken_range == [(284, "1900000000"), (284, "2000000000")]
    range_claim = {"episode_id": "synthetic", "signal": [{"text": "Revenue was $1.9 billion", "timestamp": 284}], "sections": []}
    assert report_mod._number_warnings(range_claim, spoken_range) == []
    between = "Valuation lies between $1.5 and $2 trillion"
    between_spoken = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": between}]))
    assert between_spoken == [(284, "1500000000000"), (284, "2000000000000")]
    assert report_mod.cite_numbers(between) == [("1500000000000", "1.5"), ("2000000000000", "2")]
    between_claim = {"episode_id": "synthetic", "signal": [{"text": "Valuation lies between $1.5 trillion and $2 trillion", "timestamp": 284}], "sections": []}
    assert report_mod._number_warnings(between_claim, between_spoken) == []
    mixed_range = "Spending ranges from $100,000–$1 million"
    assert report_mod.cite_numbers(mixed_range) == [("100000", "100,000"), ("1000000", "1")]
    mixed_spoken = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": "Spending ranges from 100,000 to 1 million"}]))
    assert mixed_spoken == [(284, "100000"), (284, "1000000")]
    assert report_mod.cite_numbers("Valuation ranges from $1.5–$2 trillion") == [("1500000000000", "1.5"), ("2000000000000", "2")]
    unrelated = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": "1.5 and 2 trillion"}]))
    assert unrelated == [(284, "1.5"), (284, "2000000000000")]
    assert len(report_mod._number_warnings(between_claim, unrelated)) == 1
    percent_between = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": "between 35 and 40%"}]))
    assert percent_between == [(284, "percent:35"), (284, "percent:40")]
    bare_units = report_mod.spoken_numbers(grounding.stream([{"start": 284, "text": "35 of their shares grew by 1368"}]))
    unsupported_percent = {"episode_id": "synthetic", "signal": [{"text": "Insiders own 35% and growth reached 1368%", "timestamp": 284}], "sections": []}
    assert len(report_mod._number_warnings(unsupported_percent, bare_units)) == 2


def test_model_names_and_decades_are_not_cited_numbers():
    """failure-seen: 'a 2150i' and 'the 2030s' in ranked claims were checked as 215 and 203, blocking the run."""
    assert report_mod.cite_numbers("a pricier 2150i, not a 1980i, early in the 2030s") == []
    assert report_mod.cite_numbers("a pricier 2150i and $777 million") == [("777000000", "777")]
