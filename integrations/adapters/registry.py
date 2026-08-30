from integrations.adapters.base import (
    AdapterDefinition,
    AdapterNotFoundError,
    DuplicateAdapterError,
)


class AdapterRegistry:
    def __init__(self):
        self._definitions = {}

    def register(self, definition):
        if not isinstance(definition, AdapterDefinition):
            raise TypeError('Adapter harus didaftarkan menggunakan AdapterDefinition.')
        if definition.code in self._definitions:
            raise DuplicateAdapterError(f"Adapter '{definition.code}' sudah terdaftar.")
        self._definitions[definition.code] = definition
        return definition

    def get(self, provider_code):
        normalized_code = (provider_code or '').strip().lower()
        try:
            return self._definitions[normalized_code]
        except KeyError as exc:
            raise AdapterNotFoundError(
                f"Adapter '{normalized_code}' belum terpasang."
            ) from exc

    def create(self, provider_code, **kwargs):
        return self.get(provider_code).factory(**kwargs)

    def all(self):
        return tuple(self._definitions[key] for key in sorted(self._definitions))


adapter_registry = AdapterRegistry()
