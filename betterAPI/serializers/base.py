"""
The boundary where snake_case Python meets camelCase JSON.

Model fields were renamed to snake_case in this pass (`nameEn` -> `name_en`,
`courseCode` -> `course_code`, and so on). That rename had to wait until now:
the old views built response dictionaries straight out of model attributes, so
renaming a field would silently have renamed a key in every client's payload.

Serializers own the JSON contract now, which makes the two names independent.
Rather than writing `nameEn = CharField(source='name_en')` several hundred
times, `get_fields()` does it once: every field keeps its snake_case `source`
and is published under a camelCase name. It works in both directions, so
request bodies stay camelCase too.
"""

from rest_framework import serializers


def to_camel_case(name):
    head, *rest = name.split("_")
    return head + "".join(word[:1].upper() + word[1:] for word in rest)


class CamelCaseFields:
    def get_fields(self):
        fields = super().get_fields()
        renamed = {}
        for name, field in fields.items():
            camel = to_camel_case(name)
            if camel != name:
                # bind() would otherwise default source to the camelCase name
                # and look for an attribute that does not exist.
                if field.source is None:
                    field.source = name
                # SerializerMethodField derives its method from the *published*
                # name, which would send it looking for get_nameEn.
                if isinstance(field, serializers.SerializerMethodField):
                    if field.method_name is None:
                        field.method_name = f"get_{name}"
            renamed[camel] = field
        return renamed


class CamelCaseSerializer(CamelCaseFields, serializers.Serializer):
    """For response shapes assembled by a service, not read off a model."""


class CamelCaseModelSerializer(CamelCaseFields, serializers.ModelSerializer):
    pass
