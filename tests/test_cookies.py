from app.cookies import (
    CookieStatus,
    build_cookie_metadata,
    export_udemy_cookies,
    export_browser_profile_cookies,
    find_udemy_target,
    write_netscape_cookies,
    find_instagram_target,
    export_instagram_cookies,
    netscape_file_has_instagram_session,
)


def test_find_udemy_target_ignores_non_udemy_fallback():
    targets = [
        {
            "type": "page",
            "url": "https://example.com",
            "webSocketDebuggerUrl": "ws://example",
        },
        {
            "type": "page",
            "url": "https://fpt.udemy.com/course/a/learn/lecture/1",
            "webSocketDebuggerUrl": "ws://udemy",
            "title": "FPT Udemy",
        },
    ]

    assert find_udemy_target(targets)["webSocketDebuggerUrl"] == "ws://udemy"


def test_find_udemy_target_does_not_return_any_active_tab():
    targets = [
        {
            "type": "page",
            "url": "https://example.com",
            "webSocketDebuggerUrl": "ws://example",
        }
    ]

    assert find_udemy_target(targets) is None


def test_cookie_metadata_never_includes_values():
    metadata = build_cookie_metadata(
        [
            {
                "domain": ".udemy.com",
                "name": "access_token",
                "value": "secret",
                "expires": 2000000000,
            },
            {
                "domain": "fpt.udemy.com",
                "name": "sessionid",
                "value": "secret2",
                "expires": 0,
            },
        ]
    )

    assert metadata["cookie_count"] == 2
    assert metadata["domains"] == [".udemy.com", "fpt.udemy.com"]
    assert "secret" not in str(metadata)


def test_cookie_status_public_dict_strips_query_and_fragment():
    status = CookieStatus(
        cdp_available=True,
        udemy_tab_found=True,
        message="ok",
        target_url="https://fpt.udemy.com/course/a?token=secret#frag",
    )

    public = status.to_public_dict()

    assert public["target_url"] == "https://fpt.udemy.com/course/a"
    assert "secret" not in str(public)


def test_write_netscape_cookies(tmp_path):
    path = tmp_path / "cookies.txt"

    count = write_netscape_cookies(
        [
            {
                "domain": ".udemy.com",
                "path": "/",
                "secure": True,
                "expires": 2000000000,
                "name": "a",
                "value": "b",
            }
        ],
        path,
    )

    assert count == 1
    text = path.read_text(encoding="utf-8")
    assert "# Netscape HTTP Cookie File" in text
    assert ".udemy.com\tTRUE\t/\tTRUE\t2000000000\ta\tb" in text


def test_export_udemy_cookies_uses_fake_cdp(tmp_path):
    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return (
                b'[{"type":"page","url":"https://fpt.udemy.com/",'
                b'"title":"FPT Udemy","webSocketDebuggerUrl":"ws://tab"}]'
            )

    class FakeWs:
        def __init__(self):
            self.messages = [
                '{"id":1,"result":{"result":{"value":"UA"}}}',
                '{"id":2,"result":{}}',
                '{"id":3,"result":{"cookies":[{"domain":"fpt.udemy.com","path":"/",'
                '"secure":true,"expires":2000000000,"name":"sid","value":"secret"}]}}',
            ]

        def send(self, _payload):
            pass

        def recv(self):
            return self.messages.pop(0)

        def close(self):
            pass

    result = export_udemy_cookies(
        tmp_path,
        opener=lambda *_args, **_kwargs: FakeResponse(),
        ws_factory=lambda *_args, **_kwargs: FakeWs(),
        ref_factory=lambda: "abc123",
    )

    assert result.cookie_ref == "abc123"
    assert result.cookie_count == 1
    assert result.user_agent == "UA"
    assert (tmp_path / "cookies_abc123.txt").exists()
    assert "secret" not in str(result.to_public_dict())


def test_export_udemy_cookies_skips_interleaved_cdp_events(tmp_path):
    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return (
                b'[{"type":"page","url":"https://fpt.udemy.com/",'
                b'"title":"FPT Udemy","webSocketDebuggerUrl":"ws://tab"}]'
            )

    class FakeWs:
        def __init__(self):
            self.messages = [
                '{"method":"Network.requestWillBeSent","params":{}}',
                '{"id":1,"result":{"result":{"value":"UA"}}}',
                '{"method":"Network.loadingFinished","params":{}}',
                '{"id":2,"result":{}}',
                '{"method":"Network.dataReceived","params":{}}',
                '{"id":3,"result":{"cookies":[{"domain":"fpt.udemy.com","path":"/",'
                '"secure":true,"expires":2000000000,"name":"sid","value":"secret"}]}}',
            ]

        def send(self, _payload):
            pass

        def recv(self):
            return self.messages.pop(0)

        def close(self):
            pass

    result = export_udemy_cookies(
        tmp_path,
        opener=lambda *_args, **_kwargs: FakeResponse(),
        ws_factory=lambda *_args, **_kwargs: FakeWs(),
        ref_factory=lambda: "with-events",
    )

    assert result.cookie_count == 1
    assert result.user_agent == "UA"


def test_export_browser_profile_cookies_filters_udemy_only(tmp_path):
    class Cookie:
        def __init__(self, domain, name, value):
            self.domain = domain
            self.path = "/"
            self.secure = True
            self.expires = 2000000000
            self.name = name
            self.value = value

    def fake_extractor(browser_name):
        assert browser_name == "edge"
        return [
            Cookie(".udemy.com", "access_token", "secret"),
            Cookie(".example.com", "other", "ignored"),
        ]

    result = export_browser_profile_cookies(
        tmp_path,
        extractor=fake_extractor,
        browser_names=("edge",),
        ref_factory=lambda: "profile123",
    )

    text = (tmp_path / "cookies_profile123.txt").read_text(encoding="utf-8")
    assert result.cookie_count == 1
    assert result.domains == [".udemy.com"]
    assert ".example.com" not in text
    assert "secret" not in str(result.to_public_dict())


def test_export_udemy_cookies_falls_back_when_cdp_refused(tmp_path):
    class Cookie:
        domain = "fpt.udemy.com"
        path = "/"
        secure = True
        expires = 2000000000
        name = "sid"
        value = "secret"

    def refused_opener(*_args, **_kwargs):
        raise ConnectionRefusedError("refused")

    result = export_udemy_cookies(
        tmp_path,
        opener=refused_opener,
        browser_extractor=lambda _browser_name: [Cookie()],
        browser_names=("edge",),
        ref_factory=lambda: "fallback123",
    )

    assert result.cookie_ref == "fallback123"
    assert result.cookie_count == 1
    assert (tmp_path / "cookies_fallback123.txt").exists()


def test_find_instagram_target():
    targets = [
        {"type": "page", "url": "https://example.com"},
        {"type": "page", "url": "https://www.instagram.com/reels/xyz/", "webSocketDebuggerUrl": "ws://ig"},
    ]
    assert find_instagram_target(targets)["webSocketDebuggerUrl"] == "ws://ig"
    assert find_instagram_target([{"type": "page", "url": "https://example.com"}]) is None


def test_netscape_file_has_instagram_session(tmp_path):
    path = tmp_path / "cookies.txt"
    path.write_text("instagram.com\tTRUE\t/\tTRUE\t2000000000\tsessionid\tmy-session-secret\n", encoding="utf-8")
    assert netscape_file_has_instagram_session(path) is True

    path_missing = tmp_path / "cookies_missing.txt"
    path_missing.write_text("instagram.com\tTRUE\t/\tTRUE\t2000000000\tother\tval\n", encoding="utf-8")
    assert netscape_file_has_instagram_session(path_missing) is False


def test_export_instagram_cookies_falls_back_when_cdp_refused(tmp_path):
    class Cookie:
        domain = "instagram.com"
        path = "/"
        secure = True
        expires = 2000000000
        name = "sessionid"
        value = "secret"

    def refused_opener(*_args, **_kwargs):
        raise ConnectionRefusedError("refused")

    result = export_instagram_cookies(
        tmp_path,
        opener=refused_opener,
        browser_extractor=lambda _browser_name: [Cookie()],
        browser_names=("edge",),
        ref_factory=lambda: "igfallback123",
    )

    assert result.cookie_ref == "igfallback123"
    assert result.cookie_count == 1
    assert result.has_access_token is True # contains sessionid
    assert (tmp_path / "cookies_igfallback123.txt").exists()
