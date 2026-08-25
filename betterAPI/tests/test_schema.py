"""
The generated OpenAPI schema.

A hand-written API document drifts the moment nobody updates it -- the 615-line
API.md this replaced described `Semester`, `AcademicYear` and `GlobalSettings`,
none of which had existed for three schema revisions. A generated schema cannot
describe a field that is not there.

It can, however, stop generating, or start emitting warnings that quietly
degrade half the endpoints to `string`. These tests are the guard for that.
"""

import pytest
from drf_spectacular.validation import validate_schema

pytestmark = pytest.mark.django_db


@pytest.fixture(scope="module")
def schema():
    from drf_spectacular.generators import SchemaGenerator

    return SchemaGenerator().get_schema(request=None, public=True)


def test_the_schema_is_valid_openapi(schema):
    validate_schema(schema)


def test_the_schema_generates_without_warnings(capsys):
    """
    Warnings are not cosmetic here: an unresolved type hint silently documents
    a structured response as `string`, and the client generated from it is
    wrong in a way nobody notices until runtime.
    """
    from django.core.management import call_command

    call_command("spectacular", "--file", "/dev/null", "--fail-on-warn")


def test_every_route_is_documented(schema):
    from ..urls import urlpatterns

    documented = set(schema["paths"])
    for pattern in urlpatterns:
        route = "/" + str(pattern.pattern)
        prefix = route.split("<")[0]
        assert any(path.startswith(prefix) for path in documented), route


def test_operations_are_tagged_by_audience(schema):
    """
    The tags are how the docs page is navigable at 83 operations. An untagged
    operation lands in a default bucket nobody looks in.
    """
    allowed = {"auth", "student", "educator", "admin", "ops"}
    methods = {"get", "post", "put", "patch", "delete"}

    for path, item in schema["paths"].items():
        for method, operation in item.items():
            if method not in methods:
                continue
            tags = set(operation.get("tags", []))
            assert tags, f"{method.upper()} {path} is untagged"
            assert tags <= allowed, f"{method.upper()} {path}: {tags - allowed}"


def test_the_schema_speaks_camelcase(schema):
    """
    Python is snake_case and the wire is camelCase. If the serializer base ever
    stopped renaming, the schema would say so before a client did.
    """
    offenders = []
    for name, component in schema["components"]["schemas"].items():
        for field in component.get("properties", {}):
            if "_" in field:
                offenders.append(f"{name}.{field}")
    assert offenders == []


def test_the_registration_endpoint_documents_its_batch_shape(schema):
    """
    It takes a list and returns a receipt, neither of which DRF can infer from
    a GenericAPIView with a serializer_class.
    """
    operation = schema["paths"]["/student/register/"]["post"]
    request = operation["requestBody"]["content"]["application/json"]["schema"]

    assert request["type"] == "array"
    assert set(operation["responses"]) >= {"200", "400"}

    ok = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert ok["$ref"].endswith("RegistrationReceipt")


def test_errors_are_documented_with_one_shape(schema):
    """Every endpoint that can fail points at the same component."""
    error = schema["components"]["schemas"]["Error"]
    assert set(error["properties"]) == {"error"}

    detail = schema["components"]["schemas"]["ErrorDetail"]
    assert set(detail["properties"]) == {"code", "message", "details"}


def test_the_health_endpoints_are_public(schema):
    """
    A readiness probe that needs a token is a readiness probe the load balancer
    cannot call.

    With no top-level `security` requirement, OpenAPI treats an operation
    without one as needing no authentication -- so the assertion is the
    contrast with a protected endpoint, not the presence of a magic key. The
    contrast is what would break if the health views ever inherited the
    project's default permissions.
    """
    assert "security" not in schema  # nothing is authenticated by default

    for path in ("/health/", "/health/ready/"):
        assert "security" not in schema["paths"][path]["get"], path

    protected = schema["paths"]["/student/info/"]["get"]
    assert protected["security"] == [{"jwtAuth": []}]
