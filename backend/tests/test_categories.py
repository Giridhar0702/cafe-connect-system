"""Automated test suite for administrator and public food category management.

Uses in-memory mocked database operations and mocked Psycopg connections so zero
records are created, modified, or deleted in the live Supabase database.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import psycopg

from backend.core import config
from backend.core.config import AuthConfig
from backend.core.exceptions import (
    CategoryInUseError,
    CategoryNotFoundError,
    DuplicateCategoryNameError,
    InvalidCategoryReorderError,
)
from backend.core.security import generate_session_token, hash_session_token
from backend.db.connection import get_db_connection
from backend.main import create_app
from backend.modules.auth import repository as auth_repository
from backend.modules.auth.router import CSRF_HEADER_NAME
from backend.modules.categories import repository as category_repository

TRUSTED_ORIGIN = "http://localhost:5173"


class FakeInMemoryCategoryDB:
    """In-memory backing store simulating public.food_categories and public.food_items."""

    def __init__(self) -> None:
        self.categories: dict[UUID, dict] = {}
        self.food_items: dict[UUID, dict] = {}

    def add_category(
        self,
        *,
        name: str,
        display_order: int | None = None,
    ) -> UUID:
        now = datetime.now(timezone.utc)
        cat_id = uuid4()
        order = (
            display_order
            if display_order is not None
            else (
                max(
                    (c["display_order"] for c in self.categories.values()),
                    default=0,
                )
                + 1
            )
        )
        self.categories[cat_id] = {
            "id": cat_id,
            "name": name,
            "display_order": order,
            "created_at": now,
            "updated_at": now,
        }
        return cat_id

    def add_food_item(
        self,
        *,
        name: str,
        category_id: UUID | None,
        is_active: bool = True,
    ) -> UUID:
        food_id = uuid4()
        self.food_items[food_id] = {
            "id": food_id,
            "name": name,
            "category_id": category_id,
            "is_active": is_active,
        }
        return food_id

    def _sorted_categories(self) -> list[dict]:
        return sorted(
            self.categories.values(),
            key=lambda c: (c["display_order"], c["created_at"], str(c["id"])),
        )

    def _count_foods(self, category_id: UUID, *, active_only: bool) -> int:
        return sum(
            1
            for item in self.food_items.values()
            if item["category_id"] == category_id
            and (not active_only or item["is_active"])
        )

    def list_admin_categories(
        self,
    ) -> list[category_repository.AdminCategoryRecord]:
        return [
            category_repository.AdminCategoryRecord(
                id=c["id"],
                name=c["name"],
                display_order=c["display_order"],
                food_count=self._count_foods(c["id"], active_only=False),
                created_at=c["created_at"],
                updated_at=c["updated_at"],
            )
            for c in self._sorted_categories()
        ]

    def list_public_categories(
        self,
    ) -> list[category_repository.PublicCategoryRecord]:
        return [
            category_repository.PublicCategoryRecord(
                id=c["id"],
                name=c["name"],
                display_order=c["display_order"],
                food_count=self._count_foods(c["id"], active_only=True),
            )
            for c in self._sorted_categories()
        ]

    def create_category(
        self, *, name: str
    ) -> category_repository.AdminCategoryRecord:
        if any(
            c["name"].lower() == name.lower() for c in self.categories.values()
        ):
            raise DuplicateCategoryNameError()

        cat_id = self.add_category(name=name)
        c = self.categories[cat_id]
        return category_repository.AdminCategoryRecord(
            id=c["id"],
            name=c["name"],
            display_order=c["display_order"],
            food_count=0,
            created_at=c["created_at"],
            updated_at=c["updated_at"],
        )

    def update_category(
        self, *, category_id: UUID, name: str
    ) -> category_repository.AdminCategoryRecord:
        if category_id not in self.categories:
            raise CategoryNotFoundError()

        if any(
            cid != category_id and c["name"].lower() == name.lower()
            for cid, c in self.categories.items()
        ):
            raise DuplicateCategoryNameError()

        cat = self.categories[category_id]
        cat["name"] = name
        cat["updated_at"] = datetime.now(timezone.utc)
        return category_repository.AdminCategoryRecord(
            id=cat["id"],
            name=cat["name"],
            display_order=cat["display_order"],
            food_count=self._count_foods(category_id, active_only=False),
            created_at=cat["created_at"],
            updated_at=cat["updated_at"],
        )

    def delete_category(self, category_id: UUID) -> None:
        if category_id not in self.categories:
            raise CategoryNotFoundError()

        if self._count_foods(category_id, active_only=False) > 0:
            raise CategoryInUseError()

        deleted_order = self.categories[category_id]["display_order"]
        del self.categories[category_id]
        for cat in self.categories.values():
            if cat["display_order"] > deleted_order:
                cat["display_order"] -= 1

    def reorder_categories(
        self, category_ids: list[UUID]
    ) -> list[category_repository.AdminCategoryRecord]:
        if len(set(category_ids)) != len(category_ids):
            raise InvalidCategoryReorderError(
                "Category reorder request must not contain duplicate category IDs."
            )

        if set(category_ids) != set(self.categories.keys()):
            raise InvalidCategoryReorderError(
                "Category reorder request must include every existing category ID exactly once."
            )

        now = datetime.now(timezone.utc)
        for index, cat_id in enumerate(category_ids, start=1):
            self.categories[cat_id]["display_order"] = index
            self.categories[cat_id]["updated_at"] = now

        return self.list_admin_categories()


class CategoryAPITests(unittest.TestCase):
    """End-to-end FastAPI tests for admin and public category endpoints."""

    def setUp(self) -> None:
        self.fake_db = FakeInMemoryCategoryDB()
        self.cat_meals = self.fake_db.add_category(name="Meals")
        self.cat_biryani = self.fake_db.add_category(name="Biryanis")
        self.cat_empty = self.fake_db.add_category(name="Desserts")

        # Meals has 2 active + 1 inactive = 3 total (admin), 2 active (public)
        self.fake_db.add_food_item(
            name="Veg Meals", category_id=self.cat_meals, is_active=True
        )
        self.fake_db.add_food_item(
            name="Fish Meals", category_id=self.cat_meals, is_active=True
        )
        self.fake_db.add_food_item(
            name="Seasonal Meals", category_id=self.cat_meals, is_active=False
        )
        # Biryanis has 0 active + 1 inactive = 1 total (admin), 0 active (public)
        self.fake_db.add_food_item(
            name="Mutton Biryani", category_id=self.cat_biryani, is_active=False
        )

        # Configure valid, expired, revoked, and disabled-admin sessions
        now = datetime.now(timezone.utc)
        self.active_admin_id = uuid4()
        self.disabled_admin_id = uuid4()
        self.sessions: dict[str, auth_repository.AdminSessionWithAdminRecord] = {}

        def register_session(
            *,
            admin_id: UUID,
            username: str,
            is_active: bool,
            expires_delta: timedelta,
            revoked_at: datetime | None = None,
        ) -> str:
            raw_token = generate_session_token()
            token_hash = hash_session_token(raw_token)
            self.sessions[token_hash] = auth_repository.AdminSessionWithAdminRecord(
                session_id=uuid4(),
                admin_id=admin_id,
                created_at=now - timedelta(hours=1),
                expires_at=now + expires_delta,
                revoked_at=revoked_at,
                admin_username=username,
                admin_is_active=is_active,
            )
            return raw_token

        self.valid_token = register_session(
            admin_id=self.active_admin_id,
            username="CafeAdmin",
            is_active=True,
            expires_delta=timedelta(hours=7),
        )
        self.expired_token = register_session(
            admin_id=self.active_admin_id,
            username="CafeAdmin",
            is_active=True,
            expires_delta=-timedelta(seconds=5),
        )
        self.revoked_token = register_session(
            admin_id=self.active_admin_id,
            username="CafeAdmin",
            is_active=True,
            expires_delta=timedelta(hours=7),
            revoked_at=now - timedelta(minutes=1),
        )
        self.disabled_admin_token = register_session(
            admin_id=self.disabled_admin_id,
            username="DisabledAdmin",
            is_active=False,
            expires_delta=timedelta(hours=7),
        )

        self.test_auth_config = AuthConfig(
            session_lifetime_hours=8,
            cookie_secure=True,
            trusted_origins=(TRUSTED_ORIGIN,),
        )

        self.patchers = [
            patch.object(config, "auth_config", self.test_auth_config),
            patch.object(
                auth_repository,
                "get_admin_session_by_token_hash",
                side_effect=lambda h: self.sessions.get(h),
            ),
            patch.object(
                category_repository,
                "list_admin_categories",
                side_effect=self.fake_db.list_admin_categories,
            ),
            patch.object(
                category_repository,
                "list_public_categories",
                side_effect=self.fake_db.list_public_categories,
            ),
            patch.object(
                category_repository,
                "create_category",
                side_effect=self.fake_db.create_category,
            ),
            patch.object(
                category_repository,
                "update_category",
                side_effect=self.fake_db.update_category,
            ),
            patch.object(
                category_repository,
                "delete_category",
                side_effect=self.fake_db.delete_category,
            ),
            patch.object(
                category_repository,
                "reorder_categories",
                side_effect=self.fake_db.reorder_categories,
            ),
        ]
        for p in self.patchers:
            p.start()

        self.client = TestClient(create_app(), base_url="https://testserver")

    def tearDown(self) -> None:
        for p in reversed(self.patchers):
            p.stop()

    def _authenticate(self, token: str | None = None) -> None:
        self.client.cookies.clear()
        self.client.cookies.set(
            "admin_session",
            token if token is not None else self.valid_token,
            path="/api/v1/admin",
        )

    def _csrf_headers(self, origin: str = TRUSTED_ORIGIN) -> dict[str, str]:
        return {"Origin": origin, CSRF_HEADER_NAME: "1"}

    def test_admin_list_returns_all_categories_and_total_food_counts(self) -> None:
        self._authenticate()
        resp = self.client.get("/api/v1/admin/categories")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("cache-control"), "no-store")
        body = resp.json()
        self.assertEqual(body["total"], 3)
        self.assertEqual(
            [c["name"] for c in body["categories"]],
            ["Meals", "Biryanis", "Desserts"],
        )
        self.assertEqual(
            [c["display_order"] for c in body["categories"]],
            [1, 2, 3],
        )
        # Includes inactive dishes and zero-dish categories
        self.assertEqual(
            [c["food_count"] for c in body["categories"]],
            [3, 1, 0],
        )
        for cat in body["categories"]:
            self.assertIn("created_at", cat)
            self.assertIn("updated_at", cat)
            self.assertNotIn("is_active", cat)

    def test_public_list_returns_all_categories_with_active_food_counts_only(self) -> None:
        # No authentication cookie required
        self.client.cookies.clear()
        resp = self.client.get("/api/v1/categories")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(
            [c["name"] for c in body["categories"]],
            ["Meals", "Biryanis", "Desserts"],
        )
        # Meals: 2 active (excludes 1 inactive); Biryanis: 0 active; Desserts: 0 dishes
        self.assertEqual(
            [c["food_count"] for c in body["categories"]],
            [2, 0, 0],
        )
        for cat in body["categories"]:
            self.assertEqual(
                set(cat.keys()), {"id", "name", "display_order", "food_count"}
            )

    def test_create_category_trims_whitespace_and_assigns_next_display_order(self) -> None:
        self._authenticate()
        resp = self.client.post(
            "/api/v1/admin/categories",
            headers=self._csrf_headers(),
            json={"name": "   Hot Beverages   "},
        )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.headers.get("cache-control"), "no-store")
        body = resp.json()
        self.assertEqual(body["name"], "Hot Beverages")
        self.assertEqual(body["display_order"], 4)
        self.assertEqual(body["food_count"], 0)

    def test_create_category_rejects_invalid_and_duplicate_names(self) -> None:
        self._authenticate()

        for bad_name in ["", "     ", "x" * 101, "Bad\nName"]:
            resp = self.client.post(
                "/api/v1/admin/categories",
                headers=self._csrf_headers(),
                json={"name": bad_name},
            )
            self.assertEqual(resp.status_code, 422, f"Failed for {bad_name!r}")

        dup_resp = self.client.post(
            "/api/v1/admin/categories",
            headers=self._csrf_headers(),
            json={"name": "  mEaLs  "},
        )
        self.assertEqual(dup_resp.status_code, 409)
        self.assertEqual(dup_resp.headers.get("cache-control"), "no-store")

    def test_update_category_renames_and_preserves_id_order_and_food_count(self) -> None:
        self._authenticate()
        resp = self.client.patch(
            f"/api/v1/admin/categories/{self.cat_meals}",
            headers=self._csrf_headers(),
            json={"name": "  South Indian Meals  "},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["id"], str(self.cat_meals))
        self.assertEqual(body["name"], "South Indian Meals")
        self.assertEqual(body["display_order"], 1)
        self.assertEqual(body["food_count"], 3)

        # Case-insensitive duplicate conflict -> 409
        conflict_resp = self.client.patch(
            f"/api/v1/admin/categories/{self.cat_meals}",
            headers=self._csrf_headers(),
            json={"name": "BIRYANIS"},
        )
        self.assertEqual(conflict_resp.status_code, 409)

        # Nonexistent ID -> 404
        missing_resp = self.client.patch(
            f"/api/v1/admin/categories/{uuid4()}",
            headers=self._csrf_headers(),
            json={"name": "Nonexistent"},
        )
        self.assertEqual(missing_resp.status_code, 404)

    def test_delete_empty_category_succeeds_and_non_empty_returns_409(self) -> None:
        self._authenticate()

        # Non-empty category rejected with 409
        blocked = self.client.delete(
            f"/api/v1/admin/categories/{self.cat_meals}",
            headers=self._csrf_headers(),
        )
        self.assertEqual(blocked.status_code, 409)
        self.assertIn(self.cat_meals, self.fake_db.categories)

        # Empty category deleted cleanly with 204
        deleted = self.client.delete(
            f"/api/v1/admin/categories/{self.cat_empty}",
            headers=self._csrf_headers(),
        )
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(deleted.content, b"")
        self.assertNotIn(self.cat_empty, self.fake_db.categories)

        # Deleting missing ID -> 404
        missing = self.client.delete(
            f"/api/v1/admin/categories/{uuid4()}",
            headers=self._csrf_headers(),
        )
        self.assertEqual(missing.status_code, 404)

    def test_reorder_categories_persists_order_and_rejects_invalid_payloads(self) -> None:
        self._authenticate()

        # New valid order: Desserts, Meals, Biryanis
        new_order = [str(self.cat_empty), str(self.cat_meals), str(self.cat_biryani)]
        resp = self.client.patch(
            "/api/v1/admin/categories/reorder",
            headers=self._csrf_headers(),
            json={"category_ids": new_order},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("cache-control"), "no-store")
        body = resp.json()
        self.assertEqual(
            [c["id"] for c in body["categories"]],
            new_order,
        )
        self.assertEqual(
            [c["display_order"] for c in body["categories"]],
            [1, 2, 3],
        )

        # Subsequent GET reflects persisted order
        list_resp = self.client.get("/api/v1/admin/categories")
        self.assertEqual(
            [c["id"] for c in list_resp.json()["categories"]],
            new_order,
        )

        # Duplicate IDs -> 422
        dup_resp = self.client.patch(
            "/api/v1/admin/categories/reorder",
            headers=self._csrf_headers(),
            json={"category_ids": [str(self.cat_meals), str(self.cat_meals)]},
        )
        self.assertEqual(dup_resp.status_code, 422)

        # Missing ID -> 400
        missing_resp = self.client.patch(
            "/api/v1/admin/categories/reorder",
            headers=self._csrf_headers(),
            json={"category_ids": [str(self.cat_meals), str(self.cat_biryani)]},
        )
        self.assertEqual(missing_resp.status_code, 400)

        # Unknown ID -> 400
        unknown_resp = self.client.patch(
            "/api/v1/admin/categories/reorder",
            headers=self._csrf_headers(),
            json={
                "category_ids": [
                    str(self.cat_meals),
                    str(self.cat_biryani),
                    str(uuid4()),
                ]
            },
        )
        self.assertEqual(unknown_resp.status_code, 400)

    def test_admin_endpoints_reject_missing_expired_revoked_and_disabled_sessions(
        self,
    ) -> None:
        bad_tokens: list[str | None] = [
            None,
            "unknown-invalid-token",
            self.expired_token,
            self.revoked_token,
            self.disabled_admin_token,
        ]
        for token in bad_tokens:
            self.client.cookies.clear()
            if token is not None:
                self.client.cookies.set(
                    "admin_session", token, path="/api/v1/admin"
                )
            self.assertEqual(
                self.client.get("/api/v1/admin/categories").status_code, 401
            )
            self.assertEqual(
                self.client.post(
                    "/api/v1/admin/categories",
                    headers=self._csrf_headers(),
                    json={"name": "Test"},
                ).status_code,
                401,
            )
            self.assertEqual(
                self.client.patch(
                    "/api/v1/admin/categories/reorder",
                    headers=self._csrf_headers(),
                    json={"category_ids": [str(self.cat_meals)]},
                ).status_code,
                401,
            )
            self.assertEqual(
                self.client.patch(
                    f"/api/v1/admin/categories/{self.cat_meals}",
                    headers=self._csrf_headers(),
                    json={"name": "Renamed"},
                ).status_code,
                401,
            )
            self.assertEqual(
                self.client.delete(
                    f"/api/v1/admin/categories/{self.cat_empty}",
                    headers=self._csrf_headers(),
                ).status_code,
                401,
            )

    def test_write_endpoints_reject_missing_csrf_and_untrusted_origins(self) -> None:
        self._authenticate()
        bad_header_sets = [
            {"Origin": TRUSTED_ORIGIN},
            {"Origin": TRUSTED_ORIGIN, CSRF_HEADER_NAME: "0"},
            {"Origin": "https://evil.example.com", CSRF_HEADER_NAME: "1"},
            {"Origin": "null", CSRF_HEADER_NAME: "1"},
        ]
        for headers in bad_header_sets:
            self.assertEqual(
                self.client.post(
                    "/api/v1/admin/categories",
                    headers=headers,
                    json={"name": "Blocked"},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.patch(
                    "/api/v1/admin/categories/reorder",
                    headers=headers,
                    json={"category_ids": [str(self.cat_meals)]},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.patch(
                    f"/api/v1/admin/categories/{self.cat_meals}",
                    headers=headers,
                    json={"name": "Blocked"},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.delete(
                    f"/api/v1/admin/categories/{self.cat_empty}",
                    headers=headers,
                ).status_code,
                403,
            )

    def test_database_errors_return_503_without_leaking_details(self) -> None:
        self._authenticate()
        sensitive_error = psycopg.OperationalError(
            "connection failed to db.internal password=SuperSecretPassword"
        )
        with patch.object(
            category_repository,
            "list_admin_categories",
            side_effect=sensitive_error,
        ):
            with self.assertLogs(
                "backend.modules.categories.router", level="ERROR"
            ) as captured:
                resp = self.client.get("/api/v1/admin/categories")

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.headers.get("cache-control"), "no-store")
        self.assertNotIn("SuperSecretPassword", resp.text)
        self.assertNotIn("SuperSecretPassword", "\n".join(captured.output))

        with patch.object(
            category_repository,
            "list_public_categories",
            side_effect=sensitive_error,
        ):
            pub_resp = self.client.get("/api/v1/categories")
        self.assertEqual(pub_resp.status_code, 503)
        self.assertNotIn("SuperSecretPassword", pub_resp.text)


class CategoryRepositorySQLUnitTests(unittest.TestCase):
    """Unit tests verifying SQL queries, locking, constraint errors, and rollback."""

    def _mock_connection(self, mock_cursor: MagicMock) -> MagicMock:
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
        return mock_conn

    def test_admin_and_public_queries_use_left_join_and_active_filter(self) -> None:
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn = self._mock_connection(mock_cursor)

        @contextmanager
        def fake_conn():
            yield mock_conn

        with patch.object(
            category_repository, "get_db_connection", side_effect=fake_conn
        ):
            category_repository.list_admin_categories()
            admin_sql = mock_cursor.execute.call_args[0][0]
            self.assertIn("FROM public.food_categories AS c", admin_sql)
            self.assertIn("LEFT JOIN public.food_items AS f", admin_sql)
            self.assertIn("COUNT(f.id)::INTEGER AS food_count", admin_sql)
            self.assertNotIn("f.is_active", admin_sql)
            self.assertIn("ORDER BY c.display_order ASC", admin_sql)

            mock_cursor.execute.reset_mock()
            category_repository.list_public_categories()
            public_sql = mock_cursor.execute.call_args[0][0]
            self.assertIn("LEFT JOIN public.food_items AS f", public_sql)
            self.assertIn("AND f.is_active = TRUE", public_sql)
            self.assertIn("COUNT(f.id)::INTEGER AS food_count", public_sql)
            self.assertNotIn("WHERE f.is_active", public_sql)

    def test_create_category_handles_unique_violation(self) -> None:
        mock_cursor = MagicMock()
        mock_cursor.fetchone.side_effect = [None, (1,)]
        mock_cursor.execute.side_effect = [
            None,  # advisory lock
            None,  # duplicate check
            None,  # max display_order
            psycopg.errors.UniqueViolation("uq_food_categories_name"),
        ]
        mock_conn = self._mock_connection(mock_cursor)

        @contextmanager
        def fake_conn():
            yield mock_conn

        with patch.object(
            category_repository, "get_db_connection", side_effect=fake_conn
        ):
            with self.assertRaises(DuplicateCategoryNameError):
                category_repository.create_category(name="Meals")

    def test_delete_category_converts_fk_violation_to_category_in_use(self) -> None:
        cat_id = uuid4()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.side_effect = [(1,), (False,)]
        mock_cursor.execute.side_effect = [
            None,  # advisory lock
            None,  # SELECT display_order FOR UPDATE
            None,  # EXISTS check
            psycopg.errors.ForeignKeyViolation("food_items_category_id_fkey"),
        ]
        mock_conn = self._mock_connection(mock_cursor)

        @contextmanager
        def fake_conn():
            yield mock_conn

        with patch.object(
            category_repository, "get_db_connection", side_effect=fake_conn
        ):
            with self.assertRaises(CategoryInUseError):
                category_repository.delete_category(cat_id)

    def test_reorder_rolls_back_entire_transaction_on_failure(self) -> None:
        cat_a, cat_b = uuid4(), uuid4()
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [(cat_a,), (cat_b,)]
        mock_cursor.execute.side_effect = [
            None,  # pg_advisory_xact_lock
            None,  # SELECT id ... FOR UPDATE
            psycopg.errors.CheckViolation("simulated reorder failure"),
        ]

        mock_conn = MagicMock()
        mock_conn.closed = False
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        with patch("backend.db.connection.psycopg.connect", return_value=mock_conn):
            with patch.object(
                category_repository, "get_db_connection", get_db_connection
            ):
                with self.assertRaises(psycopg.errors.CheckViolation):
                    category_repository.reorder_categories([cat_b, cat_a])

        # Verify advisory lock was used, commit never ran, rollback & close did
        first_sql = mock_cursor.execute.call_args_list[0][0][0]
        self.assertIn("pg_advisory_xact_lock", first_sql)
        mock_conn.commit.assert_not_called()
        mock_conn.rollback.assert_called_once()
        mock_conn.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
