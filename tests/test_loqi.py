from gui.ide.loqi import DEFAULT_LOQI_URL, offer_html, plans_url, loqi_url


def test_default_and_override():
    assert plans_url(None) == DEFAULT_LOQI_URL + "/settings"
    assert plans_url("https://loqi.example.com/") == "https://loqi.example.com/settings"
    assert loqi_url("http://localhost:8081", "x") == "http://localhost:8081/x"


def test_rejects_insecure_or_odd_addresses():
    assert loqi_url("http://loqi.example.com") == DEFAULT_LOQI_URL
    assert loqi_url("javascript:alert(1)") == DEFAULT_LOQI_URL


def test_offer_lists_prices():
    html = offer_html()
    for price in ("$15/mo", "$24/member/mo", "$149/mo", "$499/mo", "$95"):
        assert price in html


