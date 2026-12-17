from app.scraper.url_discovery import (
    contact_pages_from, parse_sitemap, probe_candidates, rank_links, score_link,
)
from app.utils.helpers import is_same_site, normalize_domain, normalize_url, url_key


def test_scores_prefer_team_and_about_over_noise():
    assert score_link("https://a.com/team") > score_link("https://a.com/pricing")
    assert score_link("https://a.com/about") >= 9
    assert score_link("https://a.com/blog/about-our-team") == 0
    assert score_link("https://a.com/docs/contact") == 0
    assert score_link("https://a.com/fr/about") == 0
    assert score_link("https://a.com/en/about") >= 9
    assert score_link("https://a.com/") == 0


def test_anchor_text_can_rescue_opaque_urls():
    assert score_link("https://a.com/p/123", "Our leadership") >= 3


def test_rank_links_dedupes_and_stays_on_domain():
    links = [
        ("https://a.com/about", "About"), ("https://www.a.com/about/", "About us"),
        ("https://a.com/about#team", ""), ("https://a.com/about?utm_source=x", ""),
        ("https://evil.com/about", "About"), ("https://docs.a.com/team", "Team"),
        ("https://a.com/file.pdf", ""), ("https://a.com/team", "Team"),
    ]
    out = rank_links(links, {"a.com"}, seen=set())
    urls = [c.url for c in out]
    assert len([u for u in urls if u.endswith("/about")]) == 1  # 4 variants -> 1
    assert not any("evil.com" in u or u.endswith(".pdf") for u in urls)
    assert any("docs.a.com/team" in u for u in urls)  # subdomains of target are fine


def test_rank_links_skips_already_seen():
    seen = {url_key("https://a.com/about")}
    assert rank_links([("https://a.com/about", "")], {"a.com"}, seen) == []


def test_parse_sitemap_and_probes():
    xml = "<urlset><url><loc>https://a.com/about</loc></url><url><loc> https://a.com/team </loc></url></urlset>"
    assert parse_sitemap(xml) == ["https://a.com/about", "https://a.com/team"]
    assert {c.url for c in probe_candidates("https://a.com")} >= {"https://a.com/about", "https://a.com/contact"}


def test_contact_pages_detection():
    pages = contact_pages_from(["https://a.com/contact", "https://a.com/contact/", "https://a.com/blog/contact-us",
                                "https://a.com/company", "https://a.com/support"])
    assert pages == ["https://a.com/contact", "https://a.com/support"]


def test_url_helpers():
    assert normalize_domain("https://www.Postman.com/path?x=1") == "postman.com"
    assert normalize_domain("vapi.ai") == "vapi.ai"
    assert normalize_domain("not a domain") is None
    assert normalize_domain("") is None
    assert normalize_url("HTTPS://A.com//x/?utm_source=a&b=1#frag") == "https://a.com/x?b=1"
    assert url_key("http://www.a.com/x/") == url_key("https://a.com/x")
    assert is_same_site("https://docs.a.com/x", {"a.com"})
    assert not is_same_site("https://nota.com/x", {"a.com"})
