import { useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { requestPasswordReset } from '../api/users';
import { AuthLayout } from '../components/AuthLayout';
import { Button, ButtonLink } from '../components/Button';
import { Input } from '../components/Input';
import { getErrorText } from '../utils/errors';
import { isValidEmail } from '../utils/format';
import { usePageTitle } from '../hooks/usePageTitle';

const FORGOT_ASIDE_ITEMS = [
  { svgPath: '/images/shelf/suitcase.svg', sizeClass: 'lg' as const },
  { svgPath: '/images/shelf/backpack.svg', sizeClass: 'lg' as const, delayClass: 'polka-delay-1' },
  { svgPath: '/images/shelf/bottle.svg', sizeClass: 'sm' as const, delayClass: 'polka-delay-2' },
];

export function ForgotPasswordPage() {
  usePageTitle('Восстановление пароля');
  const [email, setEmail] = useState('');
  const [emailError, setEmailError] = useState('');
  const [formError, setFormError] = useState('');
  const [sent, setSent] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFormError('');
    if (!isValidEmail(email)) {
      setEmailError('Введите адрес целиком, например name@example.com');
      return;
    }
    setSubmitting(true);
    try {
      await requestPasswordReset(email.trim());
      setSent(true);
    } catch (err) {
      setFormError(getErrorText(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      tone="peach"
      asideTitle="Сейчас вернём доступ"
      asideItems={FORGOT_ASIDE_ITEMS}
    >
      {sent ? (
        <div className="polka-profile-section">
          <h1 className="polka-h1">Проверьте почту</h1>
          <p className="polka-auth-muted">
            Если аккаунт {email.trim()} существует, ссылка уже отправлена. Она сработает один раз.
          </p>
          <ButtonLink to="/login" size="lg" fullWidth>
            Вернуться ко входу
          </ButtonLink>
          <Button
            variant="soft"
            size="lg"
            fullWidth
            onClick={() => {
              setSent(false);
              setEmailError('');
              setFormError('');
            }}
          >
            Указать другой email
          </Button>
        </div>
      ) : (
        <form className="polka-profile-section" onSubmit={(e) => void handleSubmit(e)} noValidate>
          <h1 className="polka-h1">Забыли пароль?</h1>
          <p className="polka-auth-muted">
            Укажите email, и мы пришлём ссылку, чтобы задать новый.
          </p>
          {formError ? (
            <div role="alert" className="polka-auth-error">
              {formError}
            </div>
          ) : null}
          <Input
            id="forgot-email"
            label="Email"
            type="email"
            autoComplete="email"
            value={email}
            error={emailError}
            onChange={(e) => {
              setEmail(e.target.value);
              if (emailError) setEmailError('');
            }}
          />
          <Button type="submit" size="lg" fullWidth disabled={submitting}>
            {submitting ? 'Отправляем…' : 'Отправить ссылку'}
          </Button>
          <p className="polka-auth-muted">
            Вспомнили?{' '}
            <Link to="/login" className="polka-auth-link">
              Войти
            </Link>
          </p>
        </form>
      )}
    </AuthLayout>
  );
}
