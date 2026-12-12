"""Delivery API. Installing an archive does not require a plotting runtime."""

from typing import TYPE_CHECKING, Any

from .contracts import (
    DELIVERY_BINDING_POLICY_LEGACY,
    DELIVERY_BINDING_POLICY_RESOLVED_PLAN,
    DELIVERY_PACKAGE_CONTRACT_VERSION,
)

if TYPE_CHECKING:
    from .package_builder import build_delivery_package
    from .package_validation import verify_delivery_package


def __getattr__(name: str) -> Any:
    if name == "build_delivery_package":
        from .package_builder import build_delivery_package

        return build_delivery_package
    if name == "verify_delivery_package":
        from .package_validation import verify_delivery_package

        return verify_delivery_package
    raise AttributeError(name)


__all__ = [
    "DELIVERY_PACKAGE_CONTRACT_VERSION",
    "DELIVERY_BINDING_POLICY_LEGACY",
    "DELIVERY_BINDING_POLICY_RESOLVED_PLAN",
    "build_delivery_package",
    "verify_delivery_package",
]
