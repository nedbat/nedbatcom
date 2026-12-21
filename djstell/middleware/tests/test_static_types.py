"""Test the content types of static files served by WhiteNoise."""

import pytest
from django.http import HttpResponseNotFound
from django.test import RequestFactory
from whitenoise.middleware import WhiteNoiseMiddleware


@pytest.mark.parametrize("name, content_type", [
    ("atproto-did", "text/plain; charset=\"utf-8\""),
    ("webfinger", "application/jrd+json"),
])
def test_well_known_content_type(settings, tmp_path, name, content_type):
    well_known = tmp_path / ".well-known"
    well_known.mkdir()
    (well_known / name).write_text("{}")
    # Serve files as the deployed site does.
    settings.DEBUG = False
    settings.STATIC_URL = "/"
    settings.STATIC_ROOT = tmp_path

    middleware = WhiteNoiseMiddleware(lambda request: HttpResponseNotFound())
    response = middleware(RequestFactory().head(f"/.well-known/{name}"))

    assert response.status_code == 200
    assert response["Content-Type"] == content_type
