import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
} from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, Navigate, useNavigate, useParams } from 'react-router-dom';
import {
  createProduct,
  fetchCategories,
  fetchMyProduct,
  updateProduct,
  type Product,
} from '../api/catalog';
import { uploadMedia, validateImageFile } from '../api/media';
import { useAuth } from '../auth/AuthContext';
import { Button, ButtonLink } from '../components/Button';
import { Input } from '../components/Input';
import { ProductImage } from '../components/ProductImage';
import { Select, type SelectOption } from '../components/Select';
import { ErrorBlock } from '../components/StateBlocks';
import { useToast } from '../components/Toast';
import { usePageTitle } from '../hooks/usePageTitle';
import { ApiError, getErrorText } from '../utils/errors';
import {
  formatCentsToInput,
  formatPrice,
  formatStock,
  parseEuroToCents,
  parsePositiveIntId,
} from '../utils/format';

const TITLE_MAX = 255;
const DESC_MAX = 2000;
const MEDIA_URL_RE = /^\/media\/[0-9a-f]{32}\.webp$/;

function isValidImageInput(value: string): boolean {
  const trimmed = value.trim();
  if (!trimmed) return true;
  if (MEDIA_URL_RE.test(trimmed)) return true;
  if (trimmed.startsWith('/images/') && !trimmed.includes('..') && !trimmed.includes('\\')) {
    return true;
  }
  return /^https:\/\/\S+$/.test(trimmed);
}

export function SellerProductFormPage() {
  const { id } = useParams<{ id: string }>();
  const isEdit = Boolean(id);
  usePageTitle(isEdit ? 'Редактирование товара' : 'Новый товар');
  const productId = isEdit ? parsePositiveIntId(id) : null;
  const { isAuthenticated, isInitializing } = useAuth();

  const productQuery = useQuery({
    queryKey: ['seller-product', productId],
    queryFn: () => fetchMyProduct(productId!),
    enabled: Boolean(isAuthenticated && isEdit && productId),
    retry: (failureCount, err) => {
      if (err instanceof ApiError && err.status === 404) return false;
      return failureCount < 1;
    },
  });

  if (isInitializing) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем форму…</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    const returnPath = isEdit && id ? `/seller/products/${id}/edit` : '/seller/products/new';
    return <Navigate to={`/login?returnTo=${encodeURIComponent(returnPath)}`} replace />;
  }

  if (isEdit && !productId) {
    return (
      <section className="polka-state-box">
        <h1 className="polka-h2-sub">Товар не найден</h1>
        <p className="polka-auth-muted">Возможно, это чужой товар или ссылка неверна.</p>
        <ButtonLink to="/seller/products" variant="soft" size="md">
          Назад к товарам
        </ButtonLink>
      </section>
    );
  }

  if (isEdit && productQuery.isLoading) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем товар…</p>
      </div>
    );
  }

  if (isEdit && productQuery.isError) {
    const isNotFound =
      productQuery.error instanceof ApiError && productQuery.error.status === 404;
    if (isNotFound) {
      return (
        <section className="polka-state-box">
          <h1 className="polka-h2-sub">Товар не найден</h1>
          <p className="polka-auth-muted">
            Товар не существует или принадлежит другому продавцу.
          </p>
          <ButtonLink to="/seller/products" variant="soft" size="md">
            Назад к товарам
          </ButtonLink>
        </section>
      );
    }
    return (
      <ErrorBlock
        message={getErrorText(productQuery.error)}
        onRetry={() => {
          void productQuery.refetch();
        }}
      />
    );
  }

  if (isEdit && productQuery.data?.is_archived) {
    return (
      <section className="polka-state-box">
        <h1 className="polka-h2-sub">Товар в архиве</h1>
        <p className="polka-auth-muted">
          «{productQuery.data.title}» убран в архив, изменить его нельзя.
        </p>
        <ButtonLink to="/seller/products" variant="soft" size="md">
          Назад к товарам
        </ButtonLink>
      </section>
    );
  }

  return (
    <SellerProductFormContent
      key={isEdit ? `edit-${productId}` : 'new'}
      existing={isEdit ? productQuery.data : undefined}
    />
  );
}

function SellerProductFormContent({ existing }: { existing?: Product }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const categoriesQuery = useQuery({
    queryKey: ['categories'],
    queryFn: fetchCategories,
    staleTime: 60_000,
  });

  const [title, setTitle] = useState(existing?.title ?? '');
  const [description, setDescription] = useState(existing?.description ?? '');
  const [categoryId, setCategoryId] = useState(
    existing?.category_id ? String(existing.category_id) : '',
  );
  const [priceInput, setPriceInput] = useState(
    existing ? formatCentsToInput(existing.price_minor) : '',
  );
  const [stockInput, setStockInput] = useState(existing ? String(existing.stock) : '1');
  const [imageUrl, setImageUrl] = useState(existing?.image_url ?? '');
  const [localPreviewUrl, setLocalPreviewUrl] = useState<string | null>(null);
  const [active, setActive] = useState(existing ? existing.active : true);

  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState('');
  const [tried, setTried] = useState(false);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const blobUrlRef = useRef<string | null>(null);
  const submitLockRef = useRef(false);

  useEffect(() => {
    return () => {
      if (blobUrlRef.current) {
        URL.revokeObjectURL(blobUrlRef.current);
        blobUrlRef.current = null;
      }
    };
  }, []);

  const categoryOptions: SelectOption<string>[] = useMemo(() => {
    const base: SelectOption<string>[] = [{ value: '', label: 'Без категории' }];
    for (const cat of categoriesQuery.data ?? []) {
      base.push({ value: String(cat.id), label: cat.name });
    }
    return base;
  }, [categoriesQuery.data]);

  const parsedPrice = parseEuroToCents(priceInput);
  const parsedStock = /^\d+$/.test(stockInput.trim()) ? Number(stockInput.trim()) : null;
  const stockValid =
    parsedStock !== null && Number.isSafeInteger(parsedStock) && parsedStock >= 0 && parsedStock <= 2_147_483_647;

  const titleError =
    tried && !title.trim()
      ? 'Добавьте название'
      : title.trim().length > TITLE_MAX
        ? `Не длиннее ${TITLE_MAX} символов`
        : '';
  const priceError =
    priceInput.trim() && parsedPrice === null
      ? 'Например, 159,00'
      : tried && parsedPrice === null
        ? 'Укажите цену'
        : '';
  const stockError =
    stockInput.trim() && !stockValid
      ? 'Введите целое число от 0'
      : tried && !stockValid
        ? 'Укажите остаток'
        : '';
  const imageError =
    imageUrl.trim() && !isValidImageInput(imageUrl)
      ? 'Ссылка должна начинаться с https:// или быть загруженным фото'
      : '';

  const previewSrc = localPreviewUrl ?? (isValidImageInput(imageUrl) ? imageUrl.trim() || null : null);
  const previewStock = stockValid && parsedStock !== null ? formatStock(parsedStock) : null;

  const revokeBlob = () => {
    if (blobUrlRef.current) {
      URL.revokeObjectURL(blobUrlRef.current);
      blobUrlRef.current = null;
    }
    setLocalPreviewUrl(null);
  };

  const handleFileChange = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;

    const validationErr = validateImageFile(file);
    if (validationErr) {
      setUploadError(validationErr);
      return;
    }

    setUploadError('');
    setSubmitError('');
    const prevImage = imageUrl;
    const objectUrl =
      typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : null;
    if (objectUrl) {
      revokeBlob();
      blobUrlRef.current = objectUrl;
      setLocalPreviewUrl(objectUrl);
    }

    setUploading(true);
    try {
      const uploaded = await uploadMedia(file);
      revokeBlob();
      setImageUrl(uploaded.url);
    } catch (err) {
      revokeBlob();
      setImageUrl(prevImage);
      setUploadError(getErrorText(err));
    } finally {
      setUploading(false);
    }
  };

  const handleClearPhoto = () => {
    revokeBlob();
    setImageUrl('');
    setUploadError('');
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setTried(true);
    setSubmitError('');
    if (submitLockRef.current || submitting || uploading) return;

    if (!title.trim() || title.trim().length > TITLE_MAX) return;
    if (parsedPrice === null || !stockValid || parsedStock === null) return;
    if (imageError) return;

    submitLockRef.current = true;
    setSubmitting(true);
    try {
      const payload = {
        title: title.trim(),
        description: description.trim() || null,
        image_url: imageUrl.trim() || null,
        price_minor: parsedPrice,
        currency: 'EUR' as const,
        stock: parsedStock,
        active,
        category_id: categoryId ? Number(categoryId) : null,
      };
      if (existing) {
        await updateProduct(existing.id, payload);
        showToast('Товар сохранён', undefined, { durationMs: 2600 });
      } else {
        await createProduct(payload);
        showToast('Товар добавлен', undefined, { durationMs: 2600 });
      }
      await queryClient.invalidateQueries({ queryKey: ['seller-products'] });
      await queryClient.invalidateQueries({ queryKey: ['products'] });
      navigate('/seller/products', { replace: true });
    } catch (err) {
      setSubmitError(getErrorText(err));
    } finally {
      submitLockRef.current = false;
      setSubmitting(false);
    }
  };

  return (
    <>
      <Link to="/seller/products" className="polka-back-link">
        Назад к товарам
      </Link>
      <h1 className="polka-h1 polka-page-title">
        {existing ? 'Изменить товар' : 'Новый товар'}
      </h1>

      <div className="polka-seller-form-layout">
        <form
          className="polka-seller-form"
          noValidate
          onSubmit={(e) => void handleSubmit(e)}
        >
          <Input
            id="seller-prod-title"
            label="Название"
            maxLength={TITLE_MAX}
            value={title}
            error={titleError}
            onChange={(e) => setTitle(e.target.value)}
          />

          <div className="polka-field">
            <label htmlFor="seller-prod-desc" className="polka-label">
              Описание
            </label>
            <textarea
              id="seller-prod-desc"
              className="polka-input polka-seller-textarea"
              maxLength={DESC_MAX}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
            <div className="polka-profile-hint">
              {description.length} из {DESC_MAX}
            </div>
          </div>

          <div className="polka-seller-row-3">
            <div className="polka-field polka-seller-col-cat">
              <label htmlFor="seller-prod-cat" className="polka-label">
                Категория
              </label>
              <Select
                id="seller-prod-cat"
                labelPrefix="Категория"
                value={categoryId}
                options={categoryOptions}
                fullWidth
                onChange={setCategoryId}
              />
            </div>

            <div className="polka-seller-col-num">
              <Input
                id="seller-prod-price"
                label="Цена, €"
                type="text"
                inputMode="decimal"
                placeholder="159,00"
                value={priceInput}
                error={priceError}
                onChange={(e) => setPriceInput(e.target.value)}
              />
            </div>

            <div className="polka-seller-col-num">
              <Input
                id="seller-prod-stock"
                label="Остаток, шт."
                type="text"
                inputMode="numeric"
                value={stockInput}
                error={stockError}
                onChange={(e) => setStockInput(e.target.value)}
              />
            </div>
          </div>

          <div className="polka-field">
            <span className="polka-label">Фото товара</span>
            <div className="polka-seller-upload-row">
              <Button
                type="button"
                variant="soft"
                size="md"
                disabled={uploading}
                onClick={() => fileInputRef.current?.click()}
              >
                {uploading ? 'Загружаем…' : 'Загрузить фото'}
              </Button>
              {imageUrl || localPreviewUrl ? (
                <Button
                  type="button"
                  variant="danger"
                  size="md"
                  disabled={uploading}
                  onClick={handleClearPhoto}
                >
                  Убрать фото
                </Button>
              ) : null}
              <input
                ref={fileInputRef}
                type="file"
                accept="image/jpeg,image/png,image/webp"
                hidden
                data-testid="product-image-file-input"
                onChange={(e) => void handleFileChange(e)}
              />
            </div>
            {uploadError ? (
              <div role="alert" className="polka-field-error">
                {uploadError}
              </div>
            ) : null}
          </div>

          <div className="polka-field">
            <Input
              id="seller-prod-image-url"
              label="Ссылка на картинку"
              type="text"
              placeholder="https://"
              value={imageUrl}
              error={imageError}
              onChange={(e) => {
                revokeBlob();
                setImageUrl(e.target.value);
              }}
            />
            <div className="polka-profile-hint">
              Можно загрузить JPEG, PNG или WebP до 10 МБ либо вставить ссылку https://.
            </div>
          </div>

          <button
            type="button"
            role="switch"
            aria-checked={active}
            className="polka-switch-row"
            onClick={() => setActive((prev) => !prev)}
          >
            <span>Показывать в магазине</span>
            <span
              className={[
                'polka-switch-track',
                active ? 'polka-switch-track-on' : '',
              ]
                .filter(Boolean)
                .join(' ')}
              aria-hidden="true"
            >
              <span className="polka-switch-thumb" />
            </span>
          </button>

          {submitError ? (
            <div role="alert" className="polka-auth-error">
              {submitError}
            </div>
          ) : null}

          <div className="polka-seller-form-actions">
            <Button type="submit" size="lg" disabled={submitting || uploading}>
              {submitting ? 'Сохраняем…' : 'Сохранить товар'}
            </Button>
            <ButtonLink to="/seller/products" variant="soft" size="lg">
              Отмена
            </ButtonLink>
          </div>
        </form>

        <aside className="polka-seller-preview-card">
          <h2 className="polka-seller-preview-title">Так увидят покупатели</h2>
          <div
            className={[
              'polka-seller-preview-inner',
              active ? '' : 'polka-seller-preview-hidden',
            ]
              .filter(Boolean)
              .join(' ')}
          >
            <div className="polka-seller-preview-media">
              <ProductImage
                src={previewSrc}
                alt={title.trim() || 'Превью товара'}
                className="polka-seller-preview-img"
              />
            </div>
            <div className="polka-seller-preview-price">
              {parsedPrice !== null ? formatPrice(parsedPrice, 'EUR') : 'Цена'}
            </div>
            <div className="polka-seller-preview-name">
              {title.trim() || 'Название товара'}
            </div>
            <div className="polka-seller-preview-stock">
              {previewStock ? previewStock.label : 'Остаток'}
            </div>
          </div>
        </aside>
      </div>
    </>
  );
}
