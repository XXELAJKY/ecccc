from fastapi.testclient import TestClient
from conftest import make_client


def csrf_of(cl):
    import re
    html = cl.get("/admin/users").text
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def test_lekar_default_scope(env):
    app, _ = env
    dr = make_client(app, "dr")
    page = dr.get("/routers/router-a?q=pacient").text
    assert "PACIENT-B Test" in page and "PACIENT-A Test" not in page
    assert dr.get("/routers/router-b").status_code == 404
    assert dr.get("/admin/users").status_code in (302, 303, 403)


def test_role_matrix_save_and_reset(env):
    app, _ = env
    ad = make_client(app, "admin")
    page = ad.get("/admin/users").text
    assert 'name="p_lekar_names"' in page and 'name="sc_laborant"' in page and "Lekár" in page
    tok = csrf_of(ad)
    # lekár stratí mená, laborant sa obmedzí na pridelené pracoviská (nemá pridelené nič)
    data = {"csrf": tok, "sc_lekar": "on", "sc_laborant": "on", "p_lekar_stats": "on", "p_lekar_transfers": "on",
            "p_laborant_stats": "on", "p_laborant_transfers": "on", "p_laborant_names": "on"}
    r = ad.post("/admin/roles", data=data, follow_redirects=False)
    assert r.status_code == 303
    dr = make_client(app, "dr")
    assert "PACIENT-B Test" not in dr.get("/routers/router-a?q=pacient").text
    lab = make_client(app, "lab")
    assert lab.get("/routers/router-a").status_code == 404 or "PACIENT-A" not in lab.get("/routers/router-a").text
    assert lab.get("/api/v1/me").json()["permissions"] == ["names", "stats", "transfers"]
    # admin je vždy plný
    assert "manage" in ad.get("/api/v1/me").json()["permissions"]
    # reset
    ad.post("/admin/roles", data={"csrf": tok, "reset": "1"}, follow_redirects=False)
    assert "PACIENT-B Test" in make_client(app, "dr").get("/routers/router-a?q=pacient").text
    assert "PACIENT-A Test" in make_client(app, "lab").get("/routers/router-a?q=pacient").text


def test_roles_need_admin_and_csrf(env):
    app, _ = env
    lab = make_client(app, "lab")
    assert lab.post("/admin/roles", data={"csrf": "x"}, follow_redirects=False).status_code in (302, 303, 403)
    ad = make_client(app, "admin")
    assert ad.post("/admin/roles", data={"csrf": "zly"}, follow_redirects=False).status_code in (400, 403)


def test_create_user_with_router_assignment(env):
    import re
    app, _ = env
    ad = make_client(app, "admin")
    tok = csrf_of(ad)
    with app.state.db.connect() as c:
        rb = c.execute("SELECT id FROM routers WHERE aet='router-b'").fetchone()["id"]
    r = ad.post("/admin/users/create", data={"csrf": tok, "username": "praha", "role": "recepcia", "password": "Dlhe-heslo-12345", f"r_{rb}": "on"},
                follow_redirects=False)
    assert r.status_code == 303
    cl = TestClient(app, base_url="https://testserver")
    assert cl.post("/login", data={"username": "praha", "password": "Dlhe-heslo-12345"}, follow_redirects=False).status_code == 303
    assert cl.get("/routers/router-b").status_code == 200
    assert cl.get("/routers/router-a").status_code == 404


def test_user_language_on_create_and_update(env):
    from routermon.db import get_setting
    app, _ = env
    ad = make_client(app, "admin")
    tok = csrf_of(ad)
    r = ad.post("/admin/users/create", data={"csrf": tok, "username": "novy", "role": "laborant", "password": "Dlhe-heslo-12345", "lang": "cs"}, follow_redirects=False)
    assert r.status_code == 303
    cl = TestClient(app, base_url="https://testserver")
    assert cl.post("/login", data={"username": "novy", "password": "Dlhe-heslo-12345"}, follow_redirects=False).status_code == 303
    assert "Odhlásit" in cl.get("/").text  # česky hneď po prvom prihlásení
    with app.state.db.connect() as c:
        uid = c.execute("SELECT id FROM users WHERE username='novy'").fetchone()["id"]
    ad.post(f"/admin/users/{uid}/update", data={"csrf": tok, "role": "laborant", "active": "on", "lang": "en"}, follow_redirects=False)
    with app.state.db.connect() as c:
        assert get_setting(c, f"lang_user_{uid}") == "en"
    ad.post(f"/admin/users/{uid}/update", data={"csrf": tok, "role": "laborant", "active": "on", "lang": ""}, follow_redirects=False)
    with app.state.db.connect() as c:
        assert not get_setting(c, f"lang_user_{uid}")
