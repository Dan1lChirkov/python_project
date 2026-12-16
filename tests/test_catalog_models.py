from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Category, Product, ProductView, Promotion, Review, User

pytestmark = pytest.mark.anyio


async def test_category_name_is_unique(session: AsyncSession) -> None:
    """База не допускает категорий с одинаковым названием."""
    session.add_all([Category(name="Книги"), Category(name="Книги")])
    with pytest.raises(IntegrityError, match="UNIQUE"):
        await session.flush()


@pytest.mark.parametrize("price", [-1, 1.5])
async def test_price_requires_nonnegative_whole_units(
    session: AsyncSession, db_product: Product, price: int | float
) -> None:
    """Цена должна быть целой и неотрицательной."""
    db_product.price = price
    with pytest.raises(IntegrityError, match="ck_products_price"):
        await session.flush()


async def test_product_requires_existing_category(
    session: AsyncSession, db_product: Product
) -> None:
    """Товар должен ссылаться на существующую категорию."""
    db_product.category_id += 1
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        await session.flush()


async def test_product_and_review_links_survive_deactivation(
    session: AsyncSession, user: dict, db_product: Product
) -> None:
    """Снятый с продажи товар сохраняет связи с категорией и отзывами."""
    assert db_product.is_active is True
    db_product.is_active = False
    session.add(
        Review(
            product=db_product, user_id=user["id"], rating=5, text="Полезно"
        )
    )
    await session.commit()

    statement = select(Product).options(
        selectinload(Product.category),
        selectinload(Product.reviews).selectinload(Review.author),
    )
    saved = (await session.scalars(statement)).one()
    assert saved.category.name == "Книги"
    assert saved.is_active is False
    [review] = saved.reviews
    assert review.author.login == user["login"]
    assert review.rating == 5
    assert review.created_at.tzinfo == UTC


async def test_only_one_review_per_product_and_author(
    session: AsyncSession, user: dict, db_product: Product
) -> None:
    """Автор может оставить только один отзыв на товар."""
    for rating in (1, 5):
        session.add(
            Review(
                user_id=user["id"], product_id=db_product.id,
                rating=rating, text="Оценка",
            )
        )
    with pytest.raises(IntegrityError, match="UNIQUE"):
        await session.flush()


@pytest.mark.parametrize("rating", [0, 3.5, 6])
async def test_review_requires_integer_rating_from_one_to_five(
    session: AsyncSession, user: dict, db_product: Product, rating: int | float
) -> None:
    """Оценка должна быть целым числом от 1 до 5."""
    session.add(
        Review(
            user_id=user["id"], product_id=db_product.id,
            rating=rating, text="Оценка",
        )
    )
    with pytest.raises(IntegrityError, match="ck_reviews_rating"):
        await session.flush()


@pytest.mark.parametrize("missing", ["user_id", "product_id"])
async def test_review_requires_existing_author_and_product(
    session: AsyncSession, user: dict, db_product: Product, missing: str
) -> None:
    """База отклоняет отзыв, если нет автора или товара."""
    links = {"user_id": user["id"], "product_id": db_product.id}
    links[missing] += 1
    session.add(Review(**links, rating=1, text="Оценка"))
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        await session.flush()


async def test_only_one_view_per_user_and_product(
    session: AsyncSession, user: dict, db_product: Product
) -> None:
    """В истории пользователя хранится один просмотр каждого товара."""
    session.add_all(
        ProductView(user_id=user["id"], product_id=db_product.id)
        for _ in range(2)
    )
    with pytest.raises(IntegrityError, match="UNIQUE"):
        await session.flush()


@pytest.mark.parametrize("missing", ["user_id", "product_id"])
async def test_view_requires_existing_user_and_product(
    session: AsyncSession, user: dict, db_product: Product, missing: str
) -> None:
    """Для записи просмотра нужны и пользователь, и товар."""
    links = {"user_id": user["id"], "product_id": db_product.id}
    links[missing] += 1
    session.add(ProductView(**links))
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        await session.flush()


@pytest.mark.parametrize("parent", [User, Product])
async def test_deleting_view_parent_removes_history_entry(
    session: AsyncSession,
    user: dict,
    db_product: Product,
    parent: type[User] | type[Product],
) -> None:
    """Удаление товара или пользователя удаляет связанный просмотр."""
    session.add(ProductView(user_id=user["id"], product_id=db_product.id))
    await session.flush()
    parent_id = user["id"] if parent is User else db_product.id
    await session.execute(delete(parent).where(parent.id == parent_id))
    assert await session.scalar(select(ProductView)) is None


async def test_promotion_times_round_trip_in_utc(
    session: AsyncSession,
) -> None:
    """После сохранения даты акции возвращаются в UTC."""
    local = timezone(timedelta(hours=3))
    start = datetime(2026, 12, 13, 14, tzinfo=local)
    end = datetime(2026, 12, 13, 12, tzinfo=UTC)
    session.add(
        Promotion(
            title="Распродажа", description="Скидки на книги",
            starts_at=start, ends_at=end,
        )
    )
    await session.commit()

    saved = (await session.scalars(select(Promotion))).one()
    assert saved.starts_at == start.astimezone(UTC)
    assert saved.starts_at.tzinfo == UTC
    assert saved.ends_at == end


@pytest.mark.parametrize("duration", [0, -1])
async def test_promotion_end_must_follow_start(
    session: AsyncSession, duration: int
) -> None:
    """Акция должна заканчиваться позже начала."""
    start = datetime(2026, 12, 13, 14, tzinfo=UTC)
    session.add(
        Promotion(
            title="Распродажа", description="Скидки на книги",
            starts_at=start, ends_at=start + timedelta(hours=duration),
        )
    )
    with pytest.raises(IntegrityError, match="ck_promotions_period"):
        await session.flush()


async def test_promotion_requires_explicit_timezone(
    session: AsyncSession,
) -> None:
    """Даты акции без часового пояса отклоняются при записи."""
    session.add(
        Promotion(
            title="Распродажа", description="Скидки на книги",
            starts_at=datetime(2026, 12, 13, 10),
            ends_at=datetime(2026, 12, 13, 11, tzinfo=UTC),
        )
    )
    with pytest.raises(StatementError, match="timezone-aware"):
        await session.flush()
