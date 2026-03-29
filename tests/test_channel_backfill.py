# -*- coding: utf-8 -*-
from channel_backfill import parse_public_channel_page


def test_parse_public_channel_page_extracts_message_fields():
    html = """
    <div class="tgme_widget_message_wrap js-widget_message_wrap">
      <div class="tgme_widget_message js-widget_message" data-post="feedrelay/101">
        <div class="tgme_widget_message_text js-message_text" dir="auto">
          🦞 OpenAI shipped a new update — <a href="https://openai.com/blog/abc">link</a><br/><br/><a href="https://t.me/feedrelay">@feedrelay</a>
        </div>
        <div class="tgme_widget_message_footer compact js-message_footer">
          <span class="tgme_widget_message_meta"><a class="tgme_widget_message_date" href="https://t.me/feedrelay/101"><time datetime="2026-02-21T20:10:00+00:00" class="time">23:10</time></a></span>
        </div>
      </div>
    </div>
    """
    out = parse_public_channel_page("feedrelay", html)
    assert len(out) == 1
    one = out[0]
    assert one["message_id"] == 101
    assert one["one_liner"] == "OpenAI shipped a new update"
    assert one["link"] == "https://openai.com/blog/abc"
    assert one["post_url"] == "https://t.me/feedrelay/101"
    assert one["published_at"] > 0


def test_parse_public_channel_page_ignores_other_channels():
    html = """
    <div data-post="feedrelayru/500">
      <div class="tgme_widget_message_text js-message_text" dir="auto">
        Some text — <a href="https://example.com">link</a>
      </div>
      <time datetime="2026-02-21T20:10:00+00:00"></time>
    </div>
    """
    out = parse_public_channel_page("feedrelay", html)
    assert out == []
