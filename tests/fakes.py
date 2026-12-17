"""A stand-in for a googleapiclient service, so tests never call Google.

`FakeService({"accounts.containers.list": [page1, page2]})` answers
`service.accounts().containers().list(**kwargs).execute()` with page1, then
page2. A function as the response is called with the call's kwargs. Every call
is recorded in `service.calls` as `(method, kwargs)`.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def load_script(skill: str, name: str):
    path = ROOT / "skills" / skill / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeRequest:
    def __init__(self, result: Any):
        self._result = result

    def execute(self) -> Any:
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


class FakeResource:
    def __init__(self, service: "FakeService", path: str):
        self._service = service
        self._path = path

    def __getattr__(self, name: str):
        if name == "execute":
            # A method the test didn't expect, such as a write in a dry run.
            raise AssertionError(f"unexpected API call: {self._path}")
        path = f"{self._path}.{name}" if self._path else name

        def call(**kwargs: Any):
            if path in self._service.responses:
                self._service.calls.append((path, kwargs))
                response = self._service.responses[path]
                if isinstance(response, list):
                    response = response.pop(0)
                elif callable(response):
                    response = response(kwargs)
                return FakeRequest(response)
            # Not an API method: a resource such as `accounts()`.
            return FakeResource(self._service, path)

        return call


class FakeService(FakeResource):
    def __init__(self, responses: dict[str, Any]):
        self.responses = responses
        self.calls: list[tuple[str, dict]] = []
        super().__init__(self, "")


class FakeHttpError(Exception):
    """Has the same shape as googleapiclient.errors.HttpError."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.resp = type("Resp", (), {"status": status})()
        self.content = json.dumps({"error": {"message": message}}).encode()
