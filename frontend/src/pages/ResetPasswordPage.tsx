import { useEffect, useState, type FormEvent } from 'react';
import { confirmPasswordReset } from '../api/users';
import { useAuth } from '../auth/AuthContext';
import { AuthLayout } from '../components/AuthLayout';
import { Button, ButtonLink } from '../components/Button';
import { PasswordInput } from '../components/Input';
import { getErrorText } from '../utils/errors';
import { usePageTitle } from '../hooks/usePageTitle';

const RESET_ASIDE_ITEMS = [
  { svgPath: '/images/shelf/books.svg', sizeClass: 'md' as const },
  { svgPath: '/images/shelf/mug.svg', sizeClass: 'sm' as const, delayClass: 'polka-delay-1' },
  { svgPath: '/images/shelf/radio.svg', sizeClass: 'lg' as const, delayClass: 'polka-delay-2' },
];

export function ResetPasswordPage() {
  usePageTitle('Новый пароль');
  const { clearSession } = useAuth();
  const [token] = useState<string>(() => {
    const params = new URLSearchParams(window.location.search);
    return (params.get('token') ?? '').trim();
  });
  const [password, setPassword] = useState('');
  const [formError, setFormError] = useState('');
  const [done, setDone] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  // Immediately remove the reset token from the address bar so it never lingers in history/referrers.
  useEffect(() => {
    if (window.location.search.includes('token=')) {
      window.history.replaceState(null, '', window.location.pathname);
    }
  }, []);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFormError('');
    if (!token) {
      setFormError('В ссылке не хватает токена. Запросите новую ссылку для сброса пароля.');
      return;
    }
    if (password.length < 15) return;

    setSubmitting(true);
    try {
      await confirmPasswordReset(token, password);
      clearSession();
      setDone(true);
    } catch (err) {
      setFormError(getErrorText(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      tone="green"
      asideTitle="Длинная фраза надёжнее короткого пароля"
      asideItems={RESET_ASIDE_ITEMS}
    >
      {done ? (
        <div className="polka-profile-section">
          <h1 className="polka-h1">Пароль изменён</h1>
          <p className="polka-auth-muted">Войдите с новым паролем.</p>
          <ButtonLink to="/login" size="lg" fullWidth>
            Войти
          </ButtonLink>
        </div>
      ) : (
        <form className="polka-profile-section" onSubmit={(e) => void handleSubmit(e)} noValidate>
          <h1 className="polka-h1">Новый пароль</h1>
          {!token ? (
            <div role="alert" className="polka-auth-error">
              Ссылка неполная или уже использована. Запросите новую ссылку.
            </div>
          ) : null}
          {formError ? (
            <div role="alert" className="polka-auth-error">
              {formError}
            </div>
          ) : null}
          <PasswordInput
            id="reset-password"
            label="Придумайте пароль"
            autoComplete="new-password"
            value={password}
            showStrength
            onChange={(e) => setPassword(e.target.value)}
          />
          <p className="polka-auth-muted">
            После сохранения нужно будет войти заново на всех устройствах.
          </p>
          <Button
            type="submit"
            size="lg"
            fullWidth
            disabled={submitting || !token || password.length < 15}
          >
            {submitting ? 'Сохраняем…' : 'Сохранить пароль'}
          </Button>
          {!token ? (
            <ButtonLink to="/forgot-password" variant="soft" size="lg" fullWidth>
              Запросить новую ссылку
            </ButtonLink>
          ) : null}
        </form>
      )}
    </AuthLayout>
  );
}
