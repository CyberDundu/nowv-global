from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.dependencies import require_trusted_origin
from app.core.config import settings


@pytest.mark.parametrize("origin", settings.trusted_origins)
def test_accepts_exact_trusted_origin(origin):
    request = SimpleNamespace(headers={"origin": origin})
    assert require_trusted_origin(request) is None


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"origin": "".join(("https", "://", "evil.example"))},
        {"origin": settings.trusted_origins[0] + "/unexpected"},
        {"origin": settings.trusted_origins[0] + ", https://evil.example"},
    ],
)
def test_rejects_missing_or_untrusted_origin(headers):
    request = SimpleNamespace(headers=headers)

    with pytest.raises(HTTPException) as error:
        require_trusted_origin(request)

    assert error.value.status_code == 403
