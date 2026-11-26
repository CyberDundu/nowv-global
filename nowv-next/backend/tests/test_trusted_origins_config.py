from urllib.parse import urlsplit

from app.core.config import Settings


def test_trusted_origins_are_exact_http_origins():
    origins = Settings(_env_file=None).trusted_origins

    expected_hosts = [
        "localhost:3000",
        "127.0.0.1:3000",
        "localhost:5173",
        "127.0.0.1:5173",
    ]

    parsed = [urlsplit(origin) for origin in origins]

    assert len(parsed) == 4
    assert all(item.scheme == "http" for item in parsed)
    assert [item.netloc for item in parsed] == expected_hosts
    assert all(
        not item.path and not item.query and not item.fragment
        for item in parsed
    )
