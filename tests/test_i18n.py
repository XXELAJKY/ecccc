import re

from conftest import make_client
from routermon import i18n


def test_tr_basic_and_patterns():
    assert i18n.tr("Odhlásiť", "en") == "Log out" and i18n.tr("Odhlásiť", "cs") == "Odhlásit" and i18n.tr("Odhlásiť", "sk") == "Odhlásiť"
    assert i18n.tr("12 záznamov", "en") == "12 records"
    assert i18n.tr("site-1: 3 štúdií čaká 5 dní", "en") == "site-1: 3 studies waiting 5 days"
    assert i18n.tr("neznamy text", "en") == "neznamy text"


def test_translate_html_keeps_scripts_and_attrs():
    html = '<p> Heslo </p><input placeholder="Hľadať"><script>var a="Heslo";</script><pre>Heslo</pre>'
    out = i18n.translate_html(html, "en")
    assert "<p> Password </p>" in out and 'placeholder="Search"' in out and 'var a="Heslo"' in out and "<pre>Heslo</pre>" in out


def test_ui_language_switch_and_default(env):
    app, _ = env
    cl = make_client(app, "admin")
    assert "Odhlásiť" in cl.get("/").text
    cl.get("/lang/en", follow_redirects=False)
    page = cl.get("/").text
    assert "Log out" in page and "Odhlásiť" not in page and 'lang="en"' in page
    cl.get("/lang/cs", follow_redirects=False)
    assert "Odhlásit" in cl.get("/").text
    # iný používateľ ostáva na predvolenom jazyku servera
    assert "Odhlásiť" in make_client(app, "lab").get("/").text


def test_server_default_and_mail_language(env):
    from routermon import mailer
    from datetime import datetime
    app, _ = env
    ad = make_client(app, "admin")
    html = ad.get("/admin/users").text
    tok = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    r = ad.post("/admin/language", data={"csrf": tok, "ui_lang": "cs", "mail_lang": "en"}, follow_redirects=False)
    assert r.status_code == 303
    assert "Odhlásit" in make_client(app, "lab").get("/").text
    with app.state.db.connect() as c:
        subject, text, html = mailer.build_summary(c, 7, datetime.now())
    assert "weekly summary" in subject and "received" in text and "No patient names" not in text and "no patient names" in text
    # login stránka je tiež v predvolenom jazyku servera
    from fastapi.testclient import TestClient
    assert "Sign in" not in TestClient(app, base_url="https://testserver").get("/login").text


def test_support_page(env):
    app, _ = env
    cl = make_client(app, "rec")
    t = cl.get("/support").text
    assert "ePACS – podpora" in t and "Informácie o podpore" in t and "hd@i.cz" in t and "jsessionid" not in t
    assert "hcu-list.xhtml" in t and "Zoznam účastníkov" in t
    cl.get("/lang/en")
    t = cl.get("/support").text
    assert "Support information" in t and "List of participants" in t
    from fastapi.testclient import TestClient
    assert TestClient(app, base_url="https://testserver").get("/support", follow_redirects=False).status_code == 303
