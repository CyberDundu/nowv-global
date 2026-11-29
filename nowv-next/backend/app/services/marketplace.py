from __future__ import annotations

from typing import Protocol

from app.repositories.supabase_marketplace import (
    MarketplaceApplicationConflict,
    MarketplaceApplicationNotFound,
)


class MarketplaceError(Exception):
    """Base class for expected marketplace errors."""


class InvalidMarketplaceInputError(MarketplaceError):
    pass


class SellerApplicationConflictError(MarketplaceError):
    pass


class SellerApplicationNotFoundError(MarketplaceError):
    pass


class MarketplaceRepository(Protocol):
    def get_application(self, user_id: str) -> dict | None: ...
    def create_application(self, *, user_id: str, values: dict) -> dict: ...
    def resubmit_application(self, *, user_id: str, values: dict) -> dict: ...
    def list_pending_applications(self, *, limit: int = 50) -> list[dict]: ...
    def review_application(
        self,
        *,
        user_id: str,
        reviewer_id: str,
        status: str,
        reviewer_notes: str | None = None,
        rejection_reason: str | None = None,
    ) -> dict: ...


class MarketplaceService:
    """Seller application rules and manual verification workflow."""

    def __init__(self, repository: MarketplaceRepository) -> None:
        self.repository = repository

    @staticmethod
    def _clean(values: dict) -> dict:
        cleaned = {}
        for key, value in values.items():
            if isinstance(value, str):
                value = value.strip()
                if value == "":
                    value = None
            cleaned[key] = value

        required = (
            "seller_type",
            "shop_name",
            "legal_name",
            "country",
        )
        if any(not cleaned.get(key) for key in required):
            raise InvalidMarketplaceInputError(
                "Seller type, shop name, legal name and country are required."
            )

        if cleaned["seller_type"] not in {"individual", "company"}:
            raise InvalidMarketplaceInputError("Invalid seller type.")

        if (
            cleaned["seller_type"] == "company"
            and not cleaned.get("company_registration_number")
        ):
            raise InvalidMarketplaceInputError(
                "Company registration number is required for companies."
            )
        return cleaned

    def get_my_application(self, *, user_id: str) -> dict | None:
        return self.repository.get_application(user_id)

    def submit_application(self, *, user_id: str, values: dict) -> dict:
        cleaned = self._clean(values)
        existing = self.repository.get_application(user_id)

        if existing is None:
            try:
                return self.repository.create_application(
                    user_id=user_id,
                    values=cleaned,
                )
            except MarketplaceApplicationConflict as exc:
                raise SellerApplicationConflictError(str(exc)) from exc

        if existing.get("status") != "rejected":
            raise SellerApplicationConflictError(
                "Only rejected applications can be corrected and resubmitted."
            )

        try:
            return self.repository.resubmit_application(
                user_id=user_id,
                values=cleaned,
            )
        except MarketplaceApplicationConflict as exc:
            raise SellerApplicationConflictError(str(exc)) from exc

    def list_pending(self, *, limit: int = 50) -> list[dict]:
        return self.repository.list_pending_applications(limit=limit)

    def approve(
        self,
        *,
        user_id: str,
        reviewer_id: str,
        reviewer_notes: str | None = None,
    ) -> dict:
        return self._review(
            user_id=user_id,
            reviewer_id=reviewer_id,
            status="approved",
            reviewer_notes=reviewer_notes,
        )

    def reject(
        self,
        *,
        user_id: str,
        reviewer_id: str,
        rejection_reason: str,
        reviewer_notes: str | None = None,
    ) -> dict:
        reason = rejection_reason.strip()
        if not reason:
            raise InvalidMarketplaceInputError(
                "A rejection reason is required."
            )
        return self._review(
            user_id=user_id,
            reviewer_id=reviewer_id,
            status="rejected",
            reviewer_notes=reviewer_notes,
            rejection_reason=reason,
        )

    def _review(
        self,
        *,
        user_id: str,
        reviewer_id: str,
        status: str,
        reviewer_notes: str | None = None,
        rejection_reason: str | None = None,
    ) -> dict:
        try:
            return self.repository.review_application(
                user_id=user_id,
                reviewer_id=reviewer_id,
                status=status,
                reviewer_notes=(
                    reviewer_notes.strip() or None
                    if reviewer_notes is not None else None
                ),
                rejection_reason=rejection_reason,
            )
        except MarketplaceApplicationNotFound as exc:
            raise SellerApplicationNotFoundError(str(exc)) from exc
