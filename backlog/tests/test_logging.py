import io
import logging

import pytest
from django.conf import settings
from django.test import Client
from django.urls import path
from django.utils.log import configure_logging


def boom(request):
    raise RuntimeError("boom from a view")


urlpatterns = [path("boom/", boom)]


@pytest.fixture
def stderr_log(settings):
    """Apply LOGGING and return what its stderr handler writes.

    The handler's stream is swapped rather than captured through capsys: pytest's capture
    streams are replaced between tests, and a handler bound to an old one fails silently.
    """
    settings.ROOT_URLCONF = __name__
    configure_logging(settings.LOGGING_CONFIG, settings.LOGGING)
    (handler,) = [h for h in logging.getLogger().handlers if type(h) is logging.StreamHandler]
    output = io.StringIO()
    handler.setStream(output)
    yield output
    configure_logging(settings.LOGGING_CONFIG, settings.LOGGING)


def test_server_error_traceback_is_logged_without_debug(stderr_log):
    assert settings.DEBUG is False
    response = Client(raise_request_exception=False).get("/boom/")
    assert response.status_code == 500
    output = stderr_log.getvalue()
    assert "ERROR django.request: Internal Server Error: /boom/" in output
    assert "RuntimeError: boom from a view" in output
    assert output.count("RuntimeError: boom from a view") == 1


def test_app_and_mcp_loggers_reach_the_handler(stderr_log):
    logging.getLogger("backlog.services").warning("from backlog")
    logging.getLogger("mcp.server").info("from mcp")
    output = stderr_log.getvalue()
    assert "WARNING backlog.services: from backlog" in output
    assert "INFO mcp.server: from mcp" in output
