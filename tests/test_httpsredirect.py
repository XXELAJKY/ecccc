from routermon.httpsredirect import redirect_response


def test_redirect_response():
    r = redirect_response(b"GET /a?b=1 HTTP/1.1\r\nHost: srv.example.local:8448\r\n\r\n")
    assert r.startswith(b"HTTP/1.1 301") and b"Location: https://srv.example.local:8448/a?b=1\r\n" in r
    assert redirect_response(b"POST /x HTTP/1.1\r\nHost: h\r\n\r\n").startswith(b"HTTP/1.1 308")
    assert redirect_response(b"GET /x HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 400")  # bez Host
    assert redirect_response(b"GET /x HTTP/1.1\r\nHost: evil.com/\r\n\r\n").startswith(b"HTTP/1.1 400")  # podozrivý Host
    assert redirect_response(b"GET http://evil/ HTTP/1.1\r\nHost: h\r\n\r\n").startswith(b"HTTP/1.1 400")
