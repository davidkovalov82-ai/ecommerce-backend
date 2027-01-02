import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import { uploadMedia, validateImageFile } from '../api/media';
import { changePassword, updateProfile, type UserProfile } from '../api/users';
import { useAuth } from '../auth/AuthContext';
import { AvatarCircle } from '../components/AvatarCircle';
import { Button } from '../components/Button';
import { PasswordInput } from '../components/Input';
import { Modal } from '../components/Modal';
import { ErrorBlock } from '../components/StateBlocks';
import { useToast } from '../components/Toast';
import { usePageTitle } from '../hooks/usePageTitle';
import {
  AVATAR_PRESETS,
  DEFAULT_AVATAR,
  getAvatarMeta,
  type AvatarPreset,
} from '../config/avatars';
import { getErrorText } from '../utils/errors';
import { formatMemberSinceFromIso } from '../utils/format';

const ABOUT_MAX = 300;
const NAME_MAX = 80;

export function ProfilePage() {
  usePageTitle('Профиль');
  const { user, isAuthenticated, isInitializing, authCheckError, retryAuthCheck } = useAuth();

  if (isInitializing) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем профиль…</p>
      </div>
    );
  }

  if (authCheckError) {
    return (
      <ErrorBlock
        message={authCheckError}
        onRetry={() => {
          void retryAuthCheck();
        }}
      />
    );
  }

  if (!isAuthenticated || !user) {
    return <Navigate to="/login?returnTo=%2Fprofile" replace />;
  }

  return <ProfileContent key={user.id} user={user} />;
}

function ProfileContent({ user }: { user: UserProfile }) {
  const {
    applyUserUpdate,
    setPreviewAvatar,
    setPreviewAvatarUrl,
    logout,
    logoutAll,
    clearSession,
  } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();

  const [displayName, setDisplayName] = useState(user.display_name ?? '');
  const [about, setAbout] = useState(user.about ?? '');
  const [selectedAvatar, setSelectedAvatar] = useState<AvatarPreset>(
    user.avatar ?? DEFAULT_AVATAR,
  );
  const [avatarUrl, setAvatarUrl] = useState<string | null>(user.avatar_url ?? null);
  const [localPreviewUrl, setLocalPreviewUrl] = useState<string | null>(null);
  const [avatarUploading, setAvatarUploading] = useState(false);
  const [avatarError, setAvatarError] = useState('');
  const [profileSaving, setProfileSaving] = useState(false);
  const [profileError, setProfileError] = useState('');

  const fileInputRef = useRef<HTMLInputElement>(null);
  const blobUrlRef = useRef<string | null>(null);

  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [showPw, setShowPw] = useState(false);
  const [pwSaving, setPwSaving] = useState(false);
  const [pwError, setPwError] = useState('');

  const [logoutModalOpen, setLogoutModalOpen] = useState(false);
  const [logoutBusy, setLogoutBusy] = useState(false);
  const [logoutError, setLogoutError] = useState('');

  useEffect(() => {
    return () => {
      if (blobUrlRef.current) {
        URL.revokeObjectURL(blobUrlRef.current);
        blobUrlRef.current = null;
      }
      setPreviewAvatar(null);
      setPreviewAvatarUrl(undefined);
    };
  }, [setPreviewAvatar, setPreviewAvatarUrl]);

  const activeAvatarUrl = localPreviewUrl ?? avatarUrl;
  const activeAvatarMeta = getAvatarMeta(selectedAvatar);
  const memberSince = formatMemberSinceFromIso(user.created_at);

  const revokeBlobUrl = () => {
    if (blobUrlRef.current) {
      URL.revokeObjectURL(blobUrlRef.current);
      blobUrlRef.current = null;
    }
    setLocalPreviewUrl(null);
  };

  const handleSelectAvatar = (preset: AvatarPreset) => {
    revokeBlobUrl();
    setSelectedAvatar(preset);
    setAvatarUrl(null);
    setAvatarError('');
    setPreviewAvatar(preset);
    setPreviewAvatarUrl(null);
    setProfileError('');
  };

  const handleRemovePhoto = () => {
    revokeBlobUrl();
    setAvatarUrl(null);
    setAvatarError('');
    setPreviewAvatar(selectedAvatar);
    setPreviewAvatarUrl(null);
  };

  const handleTriggerFilePicker = () => {
    if (avatarUploading) return;
    fileInputRef.current?.click();
  };

  const handleFileChange = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;

    const validationError = validateImageFile(file);
    if (validationError) {
      setAvatarError(validationError);
      return;
    }

    setAvatarError('');
    setProfileError('');
    const prevUrl = avatarUrl;
    const objectUrl =
      typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : null;
    if (objectUrl) {
      revokeBlobUrl();
      blobUrlRef.current = objectUrl;
      setLocalPreviewUrl(objectUrl);
      setPreviewAvatarUrl(objectUrl);
    }

    setAvatarUploading(true);
    try {
      const uploaded = await uploadMedia(file);
      revokeBlobUrl();
      setAvatarUrl(uploaded.url);
      setPreviewAvatarUrl(uploaded.url);
    } catch (err) {
      revokeBlobUrl();
      setAvatarUrl(prevUrl);
      setPreviewAvatarUrl(prevUrl);
      setAvatarError(getErrorText(err));
    } finally {
      setAvatarUploading(false);
    }
  };

  const handleSaveProfile = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (avatarUploading || profileSaving) return;
    setProfileError('');
    const cleanedName = displayName.trim();
    if (cleanedName.length > NAME_MAX) {
      setProfileError(`Имя не должно быть длиннее ${NAME_MAX} символов.`);
      return;
    }
    const normalizedAbout = about.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
    if (normalizedAbout.length > ABOUT_MAX) {
      setProfileError(`Рассказ о себе не должен быть длиннее ${ABOUT_MAX} символов.`);
      return;
    }
    setProfileSaving(true);
    try {
      const updated = await updateProfile({
        display_name: cleanedName || null,
        about: normalizedAbout.trim() || null,
        avatar: selectedAvatar,
        avatar_url: avatarUrl,
      });
      revokeBlobUrl();
      setDisplayName(updated.display_name ?? '');
      setAbout(updated.about ?? '');
      setSelectedAvatar(updated.avatar ?? DEFAULT_AVATAR);
      setAvatarUrl(updated.avatar_url ?? null);
      applyUserUpdate(updated);
      showToast('Профиль сохранён', undefined, { durationMs: 2400 });
    } catch (err) {
      setProfileError(getErrorText(err));
    } finally {
      setProfileSaving(false);
    }
  };

  const handleChangePassword = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setPwError('');
    if (!currentPassword || newPassword.length < 15) return;
    setPwSaving(true);
    try {
      await changePassword(currentPassword, newPassword);
      clearSession();
      showToast('Пароль изменён');
      navigate('/login', { replace: true });
    } catch (err) {
      setPwError(getErrorText(err));
    } finally {
      setPwSaving(false);
    }
  };

  const handleLogout = async () => {
    setLogoutError('');
    setLogoutBusy(true);
    try {
      await logout();
      navigate('/login', { replace: true });
    } catch (err) {
      setLogoutError(getErrorText(err));
    } finally {
      setLogoutBusy(false);
    }
  };

  const handleLogoutAll = async () => {
    setLogoutError('');
    setLogoutBusy(true);
    try {
      await logoutAll();
      setLogoutModalOpen(false);
      navigate('/login', { replace: true });
    } catch (err) {
      setLogoutModalOpen(false);
      setLogoutError(getErrorText(err));
    } finally {
      setLogoutBusy(false);
    }
  };

  return (
    <>
      <section className={`polka-profile-card polka-tone-${activeAvatarMeta.tone}`}>
        <button
          type="button"
          className="polka-ava-trigger"
          aria-label="Сменить фото профиля"
          disabled={avatarUploading}
          onClick={handleTriggerFilePicker}
        >
          <AvatarCircle
            avatar={selectedAvatar}
            avatarUrl={activeAvatarUrl}
            size="profile"
          />
          <em className="polka-ava-change-bar">Сменить</em>
        </button>
        <div className="polka-profile-card-copy">
          <h1 className="polka-profile-card-name">
            {user.display_name?.trim() || 'Без имени'}
          </h1>
          {memberSince ? (
            <span className="polka-profile-since">{memberSince}</span>
          ) : null}
          {user.about ? <p className="polka-profile-about">{user.about}</p> : null}
        </div>
      </section>

      <div className="polka-profile-two">
        <form
          className="polka-profile-form"
          onSubmit={(e) => void handleSaveProfile(e)}
        >
          <h2 className="polka-profile-h2">О вас</h2>
          <span id="profile-avatar-label" className="polka-profile-label">
            Фото
          </span>
          <div
            className="polka-avatar-picks"
            role="group"
            aria-labelledby="profile-avatar-label"
          >
            {AVATAR_PRESETS.map((preset) => {
              const selected = !activeAvatarUrl && selectedAvatar === preset.id;
              return (
                <button
                  key={preset.id}
                  type="button"
                  className={`polka-avatar-pick polka-tone-${preset.tone}`}
                  aria-label={preset.label}
                  aria-pressed={selected}
                  onClick={() => handleSelectAvatar(preset.id)}
                >
                  <img src={preset.svg} alt="" className="polka-ava-img" />
                </button>
              );
            })}
            <Button
              type="button"
              variant="soft"
              size="md"
              disabled={avatarUploading}
              onClick={handleTriggerFilePicker}
            >
              {avatarUploading ? 'Загружаем…' : 'Загрузить своё'}
            </Button>
            {activeAvatarUrl ? (
              <Button
                type="button"
                variant="danger"
                size="md"
                disabled={avatarUploading}
                onClick={handleRemovePhoto}
              >
                Убрать фото
              </Button>
            ) : null}
            <input
              ref={fileInputRef}
              type="file"
              accept="image/jpeg,image/png,image/webp"
              hidden
              data-testid="profile-avatar-file-input"
              onChange={(e) => void handleFileChange(e)}
            />
          </div>
          {avatarError ? (
            <div role="alert" className="polka-profile-error">
              {avatarError}
            </div>
          ) : null}
          {profileError ? (
            <div role="alert" className="polka-profile-error">
              {profileError}
            </div>
          ) : null}
          <label htmlFor="profile-name" className="polka-profile-label">
            Имя
          </label>
          <input
            id="profile-name"
            type="text"
            className="polka-profile-input"
            maxLength={NAME_MAX}
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
          />
          <label htmlFor="profile-about" className="polka-profile-label">
            Про себя
          </label>
          <textarea
            id="profile-about"
            className="polka-profile-input polka-profile-textarea"
            maxLength={ABOUT_MAX}
            value={about}
            onChange={(e) => setAbout(e.target.value)}
          />
          <div className="polka-profile-meta-row">
            <p className="polka-profile-hint">Email никто, кроме вас, не видит</p>
            <p className="polka-profile-hint" data-testid="about-counter">
              {about.length} из {ABOUT_MAX}
            </p>
          </div>
          <div>
            <Button type="submit" size="md" disabled={profileSaving || avatarUploading}>
              {profileSaving ? 'Сохраняем…' : 'Сохранить'}
            </Button>
          </div>
        </form>

        <div>
          <h2 className="polka-profile-h2">Так вас видят другие</h2>
          <div className="polka-seller-box" data-testid="profile-preview">
            <AvatarCircle
              avatar={selectedAvatar}
              avatarUrl={activeAvatarUrl}
              size="seller"
            />
            <div className="polka-seller-copy">
              <b className="polka-seller-name">
                {displayName.trim() || 'Продавец'}
              </b>
              <p className="polka-seller-about">
                {about.trim() || 'Пока ничего не рассказал о себе'}
              </p>
            </div>
          </div>
          <p className="polka-profile-hint polka-mt-12">
            Его видят на странице ваших товаров
          </p>
        </div>
      </div>

      <section className="polka-profile-links-section">
        <div className="polka-profile-tiles">
          <Link to="/orders" className="polka-tile polka-profile-tile polka-profile-tile-blue">
            <span className="polka-profile-tile-copy">
              <span className="polka-h2-sub">Мои заказы</span>
              <span className="polka-profile-tile-sub">Оплата и доставка</span>
            </span>
            <img src="/images/shelf/suitcase.svg" alt="" className="polka-hop polka-profile-tile-img" />
          </Link>
          <Link to="/seller/products" className="polka-tile polka-profile-tile polka-profile-tile-yellow">
            <span className="polka-profile-tile-copy">
              <span className="polka-h2-sub">Мои товары</span>
              <span className="polka-profile-tile-sub">То, что вы продаёте</span>
            </span>
            <img src="/images/shelf/camera.svg" alt="" className="polka-hop polka-profile-tile-img" />
          </Link>
          <Link to="/seller/shipments" className="polka-tile polka-profile-tile polka-profile-tile-peach">
            <span className="polka-profile-tile-copy">
              <span className="polka-h2-sub">Отправления</span>
              <span className="polka-profile-tile-sub">Что пора отправить</span>
            </span>
            <img src="/images/shelf/backpack.svg" alt="" className="polka-hop polka-profile-tile-img" />
          </Link>
          {user.role === 'admin' ? (
            <Link to="/admin" className="polka-tile polka-profile-tile polka-profile-tile-green">
              <span className="polka-profile-tile-copy">
                <span className="polka-h2-sub">Панель управления</span>
                <span className="polka-profile-tile-sub">Пользователи, категории и возвраты</span>
              </span>
              <img src="/images/shelf/books.svg" alt="" className="polka-hop polka-profile-tile-img" />
            </Link>
          ) : null}
        </div>

        <form className="polka-profile-password-form" onSubmit={(e) => void handleChangePassword(e)}>
          <h2 className="polka-h2-sub">Пароль</h2>
          {pwError ? (
            <div role="alert" className="polka-auth-error">
              {pwError}
            </div>
          ) : null}
          <PasswordInput
            id="profile-current-password"
            label="Текущий пароль"
            autoComplete="current-password"
            value={currentPassword}
            visible={showPw}
            onToggleVisible={() => setShowPw((v) => !v)}
            onChange={(e) => setCurrentPassword(e.target.value)}
          />
          <PasswordInput
            id="profile-new-password"
            label="Новый пароль"
            autoComplete="new-password"
            value={newPassword}
            showStrength
            showToggle={false}
            visible={showPw}
            onChange={(e) => setNewPassword(e.target.value)}
          />
          <div>
            <Button
              type="submit"
              size="lg"
              disabled={pwSaving || !currentPassword || newPassword.length < 15}
            >
              {pwSaving ? 'Меняем…' : 'Сменить пароль'}
            </Button>
          </div>
          <p className="polka-auth-muted">
            После смены пароля войдите заново на всех устройствах.
          </p>
        </form>

        <section className="polka-profile-logout">
          <div>
            <h2 className="polka-h2-sub">Выход</h2>
            <p className="polka-auth-muted">
              Потеряли телефон или вошли на чужом компьютере? Выйдите сразу везде.
            </p>
            {logoutError ? (
              <div role="alert" className="polka-auth-error polka-mt-12">
                {logoutError}
              </div>
            ) : null}
          </div>
          <div className="polka-shelf-tabs">
            <Button
              variant="soft"
              size="md"
              disabled={logoutBusy}
              onClick={() => void handleLogout()}
            >
              Выйти
            </Button>
            <Button
              variant="danger"
              size="md"
              disabled={logoutBusy}
              onClick={() => setLogoutModalOpen(true)}
            >
              Выйти на всех устройствах
            </Button>
          </div>
        </section>
      </section>

      <Modal
        open={logoutModalOpen}
        title="Выйти на всех устройствах?"
        description="Здесь тоже придётся войти заново."
        cancelLabel="Остаться"
        confirmLabel="Выйти везде"
        busy={logoutBusy}
        onCancel={() => setLogoutModalOpen(false)}
        onConfirm={() => void handleLogoutAll()}
      />
    </>
  );
}
