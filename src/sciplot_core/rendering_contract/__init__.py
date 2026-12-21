"""Versioned visual contracts: immutable authority below theme and overrides."""

from .registry import COMPOSITION_CONTRACT_ID
from .projection import resolved_style_defaults, resolved_style_provenance, style_provenance
from .registry import contract_binding, contract_value, load_contract, require_binding
from .schema import binding_schema, rendering_contract_schema

__all__ = [
    "COMPOSITION_CONTRACT_ID",
    "binding_schema",
    "contract_binding",
    "contract_value",
    "load_contract",
    "rendering_contract_schema",
    "require_binding",
    "resolved_style_defaults",
    "resolved_style_provenance",
    "style_provenance",
]
