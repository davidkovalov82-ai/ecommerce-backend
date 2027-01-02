import { useState, useEffect, useRef, type FormEvent, type KeyboardEvent } from 'react';
import {
  useInfiniteQuery,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  createProductReview,
  deleteProductReview,
  fetchMyProductReview,
  fetchProductReviews,
  updateProductReview,
  type Product,
  type ReviewItem,
} from '../api/catalog';
import { fetchPublicProfile } from '../api/users';
import { useAuth } from '../auth/AuthContext';
import { getErrorText } from '../utils/errors';
import { formatRating, formatReviewsCount, formatRuDate } from '../utils/format';
import { AvatarCircle } from './AvatarCircle';
import { Button } from './Button';
import { Modal } from './Modal';
import { StarIcon } from './StarIcon';
import { ErrorBlock } from './StateBlocks';
import { useToast } from './Toast';

const REVIEWS_PAGE_SIZE = 10;
const MAX_COMMENT_LENGTH = 1000;

const RATING_LABELS = [
  '',
  'Плохо',
  'Так себе',
  'Нормально',
  'Хорошо',
  'Отлично',
] as const;

const EMOJI_PALETTE = [
  '😀', '😊', '😍', '😂', '🙂', '😎', '🤔', '😕',
  '😢', '😡', '👍', '👎', '👏', '🙏', '💪', '👌',
  '❤️', '🔥', '⭐', '🎉', '🎁', '✨', '💯', '🚚',
] as const;

interface ProductReviewsProps {
  product: Product;
}

export function ProductReviews({ product }: ProductReviewsProps) {
  const { user, isAuthenticated } = useAuth();
  const { showToast } = useToast();
  const queryClient = useQueryClient();

  const [rating, setRating] = useState(0);
  const [hoveredRating, setHoveredRating] = useState(0);
  const [comment, setComment] = useState('');
  const [formError, setFormError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [editingReviewId, setEditingReviewId] = useState<number | null>(null);
  const [emojiOpen, setEmojiOpen] = useState(false);
  const [deletingTarget, setDeletingTarget] = useState<ReviewItem | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [freshReviewId, setFreshReviewId] = useState<number | null>(null);

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const actionsWrapRef = useRef<HTMLDivElement>(null);
  const emojiBtnRef = useRef<HTMLButtonElement>(null);

  const reviewsQuery = useInfiniteQuery({
    queryKey: ['product-reviews', product.id],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      fetchProductReviews(product.id, {
        limit: REVIEWS_PAGE_SIZE,
        offset: pageParam,
      }),
    getNextPageParam: (lastPage, allPages) => {
      const loaded = allPages.reduce((sum, p) => sum + p.items.length, 0);
      if (lastPage.items.length < REVIEWS_PAGE_SIZE || loaded >= lastPage.total) {
        return undefined;
      }
      return loaded;
    },
  });

  const isOwnProduct = Boolean(user && user.id === product.seller_id);
  const isAdmin = user?.role === 'admin';

  const myReviewQuery = useQuery({
    queryKey: ['my-review', product.id, user?.id ?? null],
    queryFn: () => fetchMyProductReview(product.id),
    enabled: isAuthenticated && !isOwnProduct && Boolean(user?.id),
  });

  const myReview = myReviewQuery.data?.review ?? null;

  useEffect(() => {
    if (!emojiOpen) return;
    const handleOutside = (event: MouseEvent) => {
      if (
        actionsWrapRef.current &&
        !actionsWrapRef.current.contains(event.target as Node)
      ) {
        setEmojiOpen(false);
      }
    };
    const handleEsc = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') {
        setEmojiOpen(false);
        emojiBtnRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('keydown', handleEsc);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('keydown', handleEsc);
    };
  }, [emojiOpen]);

  const firstPage = reviewsQuery.data?.pages[0];
  const totalReviews = firstPage?.total ?? product.reviews_count ?? 0;
  const ratingAverage =
    firstPage !== undefined ? firstPage.rating_average : (product.rating_average ?? null);
  const ratingCounts = firstPage?.rating_counts ?? {
    '5': 0,
    '4': 0,
    '3': 0,
    '2': 0,
    '1': 0,
  };

  const pageReviews = reviewsQuery.data?.pages.flatMap((p) => p.items) ?? [];
  // Убеждаемся, что собственный отзыв виден, даже если он на более поздней странице
  const hasMyInPages = myReview
    ? pageReviews.some((r) => r.id === myReview.id)
    : false;
  const visibleReviews =
    myReview && !hasMyInPages ? [myReview, ...pageReviews] : pageReviews;

  // Уникальные авторы -> ровно 1 запрос профиля на автора
  const uniqueAuthorIds = Array.from(
    new Set(visibleReviews.map((r) => r.author_id)),
  );
  const authorQueries = useQueries({
    queries: uniqueAuthorIds.map((authorId) => ({
      queryKey: ['user-profile', authorId],
      queryFn: () => fetchPublicProfile(authorId),
      staleTime: 60_000,
      retry: false,
    })),
  });
  const profileByAuthorId = new Map(
    uniqueAuthorIds.map((authorId, idx) => [
      authorId,
      authorQueries[idx]?.isSuccess ? authorQueries[idx].data : null,
    ]),
  );

  const invalidateReviewData = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['product-reviews', product.id] }),
      queryClient.invalidateQueries({ queryKey: ['my-review', product.id] }),
      queryClient.invalidateQueries({ queryKey: ['product', product.id] }),
      queryClient.invalidateQueries({ queryKey: ['products'] }),
    ]);
  };

  const resetForm = () => {
    setRating(0);
    setHoveredRating(0);
    setComment('');
    setFormError('');
    setEditingReviewId(null);
    setEmojiOpen(false);
  };

  const handleStartEdit = (review: ReviewItem) => {
    setEditingReviewId(review.id);
    setRating(review.rating);
    setComment(review.comment ?? '');
    setFormError('');
    setEmojiOpen(false);
    window.requestAnimationFrame(() => {
      textareaRef.current?.focus();
    });
  };

  const handleInsertEmoji = (emoji: string) => {
    const el = textareaRef.current;
    const start = el ? (el.selectionStart ?? comment.length) : comment.length;
    const end = el ? (el.selectionEnd ?? start) : start;
    const next = `${comment.slice(0, start)}${emoji}${comment.slice(end)}`;
    if (next.length > MAX_COMMENT_LENGTH) return;
    setComment(next);
    const caret = start + emoji.length;
    window.requestAnimationFrame(() => {
      if (textareaRef.current) {
        textareaRef.current.focus();
        textareaRef.current.setSelectionRange(caret, caret);
      }
    });
  };

  const handleStarKeyDown = (event: KeyboardEvent<HTMLButtonElement>, value: number) => {
    let next: number | null = null;
    if (event.key === 'ArrowRight' || event.key === 'ArrowUp') {
      next = Math.min(5, (rating || value) + 1);
    } else if (event.key === 'ArrowLeft' || event.key === 'ArrowDown') {
      next = Math.max(1, (rating || value) - 1);
    } else if (event.key === 'Home') {
      next = 1;
    } else if (event.key === 'End') {
      next = 5;
    }
    if (next !== null) {
      event.preventDefault();
      setHoveredRating(0);
      setRating(next);
      setFormError('');
      const targetBtn = event.currentTarget
        .closest('[role="radiogroup"]')
        ?.querySelector<HTMLButtonElement>(`button[data-star="${next}"]`);
      targetBtn?.focus();
    }
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting) return;
    if (!rating || rating < 1 || rating > 5) {
      setFormError('Поставьте оценку от 1 до 5 звёзд');
      return;
    }
    const trimmed = comment.trim();
    if (trimmed.length > MAX_COMMENT_LENGTH) {
      setFormError('Комментарий должен быть не длиннее 1000 символов');
      return;
    }
    setSubmitting(true);
    setFormError('');
    try {
      const payload = { rating, comment: trimmed || null };
      if (editingReviewId !== null) {
        await updateProductReview(product.id, editingReviewId, payload);
        resetForm();
        await invalidateReviewData();
        showToast('Отзыв обновлён', undefined, { durationMs: 2400 });
      } else {
        const created = await createProductReview(product.id, payload);
        resetForm();
        setFreshReviewId(created.id);
        await invalidateReviewData();
        showToast('Спасибо за отзыв', undefined, { durationMs: 2400 });
      }
    } catch (err) {
      setFormError(getErrorText(err));
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deletingTarget || deleting) return;
    setDeleting(true);
    setDeleteError('');
    const targetId = deletingTarget.id;
    try {
      await deleteProductReview(product.id, targetId);
      setDeletingTarget(null);
      if (editingReviewId === targetId) resetForm();
      await invalidateReviewData();
      showToast('Отзыв удалён', undefined, { durationMs: 2400 });
    } catch (err) {
      setDeleteError(getErrorText(err));
    } finally {
      setDeleting(false);
    }
  };

  const displayedStars = hoveredRating || rating;
  const showForm = isAuthenticated && !isOwnProduct && (!myReview || editingReviewId !== null);

  return (
    <section id="reviews" className="polka-reviews" aria-labelledby="reviews-heading">
      <div className="polka-reviews-summary">
        <h2 id="reviews-heading" className="polka-h2">
          Отзывы
        </h2>
        {totalReviews > 0 && ratingAverage !== null ? (
          <>
            <div className="polka-reviews-avg">{formatRating(ratingAverage)}</div>
            <div className="polka-reviews-total">
              {formatReviewsCount(totalReviews)}
            </div>
            <div className="polka-reviews-bars">
              {[5, 4, 3, 2, 1].map((star) => {
                const count = ratingCounts[String(star)] ?? 0;
                const pct = totalReviews > 0 ? (count / totalReviews) * 100 : 0;
                return (
                  <div key={star} className="polka-review-bar">
                    <span>{star}</span>
                    <span className="polka-review-bar-track" aria-hidden="true">
                      <span
                        className="polka-review-bar-fill"
                        style={{ width: `${pct}%` }}
                      />
                    </span>
                    <span className="polka-review-bar-count">{count}</span>
                  </div>
                );
              })}
            </div>
          </>
        ) : (
          <p className="polka-reviews-empty-summary">
            Отзывов пока нет. Будьте первым.
          </p>
        )}
      </div>

      <div className="polka-reviews-main">
        {!isAuthenticated ? (
          <div className="polka-review-notice">
            <Link
              to={`/login?returnTo=${encodeURIComponent(`/products/${product.id}#reviews`)}`}
              className="polka-auth-link"
            >
              Войдите, чтобы оставить отзыв
            </Link>
          </div>
        ) : isOwnProduct ? (
          <div className="polka-review-notice">
            Продавец не может оценивать свой товар.
          </div>
        ) : showForm ? (
          <form
            className="polka-review-form"
            onSubmit={(e) => void handleSubmit(e)}
            noValidate
          >
            <div
              className="polka-star-picker"
              role="radiogroup"
              aria-label="Ваша оценка"
              onMouseLeave={() => setHoveredRating(0)}
            >
              {[1, 2, 3, 4, 5].map((star) => {
                const active = star <= displayedStars;
                const checked = star === rating;
                const label = RATING_LABELS[star] ?? '';
                return (
                  <button
                    key={star}
                    type="button"
                    role="radio"
                    data-star={star}
                    aria-checked={checked}
                    aria-label={`${star} из 5, ${label.toLowerCase()}`}
                    className={[
                      'polka-star-pick-btn',
                      active ? 'polka-star-pick-on' : '',
                    ]
                      .filter(Boolean)
                      .join(' ')}
                    onMouseEnter={() => setHoveredRating(star)}
                    onClick={() => {
                      setRating(star);
                      if (formError) setFormError('');
                    }}
                    onKeyDown={(e) => handleStarKeyDown(e, star)}
                  >
                    <StarIcon filled={active} className="polka-star-pick-svg" />
                  </button>
                );
              })}
              <span className="polka-star-pick-label">
                {displayedStars > 0 ? RATING_LABELS[displayedStars] : 'Поставьте оценку'}
              </span>
            </div>

            <textarea
              ref={textareaRef}
              className="polka-review-textarea"
              maxLength={MAX_COMMENT_LENGTH}
              aria-label="Комментарий"
              placeholder="Расскажите, что понравилось, а что нет"
              value={comment}
              disabled={submitting}
              onChange={(e) => setComment(e.target.value)}
            />

            <div className="polka-review-form-actions" ref={actionsWrapRef}>
              <Button type="submit" variant="primary" size="md" disabled={submitting}>
                {submitting
                  ? 'Сохраняем…'
                  : editingReviewId !== null
                    ? 'Сохранить'
                    : 'Отправить'}
              </Button>
              {editingReviewId !== null ? (
                <Button
                  type="button"
                  variant="soft"
                  size="md"
                  disabled={submitting}
                  onClick={resetForm}
                >
                  Отмена
                </Button>
              ) : null}
              <button
                ref={emojiBtnRef}
                type="button"
                className="polka-emoji-btn"
                aria-label="Смайлики"
                aria-expanded={emojiOpen}
                aria-controls="polka-emoji-panel"
                disabled={submitting}
                onClick={() => setEmojiOpen((prev) => !prev)}
              >
                🙂
              </button>
              <small className="polka-review-counter">
                {comment.length} из {MAX_COMMENT_LENGTH}
              </small>

              {emojiOpen ? (
                <div
                  id="polka-emoji-panel"
                  className="polka-emoji-panel"
                  role="dialog"
                  aria-label="Выбор смайлика"
                >
                  {EMOJI_PALETTE.map((emoji) => (
                    <button
                      key={emoji}
                      type="button"
                      className="polka-emoji-item"
                      onClick={() => handleInsertEmoji(emoji)}
                    >
                      {emoji}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>

            <p className="polka-review-error" role="alert" aria-live="polite">
              {formError}
            </p>
          </form>
        ) : null}

        {reviewsQuery.isLoading ? (
          <div className="polka-state-box" aria-busy="true">
            <p className="polka-auth-muted">Загружаем отзывы…</p>
          </div>
        ) : reviewsQuery.isError ? (
          <ErrorBlock
            message={getErrorText(reviewsQuery.error)}
            onRetry={() => {
              void reviewsQuery.refetch();
            }}
          />
        ) : visibleReviews.length > 0 ? (
          <div className="polka-review-list">
            {visibleReviews.map((review) => {
              const profile = profileByAuthorId.get(review.author_id) ?? null;
              const authorName = profile?.display_name?.trim() || 'Покупатель';
              const isAuthor = Boolean(user && user.id === review.author_id);
              const canDelete = isAuthor || isAdmin;
              const dateLabel = formatRuDate(review.created_at);
              return (
                <article
                  key={review.id}
                  className={[
                    'polka-review-item',
                    freshReviewId === review.id ? 'polka-review-item-new' : '',
                  ]
                    .filter(Boolean)
                    .join(' ')}
                >
                  <AvatarCircle
                    avatar={profile?.avatar}
                    avatarUrl={profile?.avatar_url}
                    size="header"
                  />
                  <div className="polka-review-body">
                    <div className="polka-review-head">
                      <b className="polka-review-author">{authorName}</b>
                      {dateLabel ? (
                        <time
                          dateTime={review.created_at}
                          className="polka-review-date"
                        >
                          {dateLabel}
                        </time>
                      ) : null}
                    </div>
                    <div
                      className="polka-review-stars"
                      aria-label={`Оценка ${review.rating} из 5`}
                    >
                      {[1, 2, 3, 4, 5].map((k) => (
                        <StarIcon key={k} filled={k <= review.rating} />
                      ))}
                    </div>
                    {review.comment ? (
                      <p className="polka-review-text">{review.comment}</p>
                    ) : null}
                    {isAuthor || canDelete ? (
                      <div className="polka-review-item-actions">
                        {isAuthor ? (
                          <button
                            type="button"
                            className="polka-review-edit-btn"
                            onClick={() => handleStartEdit(review)}
                          >
                            Изменить
                          </button>
                        ) : null}
                        {canDelete ? (
                          <button
                            type="button"
                            className="polka-review-del-btn"
                            onClick={() => {
                              setDeleteError('');
                              setDeletingTarget(review);
                            }}
                          >
                            Удалить
                          </button>
                        ) : null}
                      </div>
                    ) : null}
                  </div>
                </article>
              );
            })}
          </div>
        ) : null}

        {reviewsQuery.hasNextPage ? (
          <div className="polka-load-more">
            <Button
              type="button"
              variant="soft"
              size="lg"
              disabled={reviewsQuery.isFetchingNextPage}
              onClick={() => {
                void reviewsQuery.fetchNextPage();
              }}
            >
              {reviewsQuery.isFetchingNextPage ? 'Загрузка…' : 'Показать ещё'}
            </Button>
          </div>
        ) : null}
      </div>

      <Modal
        open={Boolean(deletingTarget)}
        title="Удалить отзыв?"
        description="Отзыв пропадёт со страницы товара, вернуть его нельзя."
        cancelLabel="Отмена"
        confirmLabel="Удалить"
        busy={deleting}
        onCancel={() => {
          if (deleting) return;
          setDeletingTarget(null);
          setDeleteError('');
        }}
        onConfirm={() => void handleConfirmDelete()}
      >
        {deleteError ? (
          <div role="alert" className="polka-auth-error">
            {deleteError}
          </div>
        ) : null}
      </Modal>
    </section>
  );
}
