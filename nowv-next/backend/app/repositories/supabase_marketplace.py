from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from postgrest import SyncPostgrestClient
from postgrest.exceptions import APIError


class MarketplaceApplicationConflict(RuntimeError):
    """An application cannot be changed in its current state."""


class MarketplaceApplicationNotFound(RuntimeError):
    """An application does not exist or is no longer pending."""


class SupabaseMarketplaceRepository:
    """Database access for seller applications and manual verification."""

    TABLE = "nowv_marketplace_seller_applications"

    FIELDS = (
        "user_id,seller_type,shop_name,shop_description,legal_name,"
        "company_registration_number,country,city,business_address,"
        "contact_email,contact_phone,website_url,status,reviewer_notes,"
        "rejection_reason,reviewed_by,reviewed_at,created_at,updated_at"
    )

    def __init__(self, client: SyncPostgrestClient) -> None:
        self.client = client

    @staticmethod
    def _rows(response: Any, *, description: str) -> list[dict]:
        if not hasattr(response, "data"):
            raise RuntimeError("Supabase returned an invalid response.")
        data = response.data
        if not isinstance(data, list) or any(
            not isinstance(item, dict) for item in data
        ):
            raise RuntimeError(
                f"Supabase returned an invalid {description} result."
            )
        return data

    def get_application(self, user_id: str) -> dict | None:
        rows = self._rows(
            self.client.table(self.TABLE)
            .select(self.FIELDS)
            .eq("user_id", user_id)
            .limit(1)
            .execute(),
            description="seller application",
        )
        if len(rows) > 1:
            raise RuntimeError("Duplicate seller applications were returned.")
        return rows[0] if rows else None

    def create_application(self, *, user_id: str, values: dict) -> dict:
        payload = {**values, "user_id": user_id}
        try:
            rows = self._rows(
                self.client.table(self.TABLE)
                .insert(payload)
                .select(self.FIELDS)
                .execute(),
                description="created seller application",
            )
        except APIError as exc:
            if exc.code == "23505":
                raise MarketplaceApplicationConflict(
                    "A seller application already exists."
                ) from None
            raise

        if len(rows) != 1:
            raise RuntimeError(
                "Supabase did not confirm seller application creation."
            )
        return rows[0]

    def resubmit_application(
        self, *, user_id: str, values: dict
    ) -> dict:
        payload = {
            **values,
            "status": "pending",
            "reviewer_notes": None,
            "rejection_reason": None,
            "reviewed_by": None,
            "reviewed_at": None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        rows = self._rows(
            self.client.table(self.TABLE)
            .update(payload)
            .eq("user_id", user_id)
            .eq("status", "rejected")
            .select(self.FIELDS)
            .execute(),
            description="resubmitted seller application",
        )
        if len(rows) != 1:
            raise MarketplaceApplicationConflict(
                "Only rejected applications can be corrected and resubmitted."
            )
        return rows[0]

    def list_pending_applications(self, *, limit: int = 50) -> list[dict]:
        return self._rows(
            self.client.table(self.TABLE)
            .select(self.FIELDS)
            .eq("status", "pending")
            .order("created_at")
            .limit(limit)
            .execute(),
            description="pending seller applications",
        )

    def review_application(
        self,
        *,
        user_id: str,
        reviewer_id: str,
        status: str,
        reviewer_notes: str | None = None,
        rejection_reason: str | None = None,
    ) -> dict:
        reviewed_at = datetime.now(timezone.utc).isoformat()
        payload = {
            "status": status,
            "reviewer_notes": reviewer_notes,
            "rejection_reason": rejection_reason,
            "reviewed_by": reviewer_id,
            "reviewed_at": reviewed_at,
            "updated_at": reviewed_at,
        }

        rows = self._rows(
            self.client.table(self.TABLE)
            .update(payload)
            .eq("user_id", user_id)
            .eq("status", "pending")
            .select(self.FIELDS)
            .execute(),
            description="reviewed seller application",
        )
        if len(rows) != 1:
            raise MarketplaceApplicationNotFound(
                "Application not found or it has already been reviewed."
            )
        return rows[0]
