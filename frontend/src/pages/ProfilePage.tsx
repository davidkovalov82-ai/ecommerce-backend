import { useEffect, useState, type FormEvent } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import { changePassword, updateProfileName } from '../api/users';
import { useAuth } from '../auth/AuthContext';
import { Button } from '../components/Button';
import { Input, PasswordInput } from '../components/Input';
import { Modal } from '../components/Modal';
import { ErrorBlock } from '../components/StateBlocks';
import { useToast } from '../components/Toast';
import { getErrorText } from '../utils/errors';

export function ProfilePage() {
  const {
    user,
    isAuthenticated,
    isInitializing,
    authCheckError,
    retryAuthCheck,
    refreshUser,
    logout,
    logoutAll,
    clearSession,
  } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();

  const [displayName, setDisplayName] = useState(user?.display_name ?? '');
  const [nameSaving, setNameSaving] = useState(false);
  const [nameError, setNameError] = useState('');

  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [showPw, setShowPw] = useState(false);
  const [pwSaving, setPwSaving] = useState(false);
  const [pwError, setPwError] = useState('');

  const [logoutModalOpen, setLogoutModalOpen] = useState(false);
  const [logoutBusy, setLogoutBusy] = useState(false);
  const [logoutError, setLogoutError] = useState('');

  useEffect(() => {
    setDisplayName(user?.display_name ?? '');
  }, [user?.display_name]);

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

  const handleSaveName = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setNameError('');
    setNameSaving(true);
    try {
      const cleaned = displayName.trim();
      await updateProfileName(cleaned || null);
      await refreshUser();
      showToast('Имя сохранено');
    } catch (err) {
      setNameError(getErrorText(err));
    } finally {
      setNameSaving(false);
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
      <h1 className="polka-h1">Профиль</h1>
      <section className="polka-section">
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
        </div>

        <div className="polka-two">
          <form className="polka-profile-section" onSubmit={(e) => void handleSaveName(e)}>
            <h2 className="polka-h2-sub">О вас</h2>
            {nameError ? (
              <div role="alert" className="polka-auth-error">
                {nameError}
              </div>
            ) : null}
            <Input
              id="profile-name"
              label="Имя на сайте"
              type="text"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
            />
            <Input
              id="profile-email"
              label="Email"
              type="text"
              value={user.email}
              readOnly
            />
            <div>
              <Button type="submit" size="lg" disabled={nameSaving}>
                {nameSaving ? 'Сохраняем…' : 'Сохранить имя'}
              </Button>
            </div>
          </form>

          <form className="polka-profile-section" onSubmit={(e) => void handleChangePassword(e)}>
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
        </div>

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
