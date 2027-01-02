import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useAuth } from '../auth/AuthContext';
import { AuthLayout } from '../components/AuthLayout';
import { Button } from '../components/Button';
import { Input, PasswordInput } from '../components/Input';
import { getErrorText } from '../utils/errors';
import { isValidEmail, sanitizeReturnTo } from '../utils/format';
import { usePageTitle } from '../hooks/usePageTitle';

const LOGIN_ASIDE_ITEMS = [
  { svgPath: '/images/shelf/lamp.svg', sizeClass: 'md' as const },
  { svgPath: '/images/shelf/chair.svg', sizeClass: 'xl' as const, delayClass: 'polka-delay-1' },
  { svgPath: '/images/shelf/plant.svg', sizeClass: 'sm' as const, delayClass: 'polka-delay-2' },
];

export function LoginPage() {
  usePageTitle('Вход');
  const { login } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const returnTo = sanitizeReturnTo(searchParams.get('returnTo'));

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [emailError, setEmailError] = useState('');
  const [passwordError, setPasswordError] = useState('');
  const [formError, setFormError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFormError('');
    const badEmail = !isValidEmail(email);
    const badPassword = password.length === 0;
    setEmailError(badEmail ? 'Введите адрес целиком, например name@example.com' : '');
    setPasswordError(badPassword ? 'Введите пароль' : '');
    if (badEmail || badPassword) return;

    setSubmitting(true);
    try {
      await login(email.trim(), password);
      navigate(returnTo, { replace: true });
    } catch (err) {
      setFormError(getErrorText(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      tone="yellow"
      asideTitle="Заказы и корзина ждут вас"
      asideItems={LOGIN_ASIDE_ITEMS}
    >
      <h1 className="polka-h1">Вход</h1>
      {formError ? (
        <div role="alert" className="polka-auth-error">
          {formError}
        </div>
      ) : null}
      <form className="polka-profile-section" onSubmit={(e) => void handleSubmit(e)} noValidate>
        <Input
          id="login-email"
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
        <PasswordInput
          id="login-password"
          label="Пароль"
          autoComplete="current-password"
          value={password}
          error={passwordError}
          onChange={(e) => {
            setPassword(e.target.value);
            if (passwordError) setPasswordError('');
          }}
        />
        <Link to="/forgot-password" className="polka-auth-link">
          Забыли пароль?
        </Link>
        <Button type="submit" size="lg" fullWidth disabled={submitting}>
          {submitting ? 'Входим…' : 'Войти'}
        </Button>
      </form>
      <p className="polka-auth-muted">
        Ещё нет аккаунта?{' '}
        <Link
          to={
            returnTo !== '/'
              ? `/register?returnTo=${encodeURIComponent(returnTo)}`
              : '/register'
          }
          className="polka-auth-link"
        >
          Создать
        </Link>
      </p>
    </AuthLayout>
  );
}
