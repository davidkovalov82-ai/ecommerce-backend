"""HTTP обработчици за Catalog (публични и вътрешни)."""

import contextlib
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.dependencies import (
    AdminUserDep,
    CatalogServiceDep,
    CurrentUserDep,
    DbSession,
    verify_internal_auth,
)
from app.models import ProductReview
from app.schemas import (
    ArchivedFilter,
    CategoryCreateRequest,
    CategoryResponse,
    CategoryUpdateRequest,
    FavoriteIdsResponse,
    FavoriteListResponse,
    FavoriteToggleResponse,
    MyReviewResponse,
    ProductBatchRequest,
    ProductCreateRequest,
    ProductInternalDetails,
    ProductListResponse,
    ProductResponse,
    ProductReviewListResponse,
    ProductSort,
    ProductUpdateRequest,
    ReviewCreateRequest,
    ReviewResponse,
    ReviewUpdateRequest,
    StockReleaseRequest,
    StockReleaseResponse,
    StockReserveRequest,
    StockReserveResponse,
)
from app.service import (
    CannotReviewOwnProduct,
    CategoryInUse,
    CategoryNameAlreadyExists,
    CategoryNotFound,
    InsufficientStock,
    InvalidCategoryId,
    InvalidPriceRange,
    InvalidReservationItems,
    ProductArchived,
    ProductNotFound,
    ProductUnavailable,
    ReservationConflict,
    ReviewAlreadyExists,
    ReviewForbidden,
    ReviewNotFound,
)

categories_router = APIRouter(prefix="/categories", tags=["categories"])
products_router = APIRouter(prefix="/products", tags=["products"])
seller_router = APIRouter(prefix="/users/me/products", tags=["seller-products"])
favorites_router = APIRouter(prefix="/users/me/favorites", tags=["favorites"])
internal_router = APIRouter(
    prefix="/internal",
    tags=["internal"],
    dependencies=[Depends(verify_internal_auth)],
)
health_router = APIRouter(tags=["health"])


@health_router.get("/health")
def health() -> dict[str, str]:
    """Проверка за работоспособност на Catalog сервиса."""
    return {"status": "ok"}


@health_router.get("/health/live")
def health_live() -> dict[str, str]:
    """Liveness проверка без външни зависимости."""
    return {"status": "ok"}


@health_router.get("/health/ready")
def health_ready(session: DbSession) -> dict[str, str]:
    """Readiness проверка с кратка заявка SELECT 1 към PostgreSQL."""
    try:
        session.execute(text("SET LOCAL statement_timeout = '2000'"))
        session.execute(text("SELECT 1"))
        session.rollback()
        return {"status": "ok", "database": "ok"}
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        with contextlib.suppress(SQLAlchemyError):
            session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "unavailable", "database": "unavailable"},
        ) from exc


# --- Публични категории ---


@categories_router.get("", response_model=list[CategoryResponse])
def list_categories(
    catalog_service: CatalogServiceDep,
) -> list[CategoryResponse]:
    """Публичен списък с категории."""
    categories = catalog_service.list_categories()
    return [CategoryResponse.model_validate(c) for c in categories]


@categories_router.post(
    "",
    response_model=CategoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_category(
    data: CategoryCreateRequest,
    catalog_service: CatalogServiceDep,
    admin_user: AdminUserDep,
) -> CategoryResponse:
    """Създаване на нова категория (само администратори)."""
    try:
        category = catalog_service.create_category(name=data.name)
        return CategoryResponse.model_validate(category)
    except CategoryNameAlreadyExists:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "CATEGORY_NAME_EXISTS",
                "message": "Category with this name already exists",
            },
        )


@categories_router.patch("/{category_id}", response_model=CategoryResponse)
def update_category(
    category_id: int,
    data: CategoryUpdateRequest,
    catalog_service: CatalogServiceDep,
    admin_user: AdminUserDep,
) -> CategoryResponse:
    """Преименуване на категория (само администратори)."""
    try:
        category = catalog_service.update_category(
            category_id=category_id, name=data.name
        )
        return CategoryResponse.model_validate(category)
    except CategoryNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "CATEGORY_NOT_FOUND", "message": "Category not found"},
        )
    except CategoryNameAlreadyExists:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "CATEGORY_NAME_EXISTS",
                "message": "Category with this name already exists",
            },
        )


@categories_router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_category(
    category_id: int,
    catalog_service: CatalogServiceDep,
    admin_user: AdminUserDep,
) -> None:
    """Изтриване на празна категория (само администратори)."""
    try:
        catalog_service.delete_category(category_id=category_id)
    except CategoryNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "CATEGORY_NOT_FOUND", "message": "Category not found"},
        )
    except CategoryInUse:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "CATEGORY_IN_USE",
                "message": "Category cannot be deleted because it is assigned to products",
            },
        )


# --- Публични продукти ---


@products_router.post(
    "", response_model=ProductResponse, status_code=status.HTTP_201_CREATED
)
def create_product(
    data: ProductCreateRequest,
    catalog_service: CatalogServiceDep,
    current_user: CurrentUserDep,
) -> ProductResponse:
    """Създаване на продукт от автентикиран потребител."""
    try:
        product = catalog_service.create_product(
            seller_id=current_user.user_id,
            title=data.title,
            description=data.description,
            image_url=data.image_url,
            price_minor=data.price_minor,
            currency=data.currency,
            stock=data.stock,
            active=data.active,
            category_id=data.category_id,
        )
        return ProductResponse.model_validate(product)
    except InvalidCategoryId:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_CATEGORY", "message": "Category not found"},
        )


@products_router.patch("/{product_id}", response_model=ProductResponse)
def update_product(
    product_id: int,
    data: ProductUpdateRequest,
    catalog_service: CatalogServiceDep,
    current_user: CurrentUserDep,
) -> ProductResponse:
    """Частично обновяване на собствен продукт."""
    update_data = data.model_dump(exclude_unset=True)
    try:
        product = catalog_service.update_product(
            product_id=product_id,
            seller_id=current_user.user_id,
            update_data=update_data,
        )
        return ProductResponse.model_validate(product)
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PRODUCT_NOT_FOUND", "message": "Product not found"},
        )
    except ProductArchived:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "PRODUCT_ARCHIVED",
                "message": "Archived product cannot be modified",
            },
        )
    except InvalidCategoryId:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_CATEGORY", "message": "Category not found"},
        )


@products_router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_product(
    product_id: int,
    catalog_service: CatalogServiceDep,
    current_user: CurrentUserDep,
) -> None:
    """Идемпотентно архивира собствен продукт (soft-delete)."""
    try:
        catalog_service.archive_product(
            product_id=product_id,
            seller_id=current_user.user_id,
        )
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PRODUCT_NOT_FOUND", "message": "Product not found"},
        )


@products_router.get("", response_model=ProductListResponse)
def list_products(
    catalog_service: CatalogServiceDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    category_id: int | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    price_min: int | None = Query(default=None, ge=0, le=2_147_483_647),
    price_max: int | None = Query(default=None, ge=0, le=2_147_483_647),
    sort: Annotated[ProductSort | None, Query()] = None,
) -> ProductListResponse:
    """Публичен списък с активни продукти с търсене, филтри и стабилна сортировка."""
    try:
        products = catalog_service.list_active_products(
            limit=limit,
            offset=offset,
            category_id=category_id,
            q=q,
            price_min=price_min,
            price_max=price_max,
            sort=sort,
        )
    except InvalidPriceRange:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "INVALID_PRICE_RANGE",
                "message": "price_min cannot be greater than price_max",
            },
        )
    return ProductListResponse(
        items=[ProductResponse.model_validate(p) for p in products],
        limit=limit,
        offset=offset,
    )


@products_router.get("/{product_id}", response_model=ProductResponse)
def get_product(
    product_id: int,
    catalog_service: CatalogServiceDep,
) -> ProductResponse:
    """Извличане на активен продукт по ID."""
    try:
        product = catalog_service.get_product_by_id(product_id)
        return ProductResponse.model_validate(product)
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PRODUCT_NOT_FOUND", "message": "Product not found"},
        )


def _to_review_response(review: ProductReview) -> ReviewResponse:
    return ReviewResponse(
        id=review.id,
        product_id=review.product_id,
        author_id=review.user_id,
        rating=review.rating,
        comment=review.comment,
        created_at=review.created_at,
        updated_at=review.updated_at,
    )


@products_router.get("/{product_id}/reviews", response_model=ProductReviewListResponse)
def list_product_reviews(
    product_id: int,
    catalog_service: CatalogServiceDep,
    limit: int = Query(default=10, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> ProductReviewListResponse:
    """Публичен списък с отзиви за активен продукт (най-новите първо)."""
    try:
        product, reviews, rating_counts = catalog_service.list_product_reviews(
            product_id=product_id,
            limit=limit,
            offset=offset,
        )
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PRODUCT_NOT_FOUND", "message": "Product not found"},
        )
    return ProductReviewListResponse(
        items=[_to_review_response(r) for r in reviews],
        limit=limit,
        offset=offset,
        total=product.reviews_count,
        rating_average=product.rating_average,
        rating_counts=rating_counts,
    )


@products_router.get("/{product_id}/reviews/me", response_model=MyReviewResponse)
def get_my_product_review(
    product_id: int,
    current_user: CurrentUserDep,
    catalog_service: CatalogServiceDep,
) -> MyReviewResponse:
    """Връща собствения отзив на текущия потребител за продукт."""
    try:
        review = catalog_service.get_my_review(
            product_id=product_id,
            user_id=current_user.user_id,
        )
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PRODUCT_NOT_FOUND", "message": "Product not found"},
        )
    return MyReviewResponse(
        review=_to_review_response(review) if review is not None else None
    )


@products_router.post(
    "/{product_id}/reviews",
    response_model=ReviewResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_product_review(
    product_id: int,
    data: ReviewCreateRequest,
    current_user: CurrentUserDep,
    catalog_service: CatalogServiceDep,
) -> ReviewResponse:
    """Създаване на отзив за продукт (не за собствен товар)."""
    try:
        review = catalog_service.create_review(
            product_id=product_id,
            user_id=current_user.user_id,
            rating=data.rating,
            comment=data.comment,
        )
        return _to_review_response(review)
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PRODUCT_NOT_FOUND", "message": "Product not found"},
        )
    except CannotReviewOwnProduct:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "CANNOT_REVIEW_OWN_PRODUCT",
                "message": "Seller cannot review their own product",
            },
        )
    except ReviewAlreadyExists:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "REVIEW_ALREADY_EXISTS",
                "message": "You have already reviewed this product",
            },
        )


@products_router.patch(
    "/{product_id}/reviews/{review_id}",
    response_model=ReviewResponse,
)
def update_product_review(
    product_id: int,
    review_id: int,
    data: ReviewUpdateRequest,
    current_user: CurrentUserDep,
    catalog_service: CatalogServiceDep,
) -> ReviewResponse:
    """Редакция на собствен отзив."""
    try:
        review = catalog_service.update_review(
            product_id=product_id,
            review_id=review_id,
            user_id=current_user.user_id,
            rating=data.rating,
            comment=data.comment,
        )
        return _to_review_response(review)
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PRODUCT_NOT_FOUND", "message": "Product not found"},
        )
    except ReviewNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "REVIEW_NOT_FOUND", "message": "Review not found"},
        )
    except ReviewForbidden:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN",
                "message": "Only the author can edit this review",
            },
        )


@products_router.delete(
    "/{product_id}/reviews/{review_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_product_review(
    product_id: int,
    review_id: int,
    current_user: CurrentUserDep,
    catalog_service: CatalogServiceDep,
) -> None:
    """Изтриване на отзив (автор или администратор)."""
    try:
        catalog_service.delete_review(
            product_id=product_id,
            review_id=review_id,
            actor_user_id=current_user.user_id,
            actor_role=current_user.role,
        )
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PRODUCT_NOT_FOUND", "message": "Product not found"},
        )
    except ReviewNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "REVIEW_NOT_FOUND", "message": "Review not found"},
        )
    except ReviewForbidden:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN",
                "message": "Only the author or an admin can delete this review",
            },
        )


# --- Избрани продукти на текущия потребител ---


@favorites_router.get("", response_model=FavoriteListResponse)
def list_my_favorites(
    current_user: CurrentUserDep,
    catalog_service: CatalogServiceDep,
    limit: int = Query(default=12, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> FavoriteListResponse:
    """Връща списък с активни любими продукти на текущия потребител."""
    products, total = catalog_service.list_favorites(
        user_id=current_user.user_id,
        limit=limit,
        offset=offset,
    )
    return FavoriteListResponse(
        items=[ProductResponse.model_validate(p) for p in products],
        limit=limit,
        offset=offset,
        total=total,
    )


@favorites_router.get("/ids", response_model=FavoriteIdsResponse)
def list_my_favorite_ids(
    current_user: CurrentUserDep,
    catalog_service: CatalogServiceDep,
) -> FavoriteIdsResponse:
    """Връща списък от ID на всички активни любими продукти на текущия потребител."""
    product_ids = catalog_service.list_favorite_ids(user_id=current_user.user_id)
    return FavoriteIdsResponse(product_ids=product_ids, total=len(product_ids))


@favorites_router.put("/{product_id}", response_model=FavoriteToggleResponse)
def add_my_favorite(
    product_id: int,
    current_user: CurrentUserDep,
    catalog_service: CatalogServiceDep,
) -> FavoriteToggleResponse:
    """Идемпотентно добавяне на продукт в любими."""
    try:
        is_fav, count = catalog_service.add_favorite(
            user_id=current_user.user_id,
            product_id=product_id,
        )
        return FavoriteToggleResponse(
            product_id=product_id,
            is_favorite=is_fav,
            favorites_count=count,
        )
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PRODUCT_NOT_FOUND", "message": "Product not found"},
        )


@favorites_router.delete("/{product_id}", response_model=FavoriteToggleResponse)
def remove_my_favorite(
    product_id: int,
    current_user: CurrentUserDep,
    catalog_service: CatalogServiceDep,
) -> FavoriteToggleResponse:
    """Идемпотентно премахване на продукт от любими."""
    is_fav, count = catalog_service.remove_favorite(
        user_id=current_user.user_id,
        product_id=product_id,
    )
    return FavoriteToggleResponse(
        product_id=product_id,
        is_favorite=is_fav,
        favorites_count=count,
    )


# --- Продукти на текущия продавач ---


@seller_router.get("", response_model=ProductListResponse)
def get_my_products(
    current_user: CurrentUserDep,
    catalog_service: CatalogServiceDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    archived: Annotated[ArchivedFilter, Query()] = "false",
) -> ProductListResponse:
    """Извличане на продукти на текущия продавач."""
    products = catalog_service.list_products_by_seller(
        seller_id=current_user.user_id,
        limit=limit,
        offset=offset,
        archived=archived,
    )
    return ProductListResponse(
        items=[ProductResponse.model_validate(p) for p in products],
        limit=limit,
        offset=offset,
    )


@seller_router.get("/{product_id}", response_model=ProductResponse)
def get_my_product(
    product_id: int,
    current_user: CurrentUserDep,
    catalog_service: CatalogServiceDep,
) -> ProductResponse:
    """Извличане на собствен продукт на продавача (вкл. скрит или архивиран)."""
    try:
        product = catalog_service.get_seller_product_by_id(
            product_id=product_id,
            seller_id=current_user.user_id,
        )
        return ProductResponse.model_validate(product)
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PRODUCT_NOT_FOUND", "message": "Product not found"},
        )


# --- Вътрешен API договор за Cart и Orders ---


@internal_router.get(
    "/products/{product_id}", response_model=ProductInternalDetails | None
)
def get_internal_product(
    product_id: int,
    catalog_service: CatalogServiceDep,
) -> ProductInternalDetails:
    """Вътрешно извличане на продукт за Cart/Orders."""
    product = catalog_service.get_product_internal(product_id)
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PRODUCT_NOT_FOUND", "message": "Product not found"},
        )
    return product


@internal_router.post("/products/batch", response_model=list[ProductInternalDetails])
def get_internal_products_batch(
    req: ProductBatchRequest,
    catalog_service: CatalogServiceDep,
) -> list[ProductInternalDetails]:
    """Пакетно извличане на детайли за продукти."""
    return catalog_service.get_products_internal_batch(req.product_ids)


@internal_router.post(
    "/stock/reserve",
    response_model=StockReserveResponse,
    status_code=status.HTTP_200_OK,
)
def reserve_stock(
    req: StockReserveRequest,
    catalog_service: CatalogServiceDep,
) -> StockReserveResponse:
    """Атомарно и идемпотентно резервиране на наличност от Orders."""
    try:
        catalog_service.reserve_stock(order_id=req.order_id, items=req.items)
        return StockReserveResponse(status="reserved", order_id=req.order_id)
    except InsufficientStock as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "INSUFFICIENT_STOCK",
                "product_id": exc.product_id,
                "message": f"Insufficient stock for product {exc.product_id}",
            },
        )
    except ProductUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "PRODUCT_UNAVAILABLE",
                "product_id": exc.product_id,
                "message": f"Product {exc.product_id} is unavailable or seller is inactive",
            },
        )
    except ReservationConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "RESERVATION_CONFLICT",
                "message": str(exc),
            },
        )
    except InvalidReservationItems as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "INVALID_RESERVATION_ITEMS",
                "message": str(exc),
            },
        )


@internal_router.post(
    "/stock/release",
    response_model=StockReleaseResponse,
    status_code=status.HTTP_200_OK,
)
def release_stock(
    req: StockReleaseRequest,
    catalog_service: CatalogServiceDep,
) -> StockReleaseResponse:
    """Идемпотентно освобождаване на наличност от Orders."""
    catalog_service.release_stock(order_id=req.order_id)
    return StockReleaseResponse(status="released", order_id=req.order_id)
