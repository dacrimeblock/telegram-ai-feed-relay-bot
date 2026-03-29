import llm
import llm_text


class _FakeResp:
    def __init__(self, html: str):
        self._data = html.encode("utf-8")

    def iter_content(self, chunk_size=4096):
        for i in range(0, len(self._data), chunk_size):
            yield self._data[i : i + chunk_size]


class _FakeRequestsResp(_FakeResp):
    def __init__(self, html: str, status_code: int = 200, content_type: str = "text/html; charset=utf-8"):
        super().__init__(html)
        self.status_code = status_code
        self.headers = {"Content-Type": content_type}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_fetch_og_image_unescapes_amp_and_resolves_relative(monkeypatch):
    html = '<meta property="og:image" content="/assets/cover.png?w=1600&amp;h=900&amp;fit=fill">'
    monkeypatch.setattr(llm, "get_page_response", lambda *args, **kwargs: _FakeResp(html))
    out = llm.fetch_og_image("https://example.com/post/1", timeout=1)
    assert out == "https://example.com/assets/cover.png?w=1600&h=900&fit=fill"


def test_fetch_og_image_falls_back_to_twitter_image(monkeypatch):
    html = '<meta name="twitter:image" content="https://cdn.example.com/tw.png">'
    monkeypatch.setattr(llm, "get_page_response", lambda *args, **kwargs: _FakeResp(html))
    out = llm.fetch_og_image("https://example.com/post/2", timeout=1)
    assert out == "https://cdn.example.com/tw.png"


def test_fetch_og_image_falls_back_to_first_img_tag(monkeypatch):
    html = '<html><body><img src="/images/hero.jpg"></body></html>'
    monkeypatch.setattr(llm, "get_page_response", lambda *args, **kwargs: _FakeResp(html))
    out = llm.fetch_og_image("https://example.com/post/3", timeout=1)
    assert out == "https://example.com/images/hero.jpg"


def test_fetch_og_image_prefers_high_quality_relevant_candidate(monkeypatch):
    html = (
        '<meta property="og:image" content="https://cdn.example.com/logo-120x120.png">'
        '<img src="https://cdn.example.com/assets/hero-1600x900.jpg" width="1600" height="900" class="hero-cover">'
    )
    monkeypatch.setattr(llm, "get_page_response", lambda *args, **kwargs: _FakeResp(html))
    out = llm.fetch_og_image("https://example.com/post/4", timeout=1)
    assert out == "https://cdn.example.com/assets/hero-1600x900.jpg"


def test_fetch_og_image_x_status_falls_back_to_linked_context(monkeypatch):
    monkeypatch.setattr(
        llm,
        "_build_nitter_thread_context",
        lambda *_args, **_kwargs: ("Thread by @author", ["https://blog.example.com/deep-dive"]),
    )

    def _fake_get_page_response(url, *args, **kwargs):
        if url.startswith("https://x.com/"):
            return _FakeResp("<html><head></head><body>No media</body></html>")
        if url == "https://blog.example.com/deep-dive":
            return _FakeResp(
                '<meta property="og:image" content="https://blog.example.com/images/cover-1400x800.jpg">'
            )
        return _FakeResp("")

    monkeypatch.setattr(llm, "get_page_response", _fake_get_page_response)
    out = llm.fetch_og_image("https://x.com/emollick/status/2028712251796967464", timeout=1)
    assert out == "https://blog.example.com/images/cover-1400x800.jpg"


def test_fetch_og_image_upgrades_pbs_small_to_large(monkeypatch):
    html = '<meta property="og:image" content="https://pbs.twimg.com/media/FU5n4r9XEAQmA8Q.jpg?format=jpg&name=small">'
    monkeypatch.setattr(llm, "get_page_response", lambda *args, **kwargs: _FakeResp(html))
    out = llm.fetch_og_image("https://example.com/post/5", timeout=1)
    assert out == "https://pbs.twimg.com/media/FU5n4r9XEAQmA8Q.jpg?format=jpg&name=large"


def test_fetch_og_image_falls_back_to_requests_when_primary_fetch_is_empty(monkeypatch):
    html = '<meta property="og:image" content="https://images.lesswrong.com/cover-1600x900.jpg">'
    monkeypatch.setattr(llm, "get_page_response", lambda *args, **kwargs: None)
    monkeypatch.setattr(llm_text.requests, "get", lambda *args, **kwargs: _FakeRequestsResp(html))
    out = llm.fetch_og_image("https://www.lesswrong.com/posts/example", timeout=1)
    assert out == "https://images.lesswrong.com/cover-1600x900.jpg"
