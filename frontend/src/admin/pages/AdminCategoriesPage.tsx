import { useRef, useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchCategories, type Category } from '../../api/catalog';
import { Button } from '../../components/Button';
import { Input } from '../../components/Input';
import { Modal } from '../../components/Modal';
import { ErrorBlock } from '../../components/StateBlocks';
import { useToast } from '../../components/Toast';
import { usePageTitle } from '../../hooks/usePageTitle';
import { ApiError, getErrorText } from '../../utils/errors';
import { createCategory, deleteCategory, renameCategory } from '../api';

export function AdminCategoriesPage() {
  usePageTitle('Категории');
  const { showToast } = useToast();
  const queryClient = useQueryClient();

  const [newName, setNewName] = useState('');
  const [addError, setAddError] = useState('');
  const [adding, setAdding] = useState(false);

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editValue, setEditValue] = useState('');
  const [editError, setEditError] = useState('');
  const [savingEdit, setSavingEdit] = useState(false);

  const [deleteTarget, setDeleteTarget] = useState<Category | null>(null);
  const [deleteError, setDeleteError] = useState('');
  const [deleting, setDeleting] = useState(false);
  const deleteLockRef = useRef(false);

  const categoriesQuery = useQuery({
    queryKey: ['categories'],
    queryFn: fetchCategories,
    staleTime: 60_000,
  });

  const categories = categoriesQuery.data ?? [];

  const handleAdd = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (adding) return;
    const trimmed = newName.trim();
    if (!trimmed) {
      setAddError('Введите название категории.');
      return;
    }
    setAddError('');
    setAdding(true);
    try {
      const created = await createCategory(trimmed);
      setNewName('');
      await queryClient.invalidateQueries({ queryKey: ['categories'] });
      showToast(`Добавлена: ${created.name}`, undefined, { durationMs: 3000 });
    } catch (err) {
      setAddError(getErrorText(err));
    } finally {
      setAdding(false);
    }
  };

  const handleSaveRename = async (category: Category) => {
    if (savingEdit) return;
    const trimmed = editValue.trim();
    if (!trimmed) {
      setEditError('Введите название категории.');
      return;
    }
    if (trimmed === category.name) {
      setEditingId(null);
      setEditError('');
      return;
    }
    setEditError('');
    setSavingEdit(true);
    try {
      const updated = await renameCategory(category.id, trimmed);
      setEditingId(null);
      await queryClient.invalidateQueries({ queryKey: ['categories'] });
      showToast(`Сохранено: ${updated.name}`, undefined, { durationMs: 3000 });
    } catch (err) {
      setEditError(getErrorText(err));
    } finally {
      setSavingEdit(false);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget || deleteLockRef.current) return;
    deleteLockRef.current = true;
    setDeleting(true);
    setDeleteError('');
    const target = deleteTarget;
    try {
      await deleteCategory(target.id);
      setDeleteTarget(null);
      await queryClient.invalidateQueries({ queryKey: ['categories'] });
      showToast(`Удалена: ${target.name}`, undefined, { durationMs: 3000 });
    } catch (err) {
      if (err instanceof ApiError && err.code === 'CATEGORY_IN_USE') {
        setDeleteError(`Нельзя удалить категорию «${target.name}»: в ней есть товары.`);
      } else {
        setDeleteError(getErrorText(err));
      }
    } finally {
      deleteLockRef.current = false;
      setDeleting(false);
    }
  };

  return (
    <>
      <div className="polka-admin-head">
        <h1 className="polka-admin-title">Категории</h1>
        <p className="polka-admin-subtitle">Они видны в меню магазина.</p>
      </div>

      <form className="polka-admin-cat-form" onSubmit={(e) => void handleAdd(e)} noValidate>
        <div className="polka-admin-cat-input-wrap">
          <Input
            id="admin-new-category"
            label="Новая категория"
            maxLength={100}
            value={newName}
            error={addError}
            disabled={adding}
            onChange={(e) => {
              setNewName(e.target.value);
              if (addError) setAddError('');
            }}
          />
        </div>
        <Button
          type="submit"
          size="lg"
          className="polka-admin-cat-add-btn"
          disabled={adding}
        >
          {adding ? 'Добавляем…' : 'Добавить'}
        </Button>
      </form>

      {categoriesQuery.isLoading ? (
        <div className="polka-state-box polka-mt-16" aria-busy="true">
          <p className="polka-auth-muted">Загружаем категории…</p>
        </div>
      ) : categoriesQuery.isError ? (
        <div className="polka-mt-16">
          <ErrorBlock
            message={getErrorText(categoriesQuery.error)}
            onRetry={() => {
              void categoriesQuery.refetch();
            }}
          />
        </div>
      ) : categories.length === 0 ? (
        <div className="polka-admin-empty polka-mt-16">Категорий пока нет.</div>
      ) : (
        <div className="polka-admin-cat-list">
          {categories.map((cat) => {
            const isEditing = editingId === cat.id;
            return (
              <div key={cat.id} className="polka-admin-cat-row">
                {isEditing ? (
                  <>
                    <div className="polka-admin-cat-edit-input">
                      <Input
                        id={`edit-cat-${cat.id}`}
                        label="Название категории"
                        maxLength={100}
                        value={editValue}
                        error={editError}
                        disabled={savingEdit}
                        onChange={(e) => {
                          setEditValue(e.target.value);
                          if (editError) setEditError('');
                        }}
                      />
                    </div>
                    <Button
                      type="button"
                      variant="primary"
                      size="md"
                      disabled={savingEdit}
                      onClick={() => void handleSaveRename(cat)}
                    >
                      {savingEdit ? 'Сохраняем…' : 'Сохранить'}
                    </Button>
                    <Button
                      type="button"
                      variant="soft"
                      size="md"
                      disabled={savingEdit}
                      onClick={() => {
                        setEditingId(null);
                        setEditError('');
                      }}
                    >
                      Отмена
                    </Button>
                  </>
                ) : (
                  <>
                    <span className="polka-admin-cat-name">{cat.name}</span>
                    <Button
                      type="button"
                      variant="soft"
                      size="md"
                      onClick={() => {
                        setEditingId(cat.id);
                        setEditValue(cat.name);
                        setEditError('');
                      }}
                    >
                      Переименовать
                    </Button>
                    <Button
                      type="button"
                      variant="danger"
                      size="md"
                      className="polka-admin-cat-del-btn"
                      aria-label={`Удалить: ${cat.name}`}
                      onClick={() => {
                        setDeleteError('');
                        setDeleteTarget(cat);
                      }}
                    >
                      <svg
                        width="16"
                        height="17"
                        viewBox="0 0 16 17"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path d="M1 4h14M5.5 4V1.5h5V4M3 4l.8 11.5h8.4L13 4M6.5 7.5v4.5M9.5 7.5v4.5" />
                      </svg>
                      <span>Удалить</span>
                    </Button>
                  </>
                )}
              </div>
            );
          })}
        </div>
      )}

      <Modal
        open={Boolean(deleteTarget)}
        title="Удалить категорию?"
        description={
          deleteTarget ? `«${deleteTarget.name}» исчезнет из меню магазина.` : ''
        }
        cancelLabel="Оставить"
        confirmLabel="Удалить"
        busy={deleting}
        onCancel={() => {
          if (deleting) return;
          setDeleteTarget(null);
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
    </>
  );
}
