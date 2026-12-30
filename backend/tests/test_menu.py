"""Automated test suite for administrator food item management and public customer menu.

Uses in-memory mocked database operations and mocked Psycopg connections so zero
records are created, modified, or deleted in the live Supabase database.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import psycopg

from backend.core import config
from backend.core.config import AuthConfig
from backend.core.exceptions import (
    CategoryInUseError,
    FoodItemInUseError,
    FoodItemNotFoundError,
    InvalidCategoryReferenceError,
)
from backend.core.security import generate_session_token, hash_session_token
from backend.main import create_app
from backend.modules.auth import repository as auth_repository
from backend.modules.auth.router import CSRF_HEADER_NAME
from backend.modules.categories import repository as category_repository
from backend.modules.menu import repository as menu_repository

TRUSTED_ORIGIN = "http://localhost:5173"


class FakeInMemoryMenuDB:
    """In-memory backing store simulating public.food_categories and public.food_items."""

    def __init__(self) -> None:
        self.categories: dict[UUID, dict] = {}
        self.food_items: dict[UUID, dict] = {}
        self.referenced_food_ids: set[UUID] = set()

    def add_category(self, *, name: str, display_order: int | None = None) -> UUID:
        now = datetime.now(timezone.utc)
        cat_id = uuid4()
        order = (
            display_order
            if display_order is not None
            else (
                max((c["display_order"] for c in self.categories.values()), default=0)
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
        food_type: str = "veg",
        price: Decimal = Decimal("100.00"),
        description: str | None = None,
        image_url: str | None = None,
        is_active: bool = True,
    ) -> UUID:
        now = datetime.now(timezone.utc)
        food_id = uuid4()
        self.food_items[food_id] = {
            "id": food_id,
            "name": name,
            "category_id": category_id,
            "food_type": food_type,
            "price": price,
            "description": description,
            "image_url": image_url,
            "is_active": is_active,
            "created_at": now,
            "updated_at": now,
        }
        return food_id

    def _sorted_categories(self) -> list[dict]:
        return sorted(
            self.categories.values(),
            key=lambda c: (c["display_order"], c["created_at"], str(c["id"])),
        )

    def _to_admin_food_record(
        self, item: dict
    ) -> menu_repository.AdminFoodItemRecord:
        cat_id = item["category_id"]
        cat = self.categories.get(cat_id) if cat_id is not None else None
        return menu_repository.AdminFoodItemRecord(
            id=item["id"],
            name=item["name"],
            category_id=cat_id,
            category_name=cat["name"] if cat is not None else "Unassigned",
            food_type=item["food_type"],
            price=item["price"],
            description=item["description"],
            image_url=item["image_url"],
            is_active=item["is_active"],
            created_at=item["created_at"],
            updated_at=item["updated_at"],
        )

    def list_admin_food_items(self) -> list[menu_repository.AdminFoodItemRecord]:
        items = list(self.food_items.values())
        items.sort(
            key=lambda f: (
                (
                    (0, self.categories[f["category_id"]]["display_order"])
                    if f["category_id"] in self.categories
                    else (1, 0)
                ),
                f["created_at"],
                str(f["id"]),
            )
        )
        return [self._to_admin_food_record(item) for item in items]

    def get_admin_food_item_by_id(
        self, food_item_id: UUID
    ) -> menu_repository.AdminFoodItemRecord:
        item = self.food_items.get(food_item_id)
        if item is None:
            raise FoodItemNotFoundError()
        return self._to_admin_food_record(item)

    def create_food_item(
        self,
        *,
        name: str,
        category_id: UUID,
        food_type: str,
        price: Decimal,
        description: str | None,
        image_url: str | None,
        is_active: bool,
    ) -> menu_repository.AdminFoodItemRecord:
        if category_id not in self.categories:
            raise InvalidCategoryReferenceError()
        food_id = self.add_food_item(
            name=name,
            category_id=category_id,
            food_type=food_type,
            price=price,
            description=description,
            image_url=image_url,
            is_active=is_active,
        )
        return self._to_admin_food_record(self.food_items[food_id])

    def update_food_item(
        self, food_item_id: UUID, updates: dict
    ) -> menu_repository.AdminFoodItemRecord:
        item = self.food_items.get(food_item_id)
        if item is None:
            raise FoodItemNotFoundError()
        if "category_id" in updates and updates["category_id"] not in self.categories:
            raise InvalidCategoryReferenceError()
        for key, value in updates.items():
            item[key] = value
        item["updated_at"] = datetime.now(timezone.utc)
        return self._to_admin_food_record(item)

    def update_food_item_availability(
        self, food_item_id: UUID, *, is_active: bool
    ) -> menu_repository.AdminFoodItemRecord:
        item = self.food_items.get(food_item_id)
        if item is None:
            raise FoodItemNotFoundError()
        item["is_active"] = is_active
        item["updated_at"] = datetime.now(timezone.utc)
        return self._to_admin_food_record(item)

    def delete_food_item(self, food_item_id: UUID) -> None:
        if food_item_id not in self.food_items:
            raise FoodItemNotFoundError()
        if food_item_id in self.referenced_food_ids:
            raise FoodItemInUseError()
        del self.food_items[food_item_id]

    def get_public_menu(self) -> list[menu_repository.PublicMenuCategoryRecord]:
        result: list[menu_repository.PublicMenuCategoryRecord] = []
        for cat in self._sorted_categories():
            cat_items = [
                f
                for f in self.food_items.values()
                if f["category_id"] == cat["id"] and f["is_active"]
            ]
            cat_items.sort(key=lambda f: (f["created_at"], str(f["id"])))
            result.append(
                menu_repository.PublicMenuCategoryRecord(
                    id=cat["id"],
                    name=cat["name"],
                    display_order=cat["display_order"],
                    items=[
                        menu_repository.PublicMenuFoodItemRecord(
                            id=f["id"],
                            name=f["name"],
                            food_type=f["food_type"],
                            price=f["price"],
                            description=f["description"],
                            image_url=f["image_url"],
                        )
                        for f in cat_items
                    ],
                )
            )
        return result

    def list_admin_categories(
        self,
    ) -> list[category_repository.AdminCategoryRecord]:
        return [
            category_repository.AdminCategoryRecord(
                id=c["id"],
                name=c["name"],
                display_order=c["display_order"],
                food_count=sum(
                    1
                    for f in self.food_items.values()
                    if f["category_id"] == c["id"]
                ),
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
                food_count=sum(
                    1
                    for f in self.food_items.values()
                    if f["category_id"] == c["id"] and f["is_active"]
                ),
            )
            for c in self._sorted_categories()
        ]

    def delete_category(self, category_id: UUID) -> None:
        if any(f["category_id"] == category_id for f in self.food_items.values()):
            raise CategoryInUseError()
        del self.categories[category_id]


class MenuAndFoodItemsAPITests(unittest.TestCase):
    """End-to-end API tests covering admin food CRUD, category counts, and public menu."""

    def setUp(self) -> None:
        self.fake_db = FakeInMemoryMenuDB()
        self.cat_meals = self.fake_db.add_category(name="Meals", display_order=1)
        self.cat_biryani = self.fake_db.add_category(name="Biryanis", display_order=2)
        self.cat_empty = self.fake_db.add_category(name="Desserts", display_order=3)

        self.food_veg = self.fake_db.add_food_item(
            name="Veg Meals",
            category_id=self.cat_meals,
            food_type="veg",
            price=Decimal("157.00"),
            description="Traditional South Indian meals",
            is_active=True,
        )
        self.food_inactive = self.fake_db.add_food_item(
            name="Special Thali",
            category_id=self.cat_meals,
            food_type="non_veg",
            price=Decimal("249.50"),
            is_active=False,
        )
        self.food_unassigned = self.fake_db.add_food_item(
            name="Legacy Dish",
            category_id=None,
            food_type="egg",
            price=Decimal("80.00"),
            is_active=True,
        )

        now = datetime.now(timezone.utc)
        self.sessions: dict[str, auth_repository.AdminSessionWithAdminRecord] = {}
        admin_id = uuid4()

        def make_session(
            *,
            is_active: bool = True,
            expires_delta: timedelta = timedelta(hours=7),
            revoked_at: datetime | None = None,
        ) -> str:
            raw = generate_session_token()
            self.sessions[hash_session_token(raw)] = (
                auth_repository.AdminSessionWithAdminRecord(
                    session_id=uuid4(),
                    admin_id=admin_id,
                    created_at=now - timedelta(hours=1),
                    expires_at=now + expires_delta,
                    revoked_at=revoked_at,
                    admin_username="CafeAdmin",
                    admin_is_active=is_active,
                )
            )
            return raw

        self.valid_token = make_session()
        self.expired_token = make_session(expires_delta=-timedelta(seconds=5))
        self.revoked_token = make_session(revoked_at=now - timedelta(minutes=1))
        self.disabled_token = make_session(is_active=False)

        self.patchers = [
            patch.object(
                config,
                "auth_config",
                AuthConfig(
                    session_lifetime_hours=8,
                    cookie_secure=True,
                    trusted_origins=(TRUSTED_ORIGIN,),
                ),
            ),
            patch.object(
                auth_repository,
                "get_admin_session_by_token_hash",
                side_effect=lambda h: self.sessions.get(h),
            ),
            patch.object(
                menu_repository,
                "list_admin_food_items",
                side_effect=self.fake_db.list_admin_food_items,
            ),
            patch.object(
                menu_repository,
                "get_admin_food_item_by_id",
                side_effect=self.fake_db.get_admin_food_item_by_id,
            ),
            patch.object(
                menu_repository,
                "create_food_item",
                side_effect=self.fake_db.create_food_item,
            ),
            patch.object(
                menu_repository,
                "update_food_item",
                side_effect=self.fake_db.update_food_item,
            ),
            patch.object(
                menu_repository,
                "update_food_item_availability",
                side_effect=self.fake_db.update_food_item_availability,
            ),
            patch.object(
                menu_repository,
                "delete_food_item",
                side_effect=self.fake_db.delete_food_item,
            ),
            patch.object(
                menu_repository,
                "get_public_menu",
                side_effect=self.fake_db.get_public_menu,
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
                "delete_category",
                side_effect=self.fake_db.delete_category,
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

    def _csrf(self, origin: str = TRUSTED_ORIGIN) -> dict[str, str]:
        return {"Origin": origin, CSRF_HEADER_NAME: "1"}

    def test_list_admin_food_items_includes_inactive_and_unassigned_legacy_items(
        self,
    ) -> None:
        self._authenticate()
        resp = self.client.get("/api/v1/admin/food-items")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("cache-control"), "no-store")
        body = resp.json()
        self.assertEqual(body["total"], 3)
        names = [item["name"] for item in body["items"]]
        self.assertEqual(names, ["Veg Meals", "Special Thali", "Legacy Dish"])
        self.assertEqual(body["items"][0]["price"], "157.00")
        self.assertEqual(body["items"][1]["is_active"], False)
        self.assertIsNone(body["items"][2]["category_id"])
        self.assertEqual(body["items"][2]["category_name"], "Unassigned")

    def test_create_food_item_validates_inputs_and_updates_category_counts(
        self,
    ) -> None:
        self._authenticate()
        resp = self.client.post(
            "/api/v1/admin/food-items",
            headers=self._csrf(),
            json={
                "name": "  Curd Rice  ",
                "category_id": str(self.cat_meals),
                "food_type": "veg",
                "price": "104.00",
                "description": "  Traditional curd rice  ",
                "image_url": "https://example.com/curd-rice.jpg",
                "is_active": True,
            },
        )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.headers.get("cache-control"), "no-store")
        created = resp.json()
        self.assertEqual(created["name"], "Curd Rice")
        self.assertEqual(created["category_name"], "Meals")
        self.assertEqual(created["price"], "104.00")
        self.assertEqual(created["description"], "Traditional curd rice")
        self.assertEqual(created["is_active"], True)

        # Admin category count for Meals increased to 3 (2 active + 1 inactive)
        admin_cats = self.client.get("/api/v1/admin/categories").json()["categories"]
        meals_admin = next(c for c in admin_cats if c["id"] == str(self.cat_meals))
        self.assertEqual(meals_admin["food_count"], 3)

        # Public category count for Meals increased to 2 (active only)
        pub_cats = self.client.get("/api/v1/categories").json()["categories"]
        meals_pub = next(c for c in pub_cats if c["id"] == str(self.cat_meals))
        self.assertEqual(meals_pub["food_count"], 2)

        # Invalid category -> 400
        bad_cat = self.client.post(
            "/api/v1/admin/food-items",
            headers=self._csrf(),
            json={
                "name": "Orphan Dish",
                "category_id": str(uuid4()),
                "food_type": "veg",
                "price": "50.00",
            },
        )
        self.assertEqual(bad_cat.status_code, 400)

        # Validation failures -> 422
        invalid_payloads = [
            {"name": "   ", "category_id": str(self.cat_meals), "food_type": "veg", "price": "10.00"},
            {"name": "x" * 201, "category_id": str(self.cat_meals), "food_type": "veg", "price": "10.00"},
            {"name": "Bad Type", "category_id": str(self.cat_meals), "food_type": "vegan", "price": "10.00"},
            {"name": "Neg Price", "category_id": str(self.cat_meals), "food_type": "veg", "price": "-1.00"},
            {"name": "3 Dec", "category_id": str(self.cat_meals), "food_type": "veg", "price": "10.123"},
            {"name": "Bad URL", "category_id": str(self.cat_meals), "food_type": "veg", "price": "10.00", "image_url": "javascript:alert(1)"},
            {"name": "Too Big", "category_id": str(self.cat_meals), "food_type": "veg", "price": "100000000.00"},
        ]
        for payload in invalid_payloads:
            bad = self.client.post(
                "/api/v1/admin/food-items",
                headers=self._csrf(),
                json=payload,
            )
            self.assertEqual(bad.status_code, 422, f"Expected 422 for {payload}")

    def test_update_food_item_partial_patch_and_move_category_updates_counts(
        self,
    ) -> None:
        self._authenticate()

        # Partial PATCH preserves omitted fields and clears optional description
        resp = self.client.patch(
            f"/api/v1/admin/food-items/{self.food_veg}",
            headers=self._csrf(),
            json={
                "category_id": str(self.cat_biryani),
                "price": "165.50",
                "description": None,
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["name"], "Veg Meals")
        self.assertEqual(body["category_id"], str(self.cat_biryani))
        self.assertEqual(body["category_name"], "Biryanis")
        self.assertEqual(body["price"], "165.50")
        self.assertIsNone(body["description"])

        # Both category counts updated dynamically
        admin_cats = {
            c["id"]: c["food_count"]
            for c in self.client.get("/api/v1/admin/categories").json()["categories"]
        }
        self.assertEqual(admin_cats[str(self.cat_meals)], 1)  # only Special Thali left
        self.assertEqual(admin_cats[str(self.cat_biryani)], 1)  # Veg Meals moved here

        # Explicit null for required field -> 422
        null_required = self.client.patch(
            f"/api/v1/admin/food-items/{self.food_veg}",
            headers=self._csrf(),
            json={"name": None},
        )
        self.assertEqual(null_required.status_code, 422)

        # Empty PATCH -> 422
        empty_patch = self.client.patch(
            f"/api/v1/admin/food-items/{self.food_veg}",
            headers=self._csrf(),
            json={},
        )
        self.assertEqual(empty_patch.status_code, 422)

        # Nonexistent ID -> 404
        missing = self.client.patch(
            f"/api/v1/admin/food-items/{uuid4()}",
            headers=self._csrf(),
            json={"name": "Nope"},
        )
        self.assertEqual(missing.status_code, 404)

    def test_availability_toggle_updates_public_menu_and_counts(self) -> None:
        self._authenticate()
        resp = self.client.patch(
            f"/api/v1/admin/food-items/{self.food_veg}/availability",
            headers=self._csrf(),
            json={"is_active": False},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["is_active"])

        # Admin category count still includes inactive item
        admin_cats = {
            c["id"]: c["food_count"]
            for c in self.client.get("/api/v1/admin/categories").json()["categories"]
        }
        self.assertEqual(admin_cats[str(self.cat_meals)], 2)

        # Public menu & public category count exclude inactive item
        menu = self.client.get("/api/v1/menu").json()["categories"]
        meals_menu = next(c for c in menu if c["id"] == str(self.cat_meals))
        self.assertEqual(meals_menu["food_count"], 0)
        self.assertEqual(meals_menu["items"], [])

    def test_delete_food_item_safely_and_block_referenced_items(self) -> None:
        self._authenticate()

        # Deleting category containing food items returns 409
        cat_del = self.client.delete(
            f"/api/v1/admin/categories/{self.cat_meals}",
            headers=self._csrf(),
        )
        self.assertEqual(cat_del.status_code, 409)

        # Referenced food item blocked with 409
        self.fake_db.referenced_food_ids.add(self.food_veg)
        blocked = self.client.delete(
            f"/api/v1/admin/food-items/{self.food_veg}",
            headers=self._csrf(),
        )
        self.assertEqual(blocked.status_code, 409)
        self.assertIn(self.food_veg, self.fake_db.food_items)

        # Unreferenced food item deleted with 204 and count decrements
        deleted = self.client.delete(
            f"/api/v1/admin/food-items/{self.food_inactive}",
            headers=self._csrf(),
        )
        self.assertEqual(deleted.status_code, 204)
        admin_cats = {
            c["id"]: c["food_count"]
            for c in self.client.get("/api/v1/admin/categories").json()["categories"]
        }
        self.assertEqual(admin_cats[str(self.cat_meals)], 1)

        # Nonexistent food item -> 404
        missing = self.client.delete(
            f"/api/v1/admin/food-items/{uuid4()}",
            headers=self._csrf(),
        )
        self.assertEqual(missing.status_code, 404)

    def test_public_menu_excludes_inactive_and_unassigned_and_keeps_empty_categories(
        self,
    ) -> None:
        self.client.cookies.clear()
        resp = self.client.get("/api/v1/menu")
        self.assertEqual(resp.status_code, 200)
        cats = resp.json()["categories"]
        self.assertEqual([c["name"] for c in cats], ["Meals", "Biryanis", "Desserts"])
        self.assertEqual([c["display_order"] for c in cats], [1, 2, 3])
        self.assertEqual(cats[0]["food_count"], 1)
        self.assertEqual([i["name"] for i in cats[0]["items"]], ["Veg Meals"])
        self.assertEqual(cats[0]["items"][0]["price"], "157.00")
        self.assertEqual(cats[1]["food_count"], 0)
        self.assertEqual(cats[1]["items"], [])
        self.assertEqual(cats[2]["food_count"], 0)
        self.assertEqual(cats[2]["items"], [])
        # Admin-only fields omitted
        self.assertNotIn("created_at", cats[0])
        self.assertNotIn("is_active", cats[0]["items"][0])

    def test_admin_endpoints_enforce_auth_csrf_and_hide_db_errors(self) -> None:
        for bad_token in [None, "invalid", self.expired_token, self.revoked_token, self.disabled_token]:
            self.client.cookies.clear()
            if bad_token is not None:
                self.client.cookies.set(
                    "admin_session", bad_token, path="/api/v1/admin"
                )
            self.assertEqual(
                self.client.get("/api/v1/admin/food-items").status_code, 401
            )
            self.assertEqual(
                self.client.get(
                    f"/api/v1/admin/food-items/{self.food_veg}"
                ).status_code,
                401,
            )
            self.assertEqual(
                self.client.post(
                    "/api/v1/admin/food-items",
                    headers=self._csrf(),
                    json={
                        "name": "X",
                        "category_id": str(self.cat_meals),
                        "food_type": "veg",
                        "price": "10.00",
                    },
                ).status_code,
                401,
            )
            self.assertEqual(
                self.client.patch(
                    f"/api/v1/admin/food-items/{self.food_veg}/availability",
                    headers=self._csrf(),
                    json={"is_active": False},
                ).status_code,
                401,
            )
            self.assertEqual(
                self.client.delete(
                    f"/api/v1/admin/food-items/{self.food_veg}",
                    headers=self._csrf(),
                ).status_code,
                401,
            )

        # Missing CSRF / untrusted origin -> 403
        self._authenticate()
        for headers in [
            {"Origin": TRUSTED_ORIGIN},
            {"Origin": "https://evil.example.com", CSRF_HEADER_NAME: "1"},
        ]:
            self.assertEqual(
                self.client.post(
                    "/api/v1/admin/food-items",
                    headers=headers,
                    json={
                        "name": "X",
                        "category_id": str(self.cat_meals),
                        "food_type": "veg",
                        "price": "10.00",
                    },
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.patch(
                    f"/api/v1/admin/food-items/{self.food_veg}",
                    headers=headers,
                    json={"name": "Y"},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.patch(
                    f"/api/v1/admin/food-items/{self.food_veg}/availability",
                    headers=headers,
                    json={"is_active": False},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.delete(
                    f"/api/v1/admin/food-items/{self.food_veg}",
                    headers=headers,
                ).status_code,
                403,
            )

        # DB failure -> 503 without leaking secrets
        sensitive_err = psycopg.OperationalError(
            "failed connecting with password=TopSecretMenuPassword"
        )
        with patch.object(
            menu_repository, "get_public_menu", side_effect=sensitive_err
        ):
            with self.assertLogs("backend.modules.menu.router", level="ERROR") as logs:
                err_resp = self.client.get("/api/v1/menu")
        self.assertEqual(err_resp.status_code, 503)
        self.assertNotIn("TopSecretMenuPassword", err_resp.text)
        self.assertNotIn("TopSecretMenuPassword", "\n".join(logs.output))


class MenuRepositorySQLUnitTests(unittest.TestCase):
    """Unit tests verifying raw SQL JOINs, FK handling, and stock-history delete guard."""

    def _mock_conn(self, cursor: MagicMock) -> MagicMock:
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cursor
        return conn

    def test_public_menu_and_admin_list_use_left_joins(self) -> None:
        cur = MagicMock()
        cur.fetchall.return_value = []
        conn = self._mock_conn(cur)

        @contextmanager
        def fake_conn():
            yield conn

        with patch.object(menu_repository, "get_db_connection", side_effect=fake_conn):
            menu_repository.list_admin_food_items()
            admin_sql = cur.execute.call_args[0][0]
            self.assertIn("LEFT JOIN public.food_categories AS c", admin_sql)
            self.assertIn("COALESCE(c.name, 'Unassigned')", admin_sql)

            cur.execute.reset_mock()
            menu_repository.get_public_menu()
            public_sql = cur.execute.call_args[0][0]
            self.assertIn("FROM public.food_categories AS c", public_sql)
            self.assertIn("LEFT JOIN public.food_items AS f", public_sql)
            self.assertIn("AND f.is_active = TRUE", public_sql)

    def test_create_converts_fk_violation_to_invalid_category(self) -> None:
        cur = MagicMock()
        cur.fetchone.return_value = ("Meals",)
        cur.execute.side_effect = [
            None,
            psycopg.errors.ForeignKeyViolation("food_items_category_id_fkey"),
        ]
        conn = self._mock_conn(cur)

        @contextmanager
        def fake_conn():
            yield conn

        with patch.object(menu_repository, "get_db_connection", side_effect=fake_conn):
            with self.assertRaises(InvalidCategoryReferenceError):
                menu_repository.create_food_item(
                    name="Dish",
                    category_id=uuid4(),
                    food_type="veg",
                    price=Decimal("50.00"),
                    description=None,
                    image_url=None,
                    is_active=True,
                )

    def test_delete_blocks_items_with_sold_stock_or_reservations(self) -> None:
        cur = MagicMock()
        cur.fetchone.side_effect = [(uuid4(),), (True,)]
        conn = self._mock_conn(cur)

        @contextmanager
        def fake_conn():
            yield conn

        with patch.object(menu_repository, "get_db_connection", side_effect=fake_conn):
            with self.assertRaises(FoodItemInUseError):
                menu_repository.delete_food_item(uuid4())

        exists_sql = cur.execute.call_args_list[1][0][0]
        self.assertIn("public.food_daily_stock", exists_sql)
        self.assertIn("public.food_stock_reservations", exists_sql)


if __name__ == "__main__":
    unittest.main()
