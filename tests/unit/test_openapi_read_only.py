# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
The generated OpenAPI spec must never describe a write operation.

This is the machine-readable face of the read-only guarantee. A human reading
a wrong sentence in the docs loses a minute; an agent or a codegen tool
reading `post:` in a spec builds a client around an operation that can only
ever return 405.

Until 2026-12-14 the spec emitted post/put/delete whenever the row's
enabled_methods contained them, and the declaration form let you put them
there. The form no longer can, but rows declared before that date may still
hold a write verb, so the spec builder ignores the stored value rather than
trusting it. That is the case these tests pin.
"""
import inspect

from app.services.openapi_service import OpenAPIService

WRITE_VERBS = ("post", "put", "delete", "patch")


def _api(methods):
    return {
        "base_path": "/api/demo/orders/v1",
        "api_name": "orders",
        "version": 1,
        "enabled_methods": methods,
        "auth_type": "none",
        "allowed_columns": None,
        "schema_name": "public",
        "table_name": "orders",
    }


COLUMNS = [
    {"name": "id", "type": "integer", "nullable": False},
    {"name": "total", "type": "numeric", "nullable": True},
]


def _verbs(spec):
    found = set()
    for operations in spec.get("paths", {}).values():
        found |= {k.lower() for k in operations}
    return found


def test_get_only_declaration_yields_only_get():
    spec = OpenAPIService.generate_spec(_api(["GET"]), COLUMNS, "http://localhost:8000")
    assert _verbs(spec) == {"get"}


def test_stored_write_verbs_are_not_published():
    # A row written before the form stopped offering them.
    spec = OpenAPIService.generate_spec(_api(["GET", "POST", "PUT", "DELETE"]), COLUMNS, "http://localhost:8000")
    published = _verbs(spec)
    assert published == {"get"}, f"spec published write operations: {published}"


def test_write_verbs_alone_still_publish_nothing_writable():
    spec = OpenAPIService.generate_spec(_api(["POST", "DELETE"]), COLUMNS, "http://localhost:8000")
    assert not (_verbs(spec) & set(WRITE_VERBS))


def test_builder_has_no_write_operation_branches_left():
    # Belt and braces: the blocks that emitted them are gone, not bypassed,
    # so a future edit to `methods` cannot bring them back by accident.
    source = inspect.getsource(OpenAPIService.generate_spec)
    for verb in ("POST", "PUT", "DELETE"):
        assert f'"{verb}" in methods' not in source, f"{verb} branch still present"
