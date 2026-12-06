"""Company logos: guessing a domain, reading a page's icon, the cache, and what is never fetched."""
import json

from fastapi.testclient import TestClient

from secondchair import logos
from secondchair.server import Config, create_app

PNG = b"\x89PNG" + bytes(200)


def test_slug_drops_legal_words_and_rejects_the_unusable():
    assert logos.slug("Example AI") == "exampleai"
    assert logos.slug("Muster Software GmbH") == "mustersoftware"
    assert logos.slug("The Acme Group Inc.") == "acme"
    assert logos.slug("A") is None and logos.slug("!!") is None and logos.slug("x" * 60) is None


def test_the_icon_links_of_a_page_come_before_favicon_ico():
    html = ('<link rel="shortcut icon" href="/f.ico"><link rel="apple-touch-icon" href="/touch.png">'
            '<link rel="mask-icon" href="/m.svg"><link rel="stylesheet" href="/s.css">')
    assert logos.icon_urls("acme.com", html) == ["https://acme.com/touch.png", "https://acme.com/f.ico", "https://acme.com/favicon.ico"]
    assert logos.icon_urls("acme.com", "") == ["https://acme.com/favicon.ico"]


class Web:
    """Stands in for the network: pages by URL; records what was asked."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def __call__(self, url, limit, truncate=False):
        self.asked.append(url)
        return self.pages.get(url)


def test_a_known_company_gets_its_logo_which_is_cached_and_an_unknown_one_is_never_looked_up(tmp_path):
    mine = {"acme": "acme.example"}
    web = Web({"https://acme.example/": (b'<link rel="icon" href="/logo.png">', "text/html"),
               "https://acme.example/logo.png": (PNG, "image/png")})
    assert logos.find("Acme", tmp_path, web, mine, now=1000.0) == (PNG, "image/png")
    assert web.asked[0] == "https://acme.example/"                      # the real domain, never acme.com
    asked = len(web.asked)
    assert logos.find("acme inc", tmp_path, web, mine) == (PNG, "image/png") and len(web.asked) == asked      # from disk, by domain
    assert logos.find("Some Unknown Corp", tmp_path, web, mine) is None and len(web.asked) == asked               # a name is not guessed into a domain
    assert logos.domain_of("Example AI") is None and logos.domain_of("Acme AG", mine) == "acme.example"


def test_a_miss_is_remembered_for_a_week_then_tried_again(tmp_path):
    nothing = Web({})
    mine = {"nowhere": "nowhere.example"}
    assert logos.find("Nowhere", tmp_path, nothing, mine, now=1000.0) is None
    asked = len(nothing.asked)
    assert logos.find("Nowhere", tmp_path, nothing, mine, now=1000.0 + 3600) is None and len(nothing.asked) == asked
    logos.find("Nowhere", tmp_path, nothing, mine, now=1000.0 + logos.MISS_TTL_S + 1)
    assert len(nothing.asked) > asked


def test_the_users_domain_wins_and_tiny_wrong_or_malformed_things_are_not_logos(tmp_path):
    web = Web({"https://real.example/": None, "https://real.example/favicon.ico": (PNG, "image/png")})
    assert logos.find("Acme", tmp_path, web, domains={"acme": "real.example"}) == (PNG, "image/png")
    assert web.asked[0] == "https://real.example/"
    tiny = Web({"https://beta.example/favicon.ico": (b"tiny", "image/x-icon")})
    assert logos.find("Beta", tmp_path / "t", tiny, {"beta": "beta.example"}) is None
    html_as_icon = Web({"https://gamma.example/favicon.ico": (b"<html>" + bytes(200), "text/html")})
    assert logos.find("Gamma", tmp_path / "h", html_as_icon, {"gamma": "gamma.example"}) is None
    bad = Web({})
    assert logos.find("Delta", tmp_path / "b", bad, {"delta": "http://evil/x"}) is None and bad.asked == []


def test_a_long_home_page_is_cut_not_refused():
    """big.example's page is over 500 KB; its icon link is in the first bytes."""
    calls = []

    def fetch(url, limit, truncate=False):
        calls.append((url, truncate))
        if url.endswith("/"):
            return b'<link rel="icon" href="/media/fav.png">' + bytes(200_000), "text/html"
        return (PNG, "image/png") if url.endswith("fav.png") else None
    assert logos.icon_for("big.example", fetch) == (PNG, "image/png") and calls[0] == ("https://big.example/", True)


def test_nothing_private_and_nothing_unencrypted_is_fetched():
    assert logos.http_get("http://example.com/favicon.ico") is None
    assert logos.http_get("https://127.0.0.1/favicon.ico") is None
    assert logos.http_get("https://localhost/favicon.ico") is None
    assert logos.http_get("https:///x") is None


def app_for(tmp_path, fetch):
    return create_app(Config(settings_path=str(tmp_path / "settings.json"), calls_path=str(tmp_path / "calls.json"), logo_fetch=fetch))


def test_the_server_serves_logos_only_when_the_setting_is_on_and_the_website_is_known(tmp_path):
    web = Web({"https://acme.example/favicon.ico": (PNG, "image/png")})
    with TestClient(app_for(tmp_path, web)) as client:
        assert client.get("/api/settings").json()["company_logos"] is False
        client.post("/api/calls", json={"title": "Acme: Senior SRE", "start": "2999-01-01T10:00:00"})
        assert client.get("/api/logo?name=Acme").status_code == 404 and web.asked == []         # off
        client.post("/api/settings", json={"company_logos": True})
        assert "logo" not in client.get("/api/upcoming").json()["events"][0]                   # website unknown
        assert client.get("/api/logo?name=Acme").status_code == 404 and web.asked == []
        saved = client.post("/api/settings/company-domains", json={"company": "Acme", "domain": "https://www.Acme.example/about"}).json()
        assert saved["company_domains"] == {"acme": "acme.example"}
        event = client.get("/api/upcoming").json()["events"][0]
        assert event["company"] == "Acme" and event["logo"].startswith("/api/logo?name=Acme&d=")
        reply = client.get(event["logo"])
        assert reply.status_code == 200 and reply.content == PNG and reply.headers["content-type"] == "image/png"
        assert reply.headers["x-content-type-options"] == "nosniff" and "sandbox" in reply.headers["content-security-policy"]
        assert (tmp_path / "logos" / "acme.example.img").is_file()
        assert client.delete("/api/settings/company-domains/acme").json()["company_domains"] == {}
        assert "logo" not in client.get("/api/upcoming").json()["events"][0]


def test_a_company_website_must_look_like_one(tmp_path):
    with TestClient(app_for(tmp_path, Web({}))) as client:
        for bad in ("localhost", "not a domain", "evil/../x"):
            assert client.post("/api/settings/company-domains", json={"company": "Acme", "domain": bad}).status_code == 400
        assert client.post("/api/settings/company-domains", json={"company": "!!", "domain": "acme.example"}).status_code == 400


def test_the_company_comes_from_the_title_unless_it_is_generic(tmp_path):
    with TestClient(app_for(tmp_path, Web({}))) as client:
        for title in ("Interview: Round 3", "Phone screen", "Acme: Intro"):
            client.post("/api/calls", json={"title": title, "start": "2999-01-01T10:00:00"})
        found = {e["title"]: e["company"] for e in client.get("/api/upcoming").json()["events"]}
        assert found == {"Interview: Round 3": None, "Phone screen": None, "Acme: Intro": "Acme"}
