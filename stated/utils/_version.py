"""Identify installed builds in requests, including when used from a source checkout."""

from importlib.metadata import PackageNotFoundError, version

try:
    USER_AGENT = "Stated/" + version("stated-ai")
except PackageNotFoundError:
    USER_AGENT = "Stated/source"
