from personal_claude_assistant.config import InterestsConfig
from personal_claude_assistant.interests.sources.tvmaze import TvmazeSource


def test_tv_country_default_and_wiring():
    assert InterestsConfig().tv_country == "DE"
    assert TvmazeSource(None, country=InterestsConfig(tv_country="gb").tv_country.upper()).country == "GB"
