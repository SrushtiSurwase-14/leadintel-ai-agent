from app.scraper.parser import extract_emails, extract_linkedin, parse_html

HTML = """
<html><head>
<title>Acme | Build faster</title>
<meta name="description" content="Acme makes widgets for developers.">
<meta property="og:site_name" content="Acme">
<style>.x{color:red}</style><script>var secret = 'contact@trackme.io';</script>
</head><body>
<nav><a href="/about">About</a><a href="/pricing">Pricing</a></nav>
<div id="cookie-banner">We use cookies. Accept all cookies now.</div>
<main>
  <h1>Build widgets faster</h1>
  <p>Acme is a platform that helps developers ship widgets without friction every day.</p>
  <svg><text>SVG-TEXT-SHOULD-NOT-APPEAR</text></svg>
  <div class="card"><h3>Jane Doe</h3><p>CEO &amp; Co-founder</p>
     <a href="https://www.linkedin.com/in/jane-doe-123/">in</a></div>
  <p>Acme is a platform that helps developers ship widgets without friction every day.</p>
</main>
<footer>Contact: <a href="mailto:Sales@Acme.com?subject=hi">sales</a> support (at) acme (dot) com
  <a href="https://linkedin.com/company/acme">LinkedIn</a> © 2025 Acme Inc.</footer>
<img src="logo@2x.png" alt="logo@2x.png">
</body></html>
"""


def test_extracts_core_fields():
    page = parse_html(HTML, "https://acme.com/")
    assert page.title == "Acme | Build faster"
    assert page.meta_description == "Acme makes widgets for developers."
    assert page.site_name == "Acme"
    assert "Build widgets faster" in page.headings


def test_noise_is_removed_from_markdown():
    md = parse_html(HTML, "https://acme.com/").markdown
    assert "SVG-TEXT" not in md
    assert "var secret" not in md
    assert "cookies" not in md.lower()
    assert "color:red" not in md
    assert "<" not in md  # no raw HTML tags leak to the LLM


def test_duplicate_lines_removed():
    md = parse_html(HTML, "https://acme.com/").markdown
    assert md.count("Acme is a platform that helps developers") == 1


def test_markdown_structure_and_person_linkedin_adjacent():
    md = parse_html(HTML, "https://acme.com/").markdown
    assert "# Build widgets faster" in md
    lines = md.splitlines()
    i = lines.index("### Jane Doe")
    assert "CEO & Co-founder" in lines[i + 1]
    assert lines[i + 2] == "(LinkedIn: https://www.linkedin.com/in/jane-doe-123)"


def test_emails_including_footer_mailto_and_obfuscated():
    page = parse_html(HTML, "https://acme.com/")
    assert "sales@acme.com" in page.emails
    assert "support@acme.com" in page.emails
    assert all("trackme" not in e and "2x.png" not in e for e in page.emails)


def test_linkedin_split_between_people_and_company():
    page = parse_html(HTML, "https://acme.com/")
    assert page.linkedin_profiles == ["https://www.linkedin.com/in/jane-doe-123"]
    assert page.linkedin_companies == ["https://linkedin.com/company/acme"]


def test_links_are_absolute_and_skip_mailto():
    page = parse_html(HTML, "https://acme.com/")
    urls = [u for u, _ in page.links]
    assert "https://acme.com/about" in urls
    assert not any(u.startswith("mailto") for u in urls)


def test_extract_emails_filters_placeholders():
    text = "name@example.com real@company.io image@2x.png a1b2c3d4e5f6a7b8c9d0@x.io"
    assert extract_emails(text) == ["real@company.io"]


def test_max_chars_limit_respected():
    big = "<html><body><main>" + "".join(f"<p>Paragraph number {i} with enough text to count.</p>" for i in range(500)) + "</main></body></html>"
    page = parse_html(big, "https://x.com/", max_chars=1000)
    assert len(page.markdown) <= 1000


def test_empty_and_malformed_html_do_not_crash():
    assert parse_html("", "https://x.com/").markdown == ""
    assert parse_html("<html><div><p>unclosed <b>tags", "https://x.com/").markdown != ""


def test_relaxes_when_content_lives_in_nav_or_aside():
    html = "<html><body><aside><h2>Our leadership</h2><p>Alice Smith, CTO</p></aside></body></html>"
    assert "Alice Smith" in parse_html(html, "https://x.com/").markdown


def test_body_class_with_cookie_token_does_not_blank_page():
    html = '<html><body class="cookie-banner-visible"><main><h1>Hello</h1><p>' + "text " * 100 + "</p></main></body></html>"
    assert "Hello" in parse_html(html, "https://x.com/").markdown


def test_extract_linkedin_helper():
    profiles, companies = extract_linkedin(["https://in.linkedin.com/in/bob-x", "https://linkedin.com/company/foo/"])
    assert profiles == ["https://in.linkedin.com/in/bob-x"]
    assert companies == ["https://linkedin.com/company/foo"]
